# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Direct Sidecar -> MCP Peer-to-Peer `@worker` Wakeup Relay (`harness/fleet/peer_relay.py`)."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import stat
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_mentions import resolve_wake_targets

MAX_RELAY_DEDUP: int = 1024
DEFAULT_POLL_INTERVAL_SECONDS: float = 0.04
DEFAULT_RELAY_POLL_INTERVAL_S: float = DEFAULT_POLL_INTERVAL_SECONDS
IDLE_POLL_INTERVAL_SECONDS: float = 0.20
IDLE_BACKOFF_AFTER_SECONDS: float = 10.0
STAT_SKIP_MAX_AGE_SECONDS: float = 0.5
MAX_RELAY_LATENCY_MS: float = 60000.0

_PAGE_LIMIT: int = 50
_MAX_DRAIN_PAGES: int = 20
_MAX_WAKE_SENTINEL_BYTES: int = 64
_LOG = logging.getLogger(__name__)
_DBStatSig = Tuple[int, int, int, int, int, int, int, bytes]


def _read_wake_sentinel_sig(sentinel: Path) -> Tuple[int, int, int, bytes]:
    try:
        st = os.lstat(sentinel)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_WAKE_SENTINEL_BYTES:
            return 0, 0, 0, b""
        fd = os.open(sentinel, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_WAKE_SENTINEL_BYTES:
                return 0, 0, 0, b""
            tok = os.read(fd, _MAX_WAKE_SENTINEL_BYTES)
        finally:
            os.close(fd)
        return st.st_mtime_ns, st.st_size, st.st_ino, tok
    except OSError:
        return 0, 0, 0, b""


def _stat_db_signature(db_path: Optional[Union[str, Path]]) -> Optional[_DBStatSig]:
    """Capture DB/WAL/wake-sentinel stat signature in <0.05ms (returns None for :memory: or missing)."""
    if not isinstance(db_path, (str, Path)):
        return None
    raw = str(db_path).strip()
    if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
        return None
    p = Path(raw)
    try:
        db_st = os.stat(p)
    except OSError:
        return None
    wal_mtime_ns, wal_size = 0, 0
    try:
        wal_st = os.stat(f"{p}-wal")
        if wal_st.st_size > 0:
            wal_mtime_ns, wal_size = wal_st.st_mtime_ns, wal_st.st_size
    except OSError:
        pass
    wm, ws, wi, wtok = _read_wake_sentinel_sig(p.parent / "board_wake.seq")
    return (db_st.st_mtime_ns, db_st.st_size, wal_mtime_ns, wal_size, wm, ws, wi, wtok)


def _parse_created_at_epoch(raw: Any) -> Optional[float]:
    """Parse an ISO-8601 UTC timestamp into a POSIX epoch float, or return None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _compute_relay_latency_ms(msg: Mapping[str, Any], local_elapsed_ms: float) -> float:
    """Compute clamped relay latency in ms from `msg['created_at']` or local elapsed ms."""
    created_epoch = _parse_created_at_epoch(msg.get("created_at"))
    raw_ms = (time.time() - created_epoch) * 1000.0 if created_epoch is not None else local_elapsed_ms
    return round(min(MAX_RELAY_LATENCY_MS, max(0.0, raw_ms)), 1)


def format_peer_followup(msg: Mapping[str, Any]) -> str:
    """Format a Fleet Board post as a peer wakeup followup string."""
    return f"[FLEET-BOARD #{msg['seq']} {msg['agent']} #{msg.get('channel') or 'main'}] {msg['text']}"


class PeerWakeupRelay:
    """Bounded, thread-safe adaptive WAL polling relay for peer-to-peer `@worker` wakeups."""

    def __init__(
        self,
        board_db: FleetBoardDB,
        *,
        active_targets_fn: Callable[[], Mapping[str, Sequence[str]]],
        deliver_fn: Callable[..., Any],
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_SECONDS,
        idle_poll_interval_s: float = IDLE_POLL_INTERVAL_SECONDS,
        idle_backoff_after_s: float = IDLE_BACKOFF_AFTER_SECONDS,
        max_dedup: int = MAX_RELAY_DEDUP,
        stat_skip_max_age_s: float = STAT_SKIP_MAX_AGE_SECONDS,
    ) -> None:
        self._board_db = board_db
        self._active_targets_fn = active_targets_fn
        self._deliver_fn = deliver_fn
        self._poll_interval_s = max(0.01, float(poll_interval_s))
        self._idle_poll_interval_s = max(self._poll_interval_s, float(idle_poll_interval_s))
        self._idle_backoff_after_s = max(0.0, float(idle_backoff_after_s))
        self._stat_skip_max_age_s = max(0.0, float(stat_skip_max_age_s))
        self._max_dedup = max(1, int(max_dedup))
        self._dedup: OrderedDict[Tuple[str, str, int], bool] = OrderedDict()
        self._cursors: OrderedDict[str, int] = OrderedDict()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_activity_mono: float = time.monotonic()
        self._relayed_count, self._dedup_skips, self._errors, self._polls, self._stat_skips = 0, 0, 0, 0, 0
        self._last_latency_ms: Optional[float] = None
        self._latency_sum_ms: float = 0.0
        self._latency_samples: int = 0
        self._last_db_sig: Optional[_DBStatSig] = None
        self._last_active_key: Optional[Tuple[Tuple[str, Tuple[str, ...]], ...]] = None
        self._last_full_poll_mono: float = 0.0
        self._bypass_stat_skip: bool = True
        self._force_poll_gen: int = 0

    def _db_missing(self) -> bool:
        db_path = getattr(self._board_db, "db_path", None)
        return isinstance(db_path, (str, Path)) and not Path(db_path).exists()

    def _record_error(self, context: str, exc: object) -> None:
        _LOG.debug("PeerWakeupRelay %s: %s", context, exc)
        with self._lock:
            self._errors += 1
            self._bypass_stat_skip = True
            self._force_poll_gen += 1

    def _set_cursor_locked(self, fleet_id: str, seq: int) -> int:
        cur = max(self._cursors.get(fleet_id, 0), max(0, int(seq)))
        self._cursors[fleet_id] = cur
        self._cursors.move_to_end(fleet_id)
        while len(self._cursors) > MAX_RELAY_DEDUP:
            self._cursors.popitem(last=False)
        return cur

    def seed_fleet_cursor(self, fleet_id: str, cursor: Optional[int] = None) -> int:
        """Initialize the per-fleet cursor once so pre-registration posts are skipped."""
        fid = str(fleet_id)
        with self._lock:
            self._bypass_stat_skip = True
            self._force_poll_gen += 1
            if fid in self._cursors:
                self._cursors.move_to_end(fid)
                return self._cursors[fid]
            if cursor is not None:
                return self._set_cursor_locked(fid, int(cursor))
        head_seq = 0
        try:
            latest = self._board_db.read_messages(fid, limit=1)
            if latest:
                head_seq = max(int(m.get("seq") or 0) for m in latest)
        except Exception as exc:  # noqa: BLE001 — isolate transient DB errors on seed
            self._record_error(f"seed_fleet_cursor failed for {fid}", exc)
            return 0
        with self._lock:
            if fid in self._cursors:
                self._cursors.move_to_end(fid)
                return self._cursors[fid]
            return self._set_cursor_locked(fid, head_seq)

    def mark_delivered(self, fleet_id: str, worker_name: str, seq: int) -> bool:
        """Atomically record `(fleet_id, worker_name, seq)`; return False if already recorded."""
        key = (str(fleet_id), str(worker_name).strip().lower(), int(seq))
        with self._lock:
            if key in self._dedup:
                self._dedup.move_to_end(key)
                return False
            self._dedup[key] = True
            while len(self._dedup) > self._max_dedup:
                self._dedup.popitem(last=False)
            return True

    def is_delivered(self, fleet_id: str, worker_name: str, seq: int) -> bool:
        """Return True if `(fleet_id, worker_name, seq)` is present in the dedup cache."""
        key = (str(fleet_id), str(worker_name).strip().lower(), int(seq))
        with self._lock:
            return key in self._dedup

    def stats(self) -> Dict[str, Any]:
        """Return a thread-safe snapshot of relay counters and latency telemetry."""
        with self._lock:
            avg_ms = round(self._latency_sum_ms / self._latency_samples, 1) if self._latency_samples else None
            return {
                "relayed_count": self._relayed_count,
                "dedup_skips": self._dedup_skips,
                "errors": self._errors,
                "polls": self._polls,
                "stat_skips": self._stat_skips,
                "last_latency_ms": self._last_latency_ms,
                "avg_latency_ms": avg_ms,
            }

    def is_running(self) -> bool:
        """Return True when the background relay daemon thread is alive."""
        with self._lock:
            thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def notify(self) -> None:
        """Immediately wake the background poll loop (<5ms) and reset idle backoff."""
        with self._lock:
            self._last_activity_mono = time.monotonic()
            self._bypass_stat_skip = True
            self._force_poll_gen += 1
        self._wake_event.set()

    def _current_wait_interval(self) -> float:
        with self._lock:
            idle_for = time.monotonic() - self._last_activity_mono
            return self._idle_poll_interval_s if idle_for >= self._idle_backoff_after_s else self._poll_interval_s

    def start(self) -> bool:
        """Idempotently start the background polling daemon thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._wake_event.clear()
            self._last_activity_mono = time.monotonic()
            thread = threading.Thread(target=self._run, name="agyis-peer-wakeup-relay", daemon=True)
            self._thread = thread
            thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the daemon thread to exit and join within `timeout` seconds (idempotent)."""
        with self._lock:
            self._stop_event.set()
            self._wake_event.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 — keep daemon loop alive on unexpected errors
                self._record_error("poll loop error", exc)
            if self._stop_event.is_set():
                break
            self._wake_event.wait(self._current_wait_interval())

    def _drain_fleet_messages(self, fleet_id: str, since: int) -> Tuple[List[Mapping[str, Any]], int, bool]:
        drained: List[Mapping[str, Any]] = []
        cursor = since
        capped = False
        for _ in range(_MAX_DRAIN_PAGES):
            page = self._board_db.read_messages(fleet_id, since=cursor, limit=_PAGE_LIMIT)
            if not page:
                break
            page_max = max((int(m.get("seq") or 0) for m in page), default=cursor)
            drained.extend(page)
            if page_max <= cursor:
                break
            cursor = page_max
            if len(page) < _PAGE_LIMIT:
                break
        else:
            capped = True
        return drained, cursor, capped

    def _deliver_message(
        self,
        fleet_id: str,
        msg: Mapping[str, Any],
        members: Sequence[Mapping[str, Any]],
        channels: Sequence[Mapping[str, Any]],
        target_map: Mapping[str, str],
    ) -> int:
        sender = str(msg.get("agent") or msg.get("sender") or "").strip().lower()
        seq = int(msg.get("seq") or 0)
        t0 = time.monotonic()
        delivered_targets: List[str] = []
        for target in resolve_wake_targets(msg, members, channels):
            low_target = str(target).strip().lower()
            if not low_target or low_target == sender:
                continue
            canonical_target = target_map.get(low_target)
            if canonical_target is None:
                continue
            if not self.mark_delivered(fleet_id, canonical_target, seq):
                with self._lock:
                    self._dedup_skips += 1
                continue
            try:
                res = self._deliver_fn(fleet_id, canonical_target, format_peer_followup(msg), seq=seq)
            except Exception as exc:  # noqa: BLE001 — isolate per-target delivery failures
                self._record_error(f"delivery error for {fleet_id}/{canonical_target} #{seq}", exc)
                continue
            if isinstance(res, Mapping) and res.get("ok") is False:
                self._record_error(f"delivery rejected for {fleet_id}/{canonical_target} #{seq}", res.get("error") or res)
            else:
                delivered_targets.append(canonical_target)
        if delivered_targets:
            local_elapsed_ms = max(0.0, (time.monotonic() - t0) * 1000.0)
            relay_latency_ms = _compute_relay_latency_ms(msg, local_elapsed_ms)
            with self._lock:
                self._relayed_count += len(delivered_targets)
                self._last_latency_ms = relay_latency_ms
                self._latency_sum_ms += relay_latency_ms
                self._latency_samples += 1
                self._last_activity_mono = time.monotonic()
            recorded_peer = False
            if sender != "coordinator" and bool(msg.get("direct_peer")):
                record_fn = getattr(self._board_db, "record_peer_relay_telemetry", None)
                explicit_peers = {str(t).strip().lower() for t in (msg.get("peer_targets") or ()) if str(t).strip()}
                peer_targets = [
                    t for t in delivered_targets
                    if t.lower() != "coordinator" and (not msg.get("broadcast") or not explicit_peers or t.lower() in explicit_peers)
                ]
                if peer_targets and callable(record_fn):
                    try:
                        record_fn(fleet_id, seq, targets=peer_targets, latency_ms=relay_latency_ms)
                        recorded_peer = True
                    except Exception as exc:  # noqa: BLE001 — telemetry persistence must not break relay
                        self._record_error(f"record_peer_relay_telemetry failed for {fleet_id} #{seq}", exc)
            if not recorded_peer:
                record_relay_fn = getattr(self._board_db, "record_relay_telemetry", None)
                if callable(record_relay_fn):
                    try:
                        record_relay_fn(fleet_id, seq, latency_ms=relay_latency_ms, direct_peer=False, relay_channel="board_wakeup")
                    except Exception as exc:  # noqa: BLE001 — telemetry persistence must not break relay
                        self._record_error(f"record_relay_telemetry failed for {fleet_id} #{seq}", exc)
        return len(delivered_targets)

    def _poll_fleet(self, fleet_id: str, target_map: Mapping[str, str]) -> int:
        with self._lock:
            since = self._cursors.get(fleet_id, 0)
        try:
            messages, max_seq, capped = self._drain_fleet_messages(fleet_id, since)
        except Exception as exc:  # noqa: BLE001 — isolate per-fleet DB read failures
            if self._db_missing():
                self._stop_event.set()
                return 0
            self._record_error(f"read_messages failed for {fleet_id}", exc)
            return 0
        if capped:
            with self._lock:
                self._bypass_stat_skip = True
                self._force_poll_gen += 1
        if not messages:
            return 0
        with self._lock:
            self._last_activity_mono = time.monotonic()
        actionable = [m for m in messages if str(m.get("kind") or "").strip().lower() != "brief"]
        if not actionable:
            with self._lock:
                self._set_cursor_locked(fleet_id, max_seq)
            return 0
        try:
            members = self._board_db.list_members(fleet_id)
            channels = self._board_db.list_channels(fleet_id, include_archived=True)
        except Exception as exc:  # noqa: BLE001 — isolate per-fleet roster/channel read failures
            self._record_error(f"metadata read failed for {fleet_id}", exc)
            return 0
        eff_targets = dict(target_map)
        try:
            fresh_raw = (self._active_targets_fn() or {}).get(fleet_id) or ()
            eff_targets = {str(t).strip().lower(): str(t).strip() for t in fresh_raw if str(t).strip()}
        except Exception:  # noqa: BLE001 — fall back to snapshot target_map
            pass
        delivered = sum(self._deliver_message(fleet_id, msg, members, channels, eff_targets) for msg in actionable)
        with self._lock:
            self._set_cursor_locked(fleet_id, max_seq)
        return delivered

    def poll_once(self) -> int:
        """Poll all fleets with active targets once, fast-skipping SQLite when DB/WAL/wake stats are unchanged."""
        if self._db_missing():
            self._stop_event.set()
            return 0
        try:
            raw_active = self._active_targets_fn() or {}
        except Exception as exc:  # noqa: BLE001 — isolate active_targets_fn failures
            self._record_error("active_targets_fn failed", exc)
            return 0
        active_fleets: List[Tuple[str, Dict[str, str]]] = []
        for raw_fid, raw_targets in raw_active.items():
            fid = str(raw_fid).strip()
            if not fid or not raw_targets:
                continue
            target_map = {str(t).strip().lower(): str(t).strip() for t in raw_targets if str(t).strip()}
            if target_map:
                active_fleets.append((fid, target_map))
        if not active_fleets:
            return 0

        active_key = tuple(sorted((fid, tuple(sorted(tmap.keys()))) for fid, tmap in active_fleets))
        now_mono = time.monotonic()
        with self._lock:
            gen_before = self._force_poll_gen
            bypass = self._bypass_stat_skip
            last_sig = self._last_db_sig
            last_active = self._last_active_key
            last_full = self._last_full_poll_mono
            errors_before = self._errors

        sig_before = _stat_db_signature(getattr(self._board_db, "db_path", None))
        within_safety_window = self._stat_skip_max_age_s > 0.0 and (now_mono - last_full) < self._stat_skip_max_age_s
        if not bypass and within_safety_window and sig_before is not None and last_sig == sig_before and last_active == active_key:
            with self._lock:
                self._stat_skips += 1
            return 0

        with self._lock:
            self._polls += 1
        delivered = sum(self._poll_fleet(fid, target_map) for fid, target_map in active_fleets)
        with self._lock:
            if self._errors == errors_before and self._force_poll_gen == gen_before:
                self._last_db_sig = sig_before
                self._last_active_key = active_key
                self._last_full_poll_mono = now_mono
                self._bypass_stat_skip = False
        return delivered


__all__ = [
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_RELAY_POLL_INTERVAL_S",
    "IDLE_BACKOFF_AFTER_SECONDS",
    "IDLE_POLL_INTERVAL_SECONDS",
    "MAX_RELAY_DEDUP",
    "MAX_RELAY_LATENCY_MS",
    "PeerWakeupRelay",
    "STAT_SKIP_MAX_AGE_SECONDS",
    "format_peer_followup",
]
