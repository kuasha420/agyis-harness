# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Coordinator waiter leases, atomic wake cursor CAS, and sub-50ms coalescing event watcher."""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import sqlite3
import stat
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union
import uuid

from harness.fleet.board_mentions import resolve_wake_targets
from harness.utils.sqlite import get_db_connection
from harness.utils.state import utc_now_iso

MAX_WAITER_SCAN_LIMIT = 200
ClockFn = Callable[[], float]
SleepFn = Callable[[float], None]


def _connect_waiter_db(db_path: Path, *, isolation_level: Any = "") -> sqlite3.Connection:
    if isolation_level == "":
        return get_db_connection(db_path, timeout=15.0, row_factory=True, read_only=False, wal_mode=True)
    return get_db_connection(
        db_path, timeout=15.0, row_factory=True, read_only=False, isolation_level=isolation_level, wal_mode=True
    )


class _FleetBoardWaiterMixin:
    """Coordinator waiter lease & atomic wake-cursor mixin (`coordinator_waiters`, `fleets.last_woken_seq`)."""

    db_path: Path

    def register_waiter_lease(
        self,
        fleet_id: str,
        waiter_id: str,
        *,
        pid: int = 0,
        since_seq: int = 0,
        ttl_seconds: float = 15.0,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Register or renew a coordinator waiter lease row with an epoch expiration timestamp."""
        fid, wid = (fleet_id or "").strip(), (waiter_id or "").strip()
        if not fid or not wid:
            raise ValueError("fleet_id and waiter_id must not be empty.")
        now_ts = float(now) if now is not None else time.time()
        expires_at = now_ts + max(0.0, float(ttl_seconds))
        updated_at = utc_now_iso(strip_microseconds=True)
        sql = (
            "INSERT INTO coordinator_waiters (fleet_id, waiter_id, pid, since_seq, expires_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(fleet_id, waiter_id) DO UPDATE SET "
            "pid=excluded.pid, since_seq=excluded.since_seq, expires_at=excluded.expires_at, updated_at=excluded.updated_at"
        )
        with contextlib.closing(_connect_waiter_db(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM coordinator_waiters WHERE fleet_id = ? AND expires_at < ?", (fid, now_ts))
                conn.execute(sql, (fid, wid, int(pid or 0), max(0, int(since_seq or 0)), expires_at, updated_at))
            row = conn.execute(
                "SELECT * FROM coordinator_waiters WHERE fleet_id = ? AND waiter_id = ?", (fid, wid)
            ).fetchone()
        return dict(row) if row is not None else {}

    def refresh_waiter_lease(
        self,
        fleet_id: str,
        waiter_id: str,
        *,
        since_seq: Optional[int] = None,
        ttl_seconds: float = 15.0,
        now: Optional[float] = None,
    ) -> bool:
        """Extend an existing waiter lease TTL (and optionally update since_seq); returns True if updated."""
        fid, wid = (fleet_id or "").strip(), (waiter_id or "").strip()
        if not fid or not wid:
            return False
        now_ts = float(now) if now is not None else time.time()
        expires_at = now_ts + max(0.0, float(ttl_seconds))
        updated_at = utc_now_iso(strip_microseconds=True)
        with contextlib.closing(_connect_waiter_db(self.db_path)) as conn:
            with conn:
                if since_seq is not None:
                    cur = conn.execute(
                        "UPDATE coordinator_waiters SET since_seq = ?, expires_at = ?, updated_at = ? "
                        "WHERE fleet_id = ? AND waiter_id = ?",
                        (max(0, int(since_seq)), expires_at, updated_at, fid, wid),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE coordinator_waiters SET expires_at = ?, updated_at = ? WHERE fleet_id = ? AND waiter_id = ?",
                        (expires_at, updated_at, fid, wid),
                    )
            return cur.rowcount > 0

    def release_waiter_lease(self, fleet_id: str, waiter_id: str) -> bool:
        """Delete a coordinator waiter lease row cleanly; returns True if a row was removed."""
        fid, wid = (fleet_id or "").strip(), (waiter_id or "").strip()
        if not fid or not wid:
            return False
        with contextlib.closing(_connect_waiter_db(self.db_path)) as conn:
            with conn:
                cur = conn.execute("DELETE FROM coordinator_waiters WHERE fleet_id = ? AND waiter_id = ?", (fid, wid))
            return cur.rowcount > 0

    def has_active_waiter(self, fleet_id: str, *, now: Optional[float] = None) -> bool:
        """Prune expired leases (`expires_at < now`) for `fleet_id` and return True if any live lease remains."""
        fid = (fleet_id or "").strip()
        if not fid:
            return False
        now_ts = float(now) if now is not None else time.time()
        with contextlib.closing(_connect_waiter_db(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM coordinator_waiters WHERE fleet_id = ? AND expires_at < ?", (fid, now_ts))
            row = conn.execute(
                "SELECT 1 FROM coordinator_waiters WHERE fleet_id = ? AND expires_at >= ? LIMIT 1", (fid, now_ts)
            ).fetchone()
        return row is not None

    def claim_wake_cursor(self, fleet_id: str, max_seq: int) -> bool:
        """Atomically advance `fleets.last_woken_seq` via BEGIN IMMEDIATE CAS; returns True iff this caller won."""
        fid, target_seq = (fleet_id or "").strip(), int(max_seq or 0)
        if not fid or target_seq <= 0:
            return False
        with contextlib.closing(_connect_waiter_db(self.db_path, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "UPDATE fleets SET last_woken_seq = ? WHERE fleet_id = ? AND last_woken_seq < ?",
                    (target_seq, fid, target_seq),
                )
                claimed = cur.rowcount == 1
                conn.execute("COMMIT")
                return claimed
            except Exception:
                with contextlib.suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
                raise


class _WaiterTerminated(Exception):
    """Internal signal exception raised on SIGTERM so `wait_for_board_event` releases its lease cleanly."""


def _read_wake_sentinel(db_path: Optional[Union[str, Path]]) -> Optional[Tuple[int, int, str]]:
    """Read `board_wake.seq` mtime/ino/token safely (rejecting symlinks & :memory:) in <0.05ms."""
    if not isinstance(db_path, (str, Path)):
        return None
    raw = str(db_path).strip()
    if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
        return None
    sentinel = Path(raw).parent / "board_wake.seq"
    try:
        st = os.lstat(sentinel)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > 256:
            return None
        fd = os.open(sentinel, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > 256:
                return None
            tok = os.read(fd, 256).decode("utf-8", errors="replace").strip()
        finally:
            os.close(fd)
        return (st.st_mtime_ns, st.st_ino, tok)
    except OSError:
        return None


def _is_urgent_board_msg(msg: Mapping[str, Any]) -> bool:
    kind = str(msg.get("kind") or "").strip().lower()
    return bool(msg.get("is_done") or msg.get("is_stall") or msg.get("is_blocker") or kind in {"done", "stall", "blocker"})


def _scan_matching_messages(
    board_db: Any,
    fleet_id: str,
    cursor: int,
    *,
    target: Optional[str],
    norm_target: str,
    channel: Optional[str],
    any_message: bool,
) -> Tuple[List[Dict[str, Any]], int]:
    new_msgs = board_db.read_messages(fleet_id, since=cursor, channel=channel, limit=MAX_WAITER_SCAN_LIMIT)
    if not new_msgs:
        return [], cursor
    members = board_db.list_members(fleet_id)
    channels = board_db.list_channels(fleet_id, include_archived=True)
    known = {str(m.get("name") or "").lower() for m in members}
    eff_members = list(members)
    if norm_target and norm_target not in known:
        eff_members.append({"name": target, "role": "coordinator" if norm_target == "coordinator" else "worker", "state": "waiting"})
    coord_killed = any(
        str(m.get("name") or "").lower() == "coordinator" and str(m.get("state") or "").lower() == "killed"
        for m in members
    )
    matched: List[Dict[str, Any]] = []
    next_cursor = cursor
    for msg in new_msgs:
        next_cursor = max(next_cursor, int(msg.get("seq") or 0))
        wakes = resolve_wake_targets(msg, eff_members, channels)
        msg["wake_targets"] = wakes
        if any_message or not norm_target or norm_target in {t.lower() for t in wakes}:
            matched.append(msg)
        elif (
            norm_target == "coordinator"
            and not coord_killed
            and str(msg.get("agent") or "").lower() != "coordinator"
            and _is_urgent_board_msg(msg)
        ):
            matched.append(msg)
    return matched, next_cursor


def _install_sigterm_waiter_guard() -> Tuple[bool, Any]:
    if threading.current_thread() is not threading.main_thread():
        return False, None
    try:
        prev = signal.getsignal(signal.SIGTERM)
        def _on_term(_signum: int, _frame: Any) -> None:
            raise _WaiterTerminated()
        signal.signal(signal.SIGTERM, _on_term)
        return True, prev
    except (ValueError, OSError):
        return False, None


def _resolve_wait_timings(
    *, poll_interval: float, sentinel_interval: Optional[float], coalesce_urgent: Optional[float],
    coalesce_normal: Optional[float], clock: Optional[ClockFn], sleeper: Optional[SleepFn],
) -> Tuple[float, float, float, float]:
    eff_poll = max(0.01, float(poll_interval))
    eff_sentinel = max(0.005, float(sentinel_interval)) if sentinel_interval is not None else (min(0.04, eff_poll) if sleeper is None else eff_poll)
    default_zero = clock is not None or sleeper is not None
    eff_c_urgent = max(0.0, float(coalesce_urgent)) if coalesce_urgent is not None else (0.0 if default_zero else 0.35)
    eff_c_normal = max(0.0, float(coalesce_normal)) if coalesce_normal is not None else (0.0 if default_zero else 1.5)
    return eff_poll, eff_sentinel, eff_c_urgent, eff_c_normal


def _append_unique_events(matched: List[Dict[str, Any]], seen_seqs: set[int], batch: List[Dict[str, Any]]) -> None:
    for ev in batch:
        seq_i = int(ev.get("seq") or 0)
        if seq_i <= 0 or seq_i not in seen_seqs:
            seen_seqs.add(seq_i)
            matched.append(ev)


def _event_relay_latency_ms(created_at: Any, now_epoch: float) -> float:
    raw = str(created_at or "").strip()
    if not raw:
        return 0.0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return round(max(0.0, (now_epoch - dt.timestamp()) * 1000.0), 1)


def _finalize_wait_result(
    board_db: Any, fleet_id: str, since: int, cursor: int, matched: List[Dict[str, Any]], *, claim_cursor: bool
) -> Dict[str, Any]:
    record_fn = getattr(board_db, "record_relay_telemetry", None)
    if callable(record_fn) and matched:
        now_epoch = time.time()
        delivered_iso = utc_now_iso()
        for ev in matched:
            seq = int(ev.get("seq") or 0)
            if seq <= 0:
                continue
            lat_ms = _event_relay_latency_ms(ev.get("created_at"), now_epoch)
            try:
                updated = record_fn(
                    fleet_id,
                    seq,
                    latency_ms=lat_ms,
                    delivered_at=delivered_iso,
                    direct_peer=False,
                    relay_channel="cli_wait_event",
                )
            except (sqlite3.Error, OSError):
                updated = None
            if isinstance(updated, dict):
                if updated.get("delivered_at") is not None:
                    ev["delivered_at"] = updated["delivered_at"]
                if updated.get("relay_latency_ms") is not None:
                    ev["relay_latency_ms"] = updated["relay_latency_ms"]
    max_seq = max((int(m.get("seq") or 0) for m in matched), default=cursor)
    claimed = board_db.claim_wake_cursor(fleet_id, max_seq) if (claim_cursor and max_seq > 0) else False
    return {
        "ok": True, "timed_out": False, "fleet_id": fleet_id, "since": since,
        "head_seq": cursor, "coalesced_count": len(matched), "cursor_claimed": claimed, "events": matched,
    }


def _compute_coalesce_end(
    matched: List[Dict[str, Any]], coalesce_end: Optional[float], now_mono: float, deadline: float,
    eff_c_urgent: float, eff_c_normal: float,
) -> float:
    has_urgent = any(_is_urgent_board_msg(m) for m in matched)
    win = eff_c_urgent if has_urgent else eff_c_normal
    if coalesce_end is None:
        return min(deadline, now_mono + win) if win > 0.0 else now_mono
    return min(coalesce_end, now_mono + eff_c_urgent) if (has_urgent and eff_c_urgent < eff_c_normal) else coalesce_end


def wait_for_board_event(
    board_db: Any,
    fleet_id: str,
    *,
    since: int = 0,
    target: Optional[str] = "coordinator",
    channel: Optional[str] = None,
    any_message: bool = False,
    timeout: float = 300.0,
    poll_interval: float = 0.15,
    sentinel_interval: Optional[float] = None,
    register_lease: Optional[bool] = None,
    lease_ttl_seconds: float = 15.0,
    lease_refresh_seconds: float = 5.0,
    coalesce_urgent: Optional[float] = None,
    coalesce_normal: Optional[float] = None,
    claim_cursor: bool = True,
    waiter_id: Optional[str] = None,
    clock: Optional[ClockFn] = None,
    sleeper: Optional[SleepFn] = None,
) -> Dict[str, Any]:
    """Watch `board_wake.seq` (<50ms) + bounded WAL fallback with waiter lease & coalescing window."""
    eff_clock, eff_sleep = clock or time.monotonic, sleeper or time.sleep
    deadline = eff_clock() + max(0.0, float(timeout))
    eff_poll, eff_sentinel, eff_c_urgent, eff_c_normal = _resolve_wait_timings(
        poll_interval=poll_interval, sentinel_interval=sentinel_interval,
        coalesce_urgent=coalesce_urgent, coalesce_normal=coalesce_normal, clock=clock, sleeper=sleeper,
    )
    cursor, norm_target = max(0, int(since or 0)), (target or "").strip().lower()
    use_lease = (norm_target == "coordinator") if register_lease is None else bool(register_lease)
    eff_wid = (waiter_id or "").strip() or f"waiter_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    refresh_s = max(0.1, float(lease_refresh_seconds))

    sig_installed, prev_sigterm = _install_sigterm_waiter_guard() if use_lease else (False, None)
    last_lease_refresh = eff_clock()
    if use_lease:
        with contextlib.suppress(sqlite3.Error, ValueError):
            board_db.register_waiter_lease(fleet_id, eff_wid, pid=os.getpid(), since_seq=cursor, ttl_seconds=lease_ttl_seconds)

    last_sentinel = _read_wake_sentinel(board_db.db_path)
    last_db_poll = eff_clock() - eff_poll
    matched: List[Dict[str, Any]] = []
    seen_seqs: set[int] = set()
    coalesce_end: Optional[float] = None
    try:
        while True:
            now_mono = eff_clock()
            if use_lease and (now_mono - last_lease_refresh) >= refresh_s:
                with contextlib.suppress(sqlite3.Error):
                    board_db.refresh_waiter_lease(fleet_id, eff_wid, since_seq=cursor, ttl_seconds=lease_ttl_seconds)
                last_lease_refresh = now_mono

            cur_sentinel = _read_wake_sentinel(board_db.db_path)
            db_due = (
                (cur_sentinel is not None and cur_sentinel != last_sentinel)
                or (now_mono - last_db_poll + 1e-9) >= eff_poll
                or (coalesce_end is not None and (now_mono + 1e-9) >= coalesce_end)
            )
            if db_due:
                last_sentinel, last_db_poll = cur_sentinel, now_mono
                batch, cursor = _scan_matching_messages(
                    board_db, fleet_id, cursor, target=target, norm_target=norm_target, channel=channel, any_message=any_message
                )
                _append_unique_events(matched, seen_seqs, batch)
                if matched:
                    coalesce_end = _compute_coalesce_end(matched, coalesce_end, now_mono, deadline, eff_c_urgent, eff_c_normal)
                    if (now_mono + 1e-9) >= coalesce_end:
                        return _finalize_wait_result(board_db, fleet_id, since, cursor, matched, claim_cursor=claim_cursor)

            remaining = (coalesce_end if coalesce_end is not None else deadline) - eff_clock()
            if remaining <= 0:
                if matched:
                    batch, cursor = _scan_matching_messages(
                        board_db, fleet_id, cursor, target=target, norm_target=norm_target, channel=channel, any_message=any_message
                    )
                    _append_unique_events(matched, seen_seqs, batch)
                    return _finalize_wait_result(board_db, fleet_id, since, cursor, matched, claim_cursor=claim_cursor)
                return {"ok": False, "timed_out": True, "fleet_id": fleet_id, "since": since, "head_seq": cursor, "events": []}

            before_sleep = eff_clock()
            eff_sleep(min(eff_sentinel, remaining))
            if matched and eff_clock() <= before_sleep:
                return _finalize_wait_result(board_db, fleet_id, since, cursor, matched, claim_cursor=claim_cursor)
    except _WaiterTerminated:
        return {"ok": False, "timed_out": False, "terminated": True, "fleet_id": fleet_id, "since": since, "head_seq": cursor, "events": []}
    finally:
        if use_lease:
            with contextlib.suppress(sqlite3.Error):
                board_db.release_waiter_lease(fleet_id, eff_wid)
        if sig_installed and prev_sigterm is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(signal.SIGTERM, prev_sigterm)


__all__ = [
    "ClockFn",
    "SleepFn",
    "_FleetBoardWaiterMixin",
    "_read_wake_sentinel",
    "wait_for_board_event",
]
