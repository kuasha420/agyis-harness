# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib stale monitor cursor watchdog and silent token burn cap (#198)."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

DEFAULT_STALE_CURSOR_WARN_STEPS = 50
DEFAULT_STALE_CURSOR_HARD_STEPS = 100
DEFAULT_STALE_CURSOR_WARN_TOKENS = 75_000
DEFAULT_STALE_CURSOR_HARD_TOKENS = 150_000

STALE_CURSOR_HALT_REASON = "stale_monitor_cursor_cap"
_INACTIVE_STATES = frozenset({"killed", "stopped", "done"})
_MONITOR_NAME_RE = re.compile(r"^(?:monitor|fleet-monitor)(?:-\d+)?$", re.IGNORECASE)


def is_monitor_member(role: str, name: str = "") -> bool:
    """Return True if a fleet member is a monitor by role or canonical name."""
    if str(role or "").strip().lower() == "monitor":
        return True
    return bool(_MONITOR_NAME_RE.match(str(name or "").strip()))


def _safe_nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def is_cursor_halted(member: Mapping[str, Any]) -> bool:
    """Return True when a member is currently stopped by the stale monitor cursor watchdog."""
    if str(member.get("state") or "").strip().lower() != "stopped":
        return False
    meta = member.get("metadata") if isinstance(member.get("metadata"), Mapping) else {}
    if not meta.get("cursor_halted_at"):
        return False
    return meta.get("cursor_halted_read_seq") == member.get("last_read_seq")


def evaluate_monitor_cursor(
    member: Mapping[str, Any],
    *,
    head_seq: int,
    warn_steps: int = DEFAULT_STALE_CURSOR_WARN_STEPS,
    hard_steps: int = DEFAULT_STALE_CURSOR_HARD_STEPS,
    warn_tokens: int = DEFAULT_STALE_CURSOR_WARN_TOKENS,
    hard_tokens: int = DEFAULT_STALE_CURSOR_HARD_TOKENS,
) -> Dict[str, Any]:
    """Evaluate a monitor member's read cursor lag and silent step/token burn.

    Returns a verdict dict with keys:
      is_monitor, cursor_lag, silent_steps, silent_tokens,
      severity ("ok" | "warn" | "halt"), should_post_warning, should_halt,
      reason, summary.
    """
    role = str(member.get("role") or "")
    name = str(member.get("name") or "")
    is_mon = is_monitor_member(role, name)
    state = str(member.get("state") or "").strip().lower()
    meta = member.get("metadata") if isinstance(member.get("metadata"), Mapping) else {}

    last_read_seq = _safe_nonneg_int(member.get("last_read_seq"))
    eff_head = _safe_nonneg_int(head_seq)
    cursor_lag = max(0, eff_head - last_read_seq)

    steps = _safe_nonneg_int(member.get("steps"))
    tokens_used = _safe_nonneg_int(member.get("tokens_used"))
    steps_base = _safe_nonneg_int(meta.get("steps_at_last_read"))
    tokens_base = _safe_nonneg_int(meta.get("tokens_at_last_read"))
    silent_steps = max(0, steps - min(steps, steps_base))
    silent_tokens = max(0, tokens_used - min(tokens_used, tokens_base))

    verdict: Dict[str, Any] = {
        "is_monitor": is_mon,
        "cursor_lag": cursor_lag,
        "silent_steps": silent_steps,
        "silent_tokens": silent_tokens,
        "severity": "ok",
        "should_post_warning": False,
        "should_halt": False,
        "reason": "",
        "summary": "",
    }
    if not is_mon or state in _INACTIVE_STATES:
        return verdict

    eff_warn_steps = max(1, int(warn_steps))
    eff_hard_steps = max(eff_warn_steps, int(hard_steps))
    eff_warn_tokens = max(1, int(warn_tokens))
    eff_hard_tokens = max(eff_warn_tokens, int(hard_tokens))

    reason = ""
    severity = "ok"
    if cursor_lag > 0 and (silent_steps >= eff_hard_steps or silent_tokens >= eff_hard_tokens):
        severity = "halt"
        reason = "stale_cursor_hard_cap"
    elif silent_steps >= eff_hard_steps * 2 or silent_tokens >= eff_hard_tokens * 2:
        severity = "halt"
        reason = "silent_burn_hard_cap"
    elif cursor_lag > 0 and (silent_steps >= eff_warn_steps or silent_tokens >= eff_warn_tokens):
        severity = "warn"
        reason = "stale_cursor_warn"

    if severity == "ok":
        return verdict

    already_warned = bool(meta.get("cursor_warned_at")) and meta.get("cursor_warned_read_seq") == last_read_seq
    already_halted = bool(meta.get("cursor_halted_at")) and meta.get("cursor_halted_read_seq") == last_read_seq
    verdict["severity"] = severity
    verdict["reason"] = reason
    verdict["should_halt"] = (severity == "halt") and not already_halted
    verdict["should_post_warning"] = (severity == "warn") and not already_warned
    verdict["summary"] = (
        f"monitor `{name or 'monitor'}` cursor #{last_read_seq}/#{eff_head} "
        f"(lag={cursor_lag}, silent_steps={silent_steps}, silent_tokens={silent_tokens}, reason={reason})"
    )
    return verdict


def record_member_read_cursor(
    board_db: Any,
    fleet_id: str,
    agent: str,
    *,
    max_returned_seq: int = 0,
    since: Optional[int] = None,
    head_seq: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Advance a member's `last_read_seq` monotonically on board read and reset silent burn baseline."""
    eff_agent = str(agent or "").strip()
    if not eff_agent:
        return None
    member = board_db.get_member(fleet_id, eff_agent)
    if member is None:
        return None

    cur_read_seq = _safe_nonneg_int(member.get("last_read_seq"))
    eff_seq = max(cur_read_seq, _safe_nonneg_int(max_returned_seq))
    if since is not None and head_seq is not None:
        since_clamped = min(_safe_nonneg_int(since), _safe_nonneg_int(head_seq))
        if since_clamped > eff_seq:
            eff_seq = since_clamped

    if eff_seq <= cur_read_seq:
        return member

    meta_patch: Dict[str, Any] = {
        "steps_at_last_read": _safe_nonneg_int(member.get("steps")),
        "tokens_at_last_read": _safe_nonneg_int(member.get("tokens_used")),
        "cursor_warned_at": "",
        "cursor_warned_read_seq": None,
        "cursor_halted_at": "",
        "cursor_halted_read_seq": None,
    }
    return board_db.update_member_activity(
        fleet_id,
        eff_agent,
        last_read_seq=eff_seq,
        metadata_patch=meta_patch,
    )


def advance_read_cursor_from_messages(
    board_db: Any,
    fleet_id: str,
    agent: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    since: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Advance `agent`'s read cursor using returned messages plus the current board tail head_seq."""
    eff_agent = str(agent or "").strip()
    if not eff_agent:
        return None
    max_ret = max((_safe_nonneg_int(m.get("seq")) for m in messages), default=0)
    tail = board_db.read_messages(fleet_id, since=None, limit=1)
    head_seq = max(max_ret, max((_safe_nonneg_int(m.get("seq")) for m in tail), default=0))
    return record_member_read_cursor(board_db, fleet_id, eff_agent, max_returned_seq=max_ret, since=since, head_seq=head_seq)


def enforce_monitor_cursor_watchdog(
    board_db: Any,
    fleet_id: str,
    member_name: str,
    member: Mapping[str, Any],
    *,
    handle: Any = None,
    on_cursor_halt: Optional[Callable[[str, str, str], Any]] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Evaluate and enforce monitor stale-cursor warning/halt deduped via member metadata."""
    updated = dict(member)
    tail = board_db.read_messages(fleet_id, since=None, limit=1)
    head_seq = max((_safe_nonneg_int(m.get("seq")) for m in tail), default=0)
    verdict = evaluate_monitor_cursor(updated, head_seq=head_seq)
    if not (verdict.get("is_monitor") and (verdict.get("should_post_warning") or verdict.get("should_halt"))):
        return updated, None
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    read_seq = _safe_nonneg_int(updated.get("last_read_seq"))
    if verdict.get("should_halt"):
        updated = board_db.update_member_activity(
            fleet_id, member_name, state="stopped", activity="Halted: stale monitor cursor cap",
            metadata_patch={
                "cursor_halted_at": now_iso,
                "cursor_halted_read_seq": read_seq,
                "halt_reason": STALE_CURSOR_HALT_REASON,
            },
        ) or updated
        if handle is not None:
            handle.state = "stopped"
        board_db.post_message(
            fleet_id, "coordinator",
            f"@coordinator [stall] {verdict['summary']} — halted monitor to stop silent token burn.",
            kind="stall",
        )
        if on_cursor_halt is not None:
            on_cursor_halt(fleet_id, member_name, STALE_CURSOR_HALT_REASON)
    elif verdict.get("should_post_warning"):
        updated = board_db.update_member_activity(
            fleet_id, member_name,
            metadata_patch={"cursor_warned_at": now_iso, "cursor_warned_read_seq": read_seq},
        ) or updated
        board_db.post_message(fleet_id, "coordinator", f"@coordinator [stall] {verdict['summary']}", kind="stall")
    return updated, verdict


def run_stream_watchdog_and_halt(
    board_db: Any, fleet_id: str, worker_name: str, updated: Optional[Dict[str, Any]], handle: Any = None,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Run monitor cursor watchdog safely for a stream event, returning `(member, halt_needed)`."""
    if updated is None:
        return None, False
    try:
        updated, verdict = enforce_monitor_cursor_watchdog(board_db, fleet_id, worker_name, updated, handle=handle)
        return updated, bool(verdict and verdict.get("should_halt"))
    except Exception:  # noqa: BLE001 — watchdog must never break stream ingestion
        return updated, False
