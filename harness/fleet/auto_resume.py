# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Bounded, deterministic, $0-coordinator-cost Auto-Resume Nudge Controller (`harness/fleet/auto_resume.py`)."""

from __future__ import annotations

from collections import OrderedDict
import math
import os
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

DEFAULT_MAX_AUTO_NUDGES: int = 3
MIN_MAX_AUTO_NUDGES: int = 0
MAX_AUTO_NUDGES_CAP: int = 5

DEFAULT_AUTO_NUDGE_COOLDOWN_S: float = 25.0
MIN_AUTO_NUDGE_COOLDOWN_S: float = 0.0
MAX_AUTO_NUDGE_COOLDOWN_S: float = 300.0

ENV_MAX_AUTO_NUDGES: str = "AGYIS_FLEET_MAX_AUTO_NUDGES"
ENV_AUTO_NUDGE_COOLDOWN_S: str = "AGYIS_FLEET_AUTO_NUDGE_COOLDOWN_S"

EXEMPT_AUTO_RESUME_ROLES = frozenset({"monitor", "coordinator"})
TERMINAL_MEMBER_STATES = frozenset({"killed", "stopped", "done", "failed", "stalled"})
STALL_ESCALATION_AGENT: str = "fleet-driver"

MAX_TRACKED_WORKERS: int = 256
_BOARD_SCAN_PAGE_SIZE: int = 200
_MAX_BOARD_SCAN_PAGES: int = 20

_FENCED_CODE_RE = re.compile(r"(`{3,})[\s\S]*?\1")
_DOUBLE_INLINE_CODE_RE = re.compile(r"``[^\n]*?``")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_TERMINAL_POST_TAG_RE = re.compile(r"\[(?:done|blocker|need-human)\]", re.IGNORECASE)
_EXEMPT_WORKER_NAME_RE = re.compile(r"^(?:coordinator|monitor|fleet-monitor|narrator)(?:-\d+)?$", re.IGNORECASE)

ClockFn = Callable[[], float]
SendTurnFn = Callable[..., Dict[str, Any]]


def _strip_code_spans(text: str) -> str:
    if not text or "`" not in text:
        return text or ""
    cleaned = _FENCED_CODE_RE.sub("\n", text)
    cleaned = _DOUBLE_INLINE_CODE_RE.sub(" ", cleaned)
    return _INLINE_CODE_RE.sub(" ", cleaned)


def clamp_max_auto_nudges(raw: Any, *, default: int = DEFAULT_MAX_AUTO_NUDGES) -> int:
    """Parse and clamp max_auto_nudges into [0, 5] (0 disables auto-resume)."""
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, str) and not raw.strip():
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(MIN_MAX_AUTO_NUDGES, min(val, MAX_AUTO_NUDGES_CAP))


def clamp_auto_nudge_cooldown_s(raw: Any, *, default: float = DEFAULT_AUTO_NUDGE_COOLDOWN_S) -> float:
    """Parse and clamp auto_nudge_cooldown_s into [0.0, 300.0] monotonic seconds."""
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, str) and not raw.strip():
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(val):
        return default
    return max(MIN_AUTO_NUDGE_COOLDOWN_S, min(val, MAX_AUTO_NUDGE_COOLDOWN_S))


def resolve_auto_resume_config(
    *,
    max_auto_nudges: Any = None,
    auto_nudge_cooldown_s: Any = None,
    spec: Optional[Mapping[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, float]:
    """Resolve `(max_auto_nudges, cooldown_s)` with precedence: explicit > spec > env > defaults."""
    env_map = os.environ if env is None else env
    spec_map = spec if isinstance(spec, Mapping) else {}

    raw_max = max_auto_nudges
    if raw_max is None and "max_auto_nudges" in spec_map and spec_map["max_auto_nudges"] is not None:
        raw_max = spec_map["max_auto_nudges"]
    if raw_max is None or (isinstance(raw_max, str) and not raw_max.strip()):
        raw_max = env_map.get(ENV_MAX_AUTO_NUDGES)

    raw_cd = auto_nudge_cooldown_s
    if raw_cd is None and "auto_nudge_cooldown_s" in spec_map and spec_map["auto_nudge_cooldown_s"] is not None:
        raw_cd = spec_map["auto_nudge_cooldown_s"]
    if raw_cd is None or (isinstance(raw_cd, str) and not raw_cd.strip()):
        raw_cd = env_map.get(ENV_AUTO_NUDGE_COOLDOWN_S)

    return clamp_max_auto_nudges(raw_max), clamp_auto_nudge_cooldown_s(raw_cd)


def read_board_head_seq(board_db: Any, fleet_id: str) -> int:
    """Return the latest message seq on `board_db` for `fleet_id` (0 if empty or unavailable)."""
    if board_db is None or not fleet_id:
        return 0
    read_fn = getattr(board_db, "read_messages", None)
    if not callable(read_fn):
        return 0
    try:
        latest = read_fn(fleet_id, limit=1)
    except Exception:  # noqa: BLE001 — fail open for minimal mock DBs
        return 0
    return max((int(m.get("seq") or 0) for m in (latest or ())), default=0)


def is_exempt_worker(role: str, worker_name: str = "") -> bool:
    """Return True if a member's role or canonical role-worker name is exempt from auto-resume."""
    if str(role or "").strip().lower() in EXEMPT_AUTO_RESUME_ROLES:
        return True
    clean_name = str(worker_name or "").strip()
    return bool(clean_name and _EXEMPT_WORKER_NAME_RE.match(clean_name))


def is_terminal_worker_post(msg: Mapping[str, Any]) -> bool:
    """Return True if a worker board post signals `[done]`, `[blocker]`, or `[need-human]`."""
    if not isinstance(msg, Mapping):
        return False
    kind = str(msg.get("kind") or "").strip().lower()
    if kind == "brief":
        return False
    if bool(msg.get("is_done")) or bool(msg.get("is_blocker")) or kind in {"done", "blocker"}:
        return True
    return bool(_TERMINAL_POST_TAG_RE.search(_strip_code_spans(str(msg.get("text") or ""))))


def has_terminal_post_since(board_db: Any, fleet_id: str, worker_name: str, since_seq: int) -> bool:
    """Return True if `worker_name` posted `[done]`, `[blocker]`, or `[need-human]` after `since_seq`."""
    low_worker = str(worker_name or "").strip().lower()
    if not low_worker or board_db is None:
        return False
    cursor = max(0, int(since_seq or 0))
    for _ in range(_MAX_BOARD_SCAN_PAGES):
        page = board_db.read_messages(fleet_id, since=cursor, limit=_BOARD_SCAN_PAGE_SIZE)
        if not page:
            return False
        page_max = cursor
        for msg in page:
            seq = int(msg.get("seq") or 0)
            if seq > page_max:
                page_max = seq
            if seq <= since_seq:
                continue
            if str(msg.get("agent") or "").strip().lower() == low_worker and is_terminal_worker_post(msg):
                return True
        if page_max <= cursor or len(page) < _BOARD_SCAN_PAGE_SIZE:
            return False
        cursor = page_max
    return False


def format_auto_resume_nudge(nudge_num: int, max_nudges: int) -> str:
    """Format the concise stdin NDJSON auto-resume nudge turn."""
    return (
        f"[FLEET-AUTO-RESUME nudge={int(nudge_num)}/{int(max_nudges)}] "
        "Your previous turn ended in waiting before posting [done] or [blocker] on the Fleet Board. "
        "Check any completed background builds/tests, finish your verified commit, "
        "and post '@coordinator [done] ...' (or '@coordinator [blocker] ...' if blocked)."
    )


def format_stall_escalation(worker_name: str, max_nudges: int, *, steps: int, activity: str) -> str:
    """Format the single `[stall]` board escalation after exhausting auto-resume nudges."""
    raw_act = " ".join(str(activity or "").split()).replace("`", "'")[:160]
    clean_act = _TERMINAL_POST_TAG_RE.sub(r"`\g<0>`", raw_act) if raw_act else "none"
    return (
        f"@coordinator [stall] Worker '{worker_name}' entered waiting {int(max_nudges)}x "
        f"without posting `[done]` or `[blocker]` (steps={max(0, int(steps))}; last activity: {clean_act})."
    )


def format_eof_stall_escalation(
    worker_name: str, *, steps: int, activity: str, exit_code: Optional[int] = None
) -> str:
    """Format a single bounded `[stall]` escalation when a worker stream hits EOF without `[done]`."""
    raw_act = " ".join(str(activity or "").split()).replace("`", "'")[:160]
    clean_act = _TERMINAL_POST_TAG_RE.sub(r"`\g<0>`", raw_act) if raw_act else "none"
    rc_part = f", rc={exit_code}" if isinstance(exit_code, int) else ""
    return (
        f"@coordinator [stall] Worker '{worker_name}' stream exited before posting `[done]` or `[blocker]` "
        f"(steps={max(0, int(steps))}{rc_part}; last activity: {clean_act})."
    )


def note_handle_stream_state(
    handle: Any, state: str, *, prev_state: str, clock: Optional[ClockFn] = None
) -> None:
    """Track monotonic `waiting_since_mono` when a worker enters or leaves `waiting`."""
    if str(state or "").strip().lower() == "waiting":
        if str(prev_state or "").strip().lower() != "waiting" or getattr(handle, "waiting_since_mono", None) is None:
            eff_clock = clock or getattr(handle, "_waiting_clock", None) or time.monotonic
            handle.waiting_since_mono = float(eff_clock())
            handle._waiting_clock = eff_clock
    else:
        handle.waiting_since_mono = None


def prepare_turn_dispatch(
    handle: Any, *, pre_seq: int = 0, is_auto_nudge: bool = False
) -> Optional[Dict[str, Any]]:
    """Update handle dispatch fields before writing a turn; returns metadata_patch if prior nudges reset."""
    if is_auto_nudge:
        handle.waiting_since_mono = None
        return None
    had_prior = bool(int(getattr(handle, "auto_nudges_sent", 0) or 0) > 0 or getattr(handle, "auto_resume_escalated", False))
    handle.last_dispatch_seq = max(int(getattr(handle, "last_dispatch_seq", 0) or 0), max(0, int(pre_seq or 0)))
    handle.auto_nudges_sent = 0
    handle.auto_resume_escalated = False
    handle.waiting_since_mono = None
    return {"auto_nudges_sent": 0, "auto_resume_escalated": False} if had_prior else None


class AutoResumeTracker:
    """Bounded, deterministic, $0-coordinator-cost auto-resume nudge & `[stall]` controller."""

    def __init__(
        self,
        board_db: Any,
        send_turn_fn: SendTurnFn,
        *,
        max_auto_nudges: Optional[int] = None,
        cooldown_s: Optional[float] = None,
        auto_nudge_cooldown_s: Optional[float] = None,
        clock: Optional[ClockFn] = None,
        env: Optional[Mapping[str, str]] = None,
        on_escalation: Optional[Callable[[str, Mapping[str, Any]], Any]] = None,
    ) -> None:
        raw_cd = cooldown_s if cooldown_s is not None else auto_nudge_cooldown_s
        eff_max, eff_cd = resolve_auto_resume_config(
            max_auto_nudges=max_auto_nudges, auto_nudge_cooldown_s=raw_cd, env=env
        )
        self.board_db = board_db
        self._send_turn_fn = send_turn_fn
        self.max_auto_nudges: int = eff_max
        self.cooldown_s: float = eff_cd
        self._clock: ClockFn = clock or time.monotonic
        self._on_escalation = on_escalation
        self._lock = threading.RLock()
        self._satisfied: OrderedDict[Tuple[str, str], Tuple[int, int]] = OrderedDict()

    def forget(self, fleet_id: str, worker_name: str) -> None:
        """Clear cached terminal-post satisfaction for a re-registered or stopped worker."""
        with self._lock:
            self._satisfied.pop((str(fleet_id or ""), str(worker_name or "")), None)

    def _cache_satisfied(self, key: Tuple[str, str], token: Tuple[int, int]) -> None:
        self._satisfied[key] = token
        self._satisfied.move_to_end(key)
        while len(self._satisfied) > MAX_TRACKED_WORKERS:
            self._satisfied.popitem(last=False)

    def _check_memory_gates(self, handle: Any) -> Tuple[Optional[Dict[str, Any]], int, Tuple[int, int]]:
        if self.max_auto_nudges <= 0:
            return {"action": "noop", "reason": "disabled"}, 0, (0, 0)
        if str(getattr(handle, "transport", "") or "").strip().lower() != "headless_stream":
            return {"action": "noop", "reason": "unsupported_transport"}, 0, (0, 0)
        if not handle.is_alive():
            return {"action": "noop", "reason": "not_alive"}, 0, (0, 0)
        w_name = str(getattr(handle, "worker_name", "") or "")
        if is_exempt_worker(str(getattr(handle, "role", "") or ""), w_name):
            return {"action": "noop", "reason": "exempt_role"}, 0, (0, 0)
        if bool(getattr(handle, "auto_resume_escalated", False)):
            return {"action": "noop", "reason": "already_escalated"}, 0, (0, 0)
        if str(getattr(handle, "state", "") or "").strip().lower() != "waiting":
            handle.waiting_since_mono = None
            return {"action": "noop", "reason": "not_waiting"}, 0, (0, 0)
        turns = int(getattr(handle, "turns_sent", 0) or 0)
        if turns < 1:
            return {"action": "noop", "reason": "no_turns_sent"}, 0, (0, 0)

        fid = str(getattr(handle, "fleet_id", "") or "")
        dispatch_seq = max(0, int(getattr(handle, "last_dispatch_seq", 0) or 0))
        sat_token = (dispatch_seq, turns)
        if self._satisfied.get((fid, w_name)) == sat_token:
            return {"action": "noop", "reason": "terminal_post_cached"}, dispatch_seq, sat_token

        now = float(self._clock())
        waiting_since = getattr(handle, "waiting_since_mono", None)
        waiting_clock = getattr(handle, "_waiting_clock", None)
        clock_mismatch = waiting_clock is not None and (waiting_clock is time.monotonic) != (self._clock is time.monotonic)
        if waiting_since is None or clock_mismatch:
            handle.waiting_since_mono = now
            handle._waiting_clock = self._clock
            waiting_since = now
        elapsed = now - float(waiting_since)
        if (elapsed + 1e-9) < self.cooldown_s:
            return {
                "action": "noop",
                "reason": "cooldown_pending",
                "elapsed_s": round(max(0.0, elapsed), 3),
                "cooldown_s": self.cooldown_s,
            }, dispatch_seq, sat_token
        return None, dispatch_seq, sat_token

    def _trigger_nudge(self, handle: Any, fid: str, w_name: str, sent: int) -> Dict[str, Any]:
        next_k = sent + 1
        nudge_text = format_auto_resume_nudge(next_k, self.max_auto_nudges)
        handle.auto_nudges_sent = next_k
        handle.waiting_since_mono = None
        turn_res = self._send_turn_fn(handle, nudge_text, board_db=self.board_db, is_auto_nudge=True)
        if not isinstance(turn_res, Mapping) or not turn_res.get("ok"):
            handle.auto_nudges_sent = sent
            return {
                "action": "error",
                "fleet_id": fid,
                "worker": w_name,
                "error": str((turn_res or {}).get("error") or "send_turn_failed"),
            }
        self.board_db.update_member_activity(fid, w_name, metadata_patch={"auto_nudges_sent": next_k})
        return {
            "action": "nudge",
            "fleet_id": fid,
            "worker": w_name,
            "nudge": next_k,
            "max_auto_nudges": self.max_auto_nudges,
            "turn_result": dict(turn_res),
        }

    def _trigger_escalation(
        self, handle: Any, fid: str, w_name: str, sent: int, member: Mapping[str, Any]
    ) -> Dict[str, Any]:
        handle.auto_resume_escalated = True
        handle.state = "stalled"
        handle.waiting_since_mono = None
        steps = max(int(getattr(handle, "steps", 0) or 0), int(member.get("steps") or 0))
        last_activity = str(member.get("activity") or "").strip() or "none"
        stall_text = format_stall_escalation(w_name, self.max_auto_nudges, steps=steps, activity=last_activity)
        self.board_db.update_member_activity(
            fid,
            w_name,
            state="stalled",
            activity=f"stalled after {self.max_auto_nudges} auto-resume nudges",
            metadata_patch={"auto_nudges_sent": sent, "auto_resume_escalated": True},
        )
        posted = self.board_db.post_message(fid, STALL_ESCALATION_AGENT, stall_text, kind="stall")
        if self._on_escalation is not None:
            try:
                self._on_escalation(fid, posted)
            except Exception:  # noqa: BLE001 — wakeup callback must never break stall escalation
                pass
        return {
            "action": "escalate",
            "fleet_id": fid,
            "worker": w_name,
            "auto_nudges_sent": sent,
            "max_auto_nudges": self.max_auto_nudges,
            "message": posted,
        }

    def check_handle(self, handle: Any) -> Dict[str, Any]:
        """Evaluate one worker handle and trigger a bounded nudge or single `[stall]` escalation."""
        with self._lock:
            early, dispatch_seq, sat_token = self._check_memory_gates(handle)
            if early is not None:
                return early

            fid = str(getattr(handle, "fleet_id", "") or "")
            w_name = str(getattr(handle, "worker_name", "") or "")
            fleet = self.board_db.get_fleet(fid)
            if fleet is None or str(fleet.get("status") or "").strip().lower() != "active":
                return {"action": "noop", "reason": "fleet_inactive"}

            member = self.board_db.get_member(fid, w_name)
            if member is None:
                return {"action": "noop", "reason": "member_missing"}

            db_role = str(member.get("role") or "").strip().lower()
            if is_exempt_worker(db_role, w_name):
                if db_role in EXEMPT_AUTO_RESUME_ROLES:
                    handle.role = db_role
                return {"action": "noop", "reason": "exempt_role"}
            if str(member.get("state") or "").strip().lower() in TERMINAL_MEMBER_STATES:
                return {"action": "noop", "reason": "member_terminal"}

            if has_terminal_post_since(self.board_db, fid, w_name, dispatch_seq):
                self._cache_satisfied((fid, w_name), sat_token)
                return {"action": "noop", "reason": "terminal_post_present"}

            if str(getattr(handle, "state", "") or "").strip().lower() != "waiting" or not handle.is_alive():
                return {"action": "noop", "reason": "state_changed"}

            sent = max(0, int(getattr(handle, "auto_nudges_sent", 0) or 0))
            if sent < self.max_auto_nudges:
                return self._trigger_nudge(handle, fid, w_name, sent)
            return self._trigger_escalation(handle, fid, w_name, sent, member)

    def escalate_stream_eof(
        self, handle: Any, *, prev_state: str = "", exit_code: Optional[int] = None
    ) -> Dict[str, Any]:
        """Post ONE bounded `@coordinator [stall]` when a live non-exempt worker exits without `[done]`."""
        with self._lock:
            if str(getattr(handle, "transport", "") or "").strip().lower() != "headless_stream":
                return {"action": "noop", "reason": "unsupported_transport"}
            if bool(getattr(handle, "auto_resume_escalated", False)):
                return {"action": "noop", "reason": "already_escalated"}
            eff_prev = (prev_state or str(getattr(handle, "state", "") or "")).strip().lower()
            if eff_prev in {"killed", "stopped", "done", "stalled"}:
                return {"action": "noop", "reason": "handle_terminal"}
            fid = str(getattr(handle, "fleet_id", "") or "")
            w_name = str(getattr(handle, "worker_name", "") or "")
            if is_exempt_worker(str(getattr(handle, "role", "") or ""), w_name):
                return {"action": "noop", "reason": "exempt_role"}
            fleet = self.board_db.get_fleet(fid)
            if fleet is None or str(fleet.get("status") or "").strip().lower() != "active":
                return {"action": "noop", "reason": "fleet_inactive"}
            member = self.board_db.get_member(fid, w_name)
            if member is None:
                return {"action": "noop", "reason": "member_missing"}
            db_role = str(member.get("role") or "").strip().lower()
            if is_exempt_worker(db_role, w_name):
                return {"action": "noop", "reason": "exempt_role"}
            db_state = str(member.get("state") or "").strip().lower()
            if db_state in {"killed", "stopped", "done", "stalled"}:
                return {"action": "noop", "reason": "member_terminal"}
            meta = member.get("metadata") if isinstance(member.get("metadata"), Mapping) else {}
            if bool(meta.get("auto_resume_escalated")):
                handle.auto_resume_escalated = True
                return {"action": "noop", "reason": "already_escalated"}
            dispatch_seq = max(0, int(getattr(handle, "last_dispatch_seq", 0) or 0))
            sat_token = (dispatch_seq, int(getattr(handle, "turns_sent", 0) or 0))
            if self._satisfied.get((fid, w_name)) == sat_token or has_terminal_post_since(
                self.board_db, fid, w_name, dispatch_seq
            ):
                self._cache_satisfied((fid, w_name), sat_token)
                return {"action": "noop", "reason": "terminal_post_present"}

            handle.auto_resume_escalated = True
            handle.waiting_since_mono = None
            steps = max(int(getattr(handle, "steps", 0) or 0), int(member.get("steps") or 0))
            last_activity = str(member.get("activity") or "").strip() or "none"
            stall_text = format_eof_stall_escalation(
                w_name, steps=steps, activity=last_activity, exit_code=exit_code
            )
            self.board_db.update_member_activity(
                fid, w_name, metadata_patch={"auto_resume_escalated": True, "eof_without_terminal_post": True}
            )
            posted = self.board_db.post_message(fid, STALL_ESCALATION_AGENT, stall_text, kind="stall")
            return {"action": "escalate_eof", "fleet_id": fid, "worker": w_name, "message": posted}

    def check_handles(self, handles: Iterable[Any], *, fleet_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Evaluate handles and return only non-noop actions (nudges, escalations, errors)."""
        actions: List[Dict[str, Any]] = []
        for h in handles:
            if fleet_id is not None and str(getattr(h, "fleet_id", "") or "") != fleet_id:
                continue
            res = self.check_handle(h)
            if res.get("action") != "noop":
                actions.append(res)
        return actions


__all__ = [
    "AutoResumeTracker",
    "ClockFn",
    "DEFAULT_AUTO_NUDGE_COOLDOWN_S",
    "DEFAULT_MAX_AUTO_NUDGES",
    "ENV_AUTO_NUDGE_COOLDOWN_S",
    "ENV_MAX_AUTO_NUDGES",
    "EXEMPT_AUTO_RESUME_ROLES",
    "MAX_AUTO_NUDGES_CAP",
    "MAX_AUTO_NUDGE_COOLDOWN_S",
    "MAX_TRACKED_WORKERS",
    "MIN_AUTO_NUDGE_COOLDOWN_S",
    "MIN_MAX_AUTO_NUDGES",
    "STALL_ESCALATION_AGENT",
    "SendTurnFn",
    "TERMINAL_MEMBER_STATES",
    "clamp_auto_nudge_cooldown_s",
    "clamp_max_auto_nudges",
    "format_auto_resume_nudge",
    "format_eof_stall_escalation",
    "format_stall_escalation",
    "has_terminal_post_since",
    "is_exempt_worker",
    "is_terminal_worker_post",
    "note_handle_stream_state",
    "prepare_turn_dispatch",
    "read_board_head_seq",
    "resolve_auto_resume_config",
]
