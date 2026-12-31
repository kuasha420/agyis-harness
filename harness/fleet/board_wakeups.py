# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Dual-mode zero-token Anchor coordinator wakeup coalescer (`harness/fleet/board_wakeups.py`).

Extracted mid-layer module shared by `board_server.py` (Desktop sidecar reactive
push) and `board_driver.py` (CLI / stream driver fallback) with strictly acyclic
imports (ZERO imports from `board_server` or `board_driver`).
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from harness.crosstalk.crosstalk import steer_conversation
from harness.fleet.board_db import FleetBoardDB
from harness.utils.state import utc_now_iso

logger = logging.getLogger(__name__)

MAX_FLEET_TOKENS = 64
MAX_PENDING_WAKE_EVENTS = 64
DEFAULT_WAKEUP_WINDOW_SECONDS = 1.5
FAST_WAKEUP_WINDOW_SECONDS = 0.35
MAX_WAKE_LATENCY_MS = 60_000.0

ClockFn = Callable[[], float]
LsSenderFn = Callable[[str, str, Dict[str, Any]], Dict[str, Any]]


def has_desktop_ls_env(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True when Desktop Antigravity LS / agentapi environment variables are configured."""
    src = os.environ if env is None else env
    if str(src.get("ANTIGRAVITY_AGENTAPI_EXE") or "").strip():
        return True
    return bool(
        str(src.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
        and str(src.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    )


def should_wake_coordinator(msg: Mapping[str, Any]) -> bool:
    """Return True if a board post targets `coordinator` or signals worker `[done]`/`[stall]`/`[blocker]`."""
    if not isinstance(msg, Mapping):
        return False
    raw_targets = msg.get("wake_targets")
    if isinstance(raw_targets, (list, tuple, set)):
        if any(str(t).strip().lower() == "coordinator" for t in raw_targets):
            return True
    sender = str(msg.get("agent") or "").strip().lower()
    return sender != "coordinator" and bool(msg.get("is_done") or msg.get("is_stall") or msg.get("is_blocker"))


def _event_relay_latency_ms(created_at: Any, now_epoch: float) -> float:
    """Compute clamped wakeup relay latency (ms) from an ISO-8601 UTC `created_at` timestamp."""
    if not isinstance(created_at, str) or not created_at.strip():
        return 0.0
    try:
        dt = datetime.fromisoformat(created_at.strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    raw_ms = (now_epoch - dt.timestamp()) * 1000.0
    return round(min(MAX_WAKE_LATENCY_MS, max(0.0, raw_ms)), 1)


def _record_batch_relay_telemetry(
    board_db: Optional[FleetBoardDB],
    fleet_id: str,
    events: Sequence[Dict[str, Any]],
    *,
    wake_mode: str,
) -> Optional[float]:
    """Record `delivered_at` + `relay_latency_ms` for each flushed message; return max latency ms."""
    if board_db is None or not events:
        return None
    record_fn = getattr(board_db, "record_relay_telemetry", None)
    now_epoch = time.time()
    delivered_iso = utc_now_iso()
    latest_latency: Optional[float] = None
    for ev in events:
        seq = int(ev.get("seq") or 0)
        if seq <= 0:
            continue
        lat_ms = _event_relay_latency_ms(ev.get("created_at"), now_epoch)
        latest_latency = lat_ms if latest_latency is None else max(latest_latency, lat_ms)
        if callable(record_fn):
            try:
                record_fn(
                    fleet_id, seq, latency_ms=lat_ms, delivered_at=delivered_iso,
                    direct_peer=False, relay_channel=wake_mode,
                )
            except (sqlite3.Error, OSError) as exc:
                logger.warning("Failed to record relay telemetry for %s#%s: %s", fleet_id, seq, exc)
    return latest_latency


class WakeupCoalescer:
    """Dual-mode zero-token Anchor coordinator wakeup coalescer (waiter-lease gated + SendAgentMessage fallback)."""

    def __init__(
        self,
        *,
        window_seconds: float = DEFAULT_WAKEUP_WINDOW_SECONDS,
        fast_window_seconds: float = FAST_WAKEUP_WINDOW_SECONDS,
        max_batch: int = MAX_PENDING_WAKE_EVENTS,
        clock: Optional[ClockFn] = None,
        ls_sender: Optional[LsSenderFn] = None,
        agentapi_exe: Optional[str] = None,
        ls_address: Optional[str] = None,
        csrf_token: Optional[str] = None,
        board_db: Optional[FleetBoardDB] = None,
        enable_timer: Optional[bool] = None,
    ) -> None:
        self.window_seconds = max(0.0, float(window_seconds))
        self.fast_window_seconds = min(self.window_seconds, max(0.0, float(fast_window_seconds)))
        self.max_batch = max(1, min(int(max_batch), MAX_PENDING_WAKE_EVENTS))
        self._clock: ClockFn = clock or time.monotonic
        self._enable_timer: bool = (clock is None) if enable_timer is None else bool(enable_timer)
        self._ls_sender = ls_sender
        self._agentapi_exe = agentapi_exe
        self._ls_address = ls_address
        self._csrf_token = csrf_token
        self._board_db = board_db
        self._pending: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()
        self._window_deadline: Dict[str, float] = {}
        self._fleet_cids: Dict[str, str] = {}
        self._last_nudged_seq: Dict[str, int] = {}
        self._timer: Optional[threading.Timer] = None
        self._inflight_timer: Optional[threading.Thread] = None
        self._timer_deadline: Optional[float] = None
        self._closed: bool = False
        self._lock = threading.RLock()

    def _evict_oldest_fleet_if_needed(self) -> None:
        while len(self._pending) > MAX_FLEET_TOKENS:
            old_fid, _ = self._pending.popitem(last=False)
            self._window_deadline.pop(old_fid, None)
            self._fleet_cids.pop(old_fid, None)
            self._last_nudged_seq.pop(old_fid, None)

    def _schedule_timer_locked(self, now: float) -> None:
        if not self._enable_timer or self._closed or not self._window_deadline:
            return
        earliest = min(self._window_deadline.values())
        if self._timer is not None and self._timer_deadline is not None and self._timer_deadline <= earliest + 1e-6:
            return
        if self._timer is not None:
            self._timer.cancel()
        delay = max(0.005, earliest - now)
        timer = threading.Timer(delay, self._on_timer_fire)
        timer.daemon = True
        timer.name = "agyis-wakeup-coalescer"
        self._timer = timer
        self._timer_deadline = earliest
        timer.start()

    def _on_timer_fire(self) -> None:
        cur = threading.current_thread()
        with self._lock:
            self._inflight_timer = cur
            if self._timer is cur:
                self._timer = None
                self._timer_deadline = None
            if self._closed:
                self._inflight_timer = None
                return
        try:
            self.flush_due()
        finally:
            with self._lock:
                if self._inflight_timer is cur:
                    self._inflight_timer = None
                if not self._closed and self._window_deadline:
                    self._schedule_timer_locked(self._clock())

    def close(self) -> None:
        """Cancel any pending daemon coalescing timer and await any in-flight flush cleanly."""
        with self._lock:
            self._closed = True
            timer, self._timer, self._timer_deadline = self._timer, None, None
            inflight = self._inflight_timer
        if timer is not None:
            timer.cancel()
        cur = threading.current_thread()
        for t in (timer, inflight):
            if t is not None and t is not cur and t.is_alive():
                t.join(timeout=1.0)

    def pending_count(self, fleet_id: str) -> int:
        with self._lock:
            return len(self._pending.get(fleet_id, ()))

    def enqueue(
        self,
        fleet_id: str,
        message: Mapping[str, Any],
        *,
        coordinator_cid: str = "",
        force_flush: bool = False,
        urgent: bool = False,
        board_db: Optional[FleetBoardDB] = None,
    ) -> Dict[str, Any]:
        """Queue a wakeable event and flush when window elapses, batch fills, or force_flush=True."""
        seq, now = int(message.get("seq") or 0), self._clock()
        kind = str(message.get("kind") or "post").strip().lower()
        is_done = bool(message.get("is_done", False))
        is_stall = bool(message.get("is_stall", False))
        is_blocker = bool(message.get("is_blocker", False))
        is_direct_peer = bool(message.get("direct_peer", False))
        is_urgent = bool(urgent) or is_done or is_stall or is_blocker or kind in {"done", "stall", "blocker"} or is_direct_peer
        eff_window = self.fast_window_seconds if is_urgent else self.window_seconds
        with self._lock:
            if seq > 0 and seq <= self._last_nudged_seq.get(fleet_id, 0):
                return {"ok": True, "skipped": True, "reason": "already_nudged", "fleet_id": fleet_id, "seq": seq}
            bucket = self._pending.setdefault(fleet_id, [])
            self._pending.move_to_end(fleet_id)
            if coordinator_cid.strip():
                self._fleet_cids[fleet_id] = coordinator_cid.strip()
            self._evict_oldest_fleet_if_needed()
            if seq <= 0 or not any(int(ev.get("seq") or 0) == seq for ev in bucket):
                bucket.append({
                    "seq": seq, "agent": str(message.get("agent") or ""),
                    "channel": str(message.get("channel") or "main"), "kind": kind or "post",
                    "text": str(message.get("text") or ""),
                    "created_at": str(message.get("created_at") or ""),
                    "is_done": is_done, "is_stall": is_stall, "is_blocker": is_blocker, "direct_peer": is_direct_peer,
                })
                if len(bucket) > self.max_batch:
                    del bucket[: len(bucket) - self.max_batch]
            candidate_deadline = now + eff_window
            prev_deadline = self._window_deadline.get(fleet_id)
            deadline = candidate_deadline if prev_deadline is None else min(prev_deadline, candidate_deadline)
            self._window_deadline[fleet_id] = deadline
            should_flush = force_flush or (now + 1e-9) >= deadline or len(bucket) >= self.max_batch
            pending_len = len(bucket)
            if not should_flush:
                self._schedule_timer_locked(now)

        if should_flush:
            return self.flush(fleet_id, coordinator_cid=coordinator_cid, board_db=board_db)
        return {
            "ok": True, "queued": True, "flushed": False, "fleet_id": fleet_id,
            "pending_count": pending_len, "window_seconds": eff_window, "urgent": is_urgent,
        }

    def flush_due(
        self, fleet_id: Optional[str] = None, *, coordinator_cid: str = "", board_db: Optional[FleetBoardDB] = None
    ) -> List[Dict[str, Any]]:
        """Flush any fleet whose coalescing deadline has elapsed according to the pluggable clock."""
        now = self._clock()
        with self._lock:
            candidates = [fleet_id] if fleet_id is not None else list(self._pending.keys())
            due = [fid for fid in candidates if self._pending.get(fid) and (now + 1e-9) >= self._window_deadline.get(fid, now)]
        return [self.flush(fid, coordinator_cid=coordinator_cid, board_db=board_db) for fid in due]

    @staticmethod
    def _format_wake_text(fleet_id: str, events: Sequence[Dict[str, Any]]) -> Tuple[List[int], str]:
        seqs = [int(ev["seq"]) for ev in events if int(ev.get("seq") or 0) > 0]
        seq_str = ",".join(str(s) for s in seqs) if seqs else "0"
        lines = [f"[FLEET-WAKE fleet={fleet_id} seqs={seq_str}]"]
        for ev in events[:12]:
            snippet = str(ev.get("text") or "").replace("\n", " ").strip()[:140]
            tag = " [done]" if ev.get("is_done") else (" [stall]" if ev.get("is_stall") else (" [blocker]" if ev.get("is_blocker") else ""))
            lines.append(f"- #{ev.get('seq', 0)} {ev.get('agent', '?')}{tag}: {snippet}")
        if len(events) > 12:
            lines.append(f"- (+{len(events) - 12} more coalesced events)")
        return seqs, "\n".join(lines)

    def _deliver_desktop_ls(self, coordinator_cid: str, wake_text: str, fleet_id: str) -> Dict[str, Any]:
        if self._ls_sender is not None:
            return self._ls_sender(
                coordinator_cid, wake_text,
                {
                    "fleet_id": fleet_id, "title": "Fleet update",
                    "ls_address": self._ls_address, "csrf_token": self._csrf_token, "agentapi_exe": self._agentapi_exe,
                },
            )
        return steer_conversation(
            coordinator_cid, wake_text, title="Fleet update", caller_cid=f"fleet:{fleet_id}",
            intent="fleet_wake", transport="auto",
            agentapi_exe=self._agentapi_exe, ls_address=self._ls_address, csrf_token=self._csrf_token,
        )

    def flush(self, fleet_id: str, *, coordinator_cid: str = "", board_db: Optional[FleetBoardDB] = None) -> Dict[str, Any]:
        """Flush buffered events with waiter-lease suppression, atomic wake cursor CAS, and LS fallback."""
        with self._lock:
            events = list(self._pending.pop(fleet_id, ()))
            self._window_deadline.pop(fleet_id, None)
            queued_cid = self._fleet_cids.pop(fleet_id, "")
        if not events:
            return {"ok": True, "flushed": False, "fleet_id": fleet_id, "coalesced_count": 0, "seqs": []}

        eff_db = board_db or self._board_db
        seqs, wake_text = self._format_wake_text(fleet_id, events)
        max_seq = max(seqs) if seqs else 0

        if eff_db is not None and eff_db.has_active_waiter(fleet_id):
            return {
                "ok": True, "flushed": False, "suppressed": True, "mode": "background_wait_event",
                "fallback": False, "fleet_id": fleet_id, "seqs": seqs, "coalesced_count": len(events),
            }

        eff_cid = (coordinator_cid or queued_cid).strip()
        if not eff_cid and eff_db is not None:
            fleet_row = eff_db.get_fleet(fleet_id)
            eff_cid = str(fleet_row.get("coordinator_cid") or "").strip() if fleet_row else ""

        fallback_reason = "missing_coordinator_cid"
        if eff_cid:
            if eff_db is not None and max_seq > 0 and not eff_db.claim_wake_cursor(fleet_id, max_seq):
                with self._lock:
                    self._last_nudged_seq[fleet_id] = max(self._last_nudged_seq.get(fleet_id, 0), max_seq)
                return {
                    "ok": True, "flushed": False, "skipped": True, "suppressed": True,
                    "reason": "already_claimed", "mode": "already_claimed",
                    "fleet_id": fleet_id, "coordinator_cid": eff_cid, "seqs": seqs, "coalesced_count": len(events),
                }
            try:
                ls_res = self._deliver_desktop_ls(eff_cid, wake_text, fleet_id)
            except Exception as exc:  # noqa: BLE001 — fail open to CLI wait-event fallback
                ls_res = {"success": False, "error": str(exc)}
            if ls_res.get("success") or ls_res.get("ok"):
                with self._lock:
                    self._last_nudged_seq[fleet_id] = max(self._last_nudged_seq.get(fleet_id, 0), max_seq)
                if eff_db is not None:
                    wake_lat_ms = _record_batch_relay_telemetry(eff_db, fleet_id, events, wake_mode="desktop_ls")
                    patch: Dict[str, Any] = {"last_nudged_seq": max_seq, "last_wake_mode": "desktop_ls", "last_wake_seqs": seqs}
                    if wake_lat_ms is not None:
                        patch["last_wake_latency_ms"] = wake_lat_ms
                    eff_db.update_member_activity(fleet_id, "coordinator", metadata_patch=patch)
                return {
                    "ok": True, "flushed": True, "mode": "desktop_ls", "fallback": False,
                    "transport_used": str(ls_res.get("transport_used") or "agentapi"),
                    "fleet_id": fleet_id, "coordinator_cid": eff_cid, "seqs": seqs,
                    "coalesced_count": len(events), "message": wake_text,
                }
            fallback_reason = str(ls_res.get("error") or ls_res.get("status") or "ls_unavailable")

        with self._lock:
            self._last_nudged_seq[fleet_id] = max(self._last_nudged_seq.get(fleet_id, 0), max_seq)
        ndjson_event = {
            "event": "fleet_wake", "fleet_id": fleet_id, "seqs": seqs, "head_seq": max_seq,
            "coalesced_count": len(events), "message": wake_text, "created_at": utc_now_iso(strip_microseconds=True),
        }
        if eff_db is not None:
            wake_lat_ms = _record_batch_relay_telemetry(eff_db, fleet_id, events, wake_mode="cli_wait_event")
            patch = {
                "last_nudged_seq": max_seq, "last_wake_mode": "cli_wait_event",
                "last_wake_seqs": seqs, "last_wake_fallback_reason": fallback_reason,
            }
            if wake_lat_ms is not None:
                patch["last_wake_latency_ms"] = wake_lat_ms
            eff_db.update_member_activity(fleet_id, "coordinator", metadata_patch=patch)
        return {
            "ok": True, "flushed": True, "mode": "cli_wait_event", "fallback": True, "fallback_reason": fallback_reason,
            "fleet_id": fleet_id, "coordinator_cid": eff_cid, "seqs": seqs,
            "coalesced_count": len(events), "message": wake_text, "ndjson_event": ndjson_event,
        }


__all__ = [
    "ClockFn",
    "DEFAULT_WAKEUP_WINDOW_SECONDS",
    "FAST_WAKEUP_WINDOW_SECONDS",
    "LsSenderFn",
    "MAX_FLEET_TOKENS",
    "MAX_PENDING_WAKE_EVENTS",
    "WakeupCoalescer",
    "has_desktop_ls_env",
    "should_wake_coordinator",
]
