# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Active subagents context status and inspection CLI command (ADR-014, ADR-025).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.utils import theme
from harness.utils.context import get_active_conversation_id

BARRIER_TERMINAL_STATES: frozenset[str] = frozenset({
    "COMPLETED",
    "PARKED",
    "WAITING",
    "DEAD",
    "STOPPED",
    "KILLED",
})
_DURATION_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|h)?\s*$", re.IGNORECASE)
_MAX_BARRIER_POLLS: int = 10_000


def parse_duration_seconds(raw: Union[str, int, float], *, default: float = 0.0) -> float:
    """Parse numeric or suffixed duration strings (`15`, `15s`, `2m`, `500ms`) into non-negative seconds."""
    if raw is None:
        return max(0.0, float(default))
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if not math.isfinite(val) or val < 0.0:
            raise ValueError(f"Duration must be a finite non-negative number, got {raw!r}")
        return val
    text = str(raw).strip()
    if not text:
        return max(0.0, float(default))
    match = _DURATION_RE.match(text)
    if not match:
        raise ValueError(f"Invalid duration specification: {raw!r}")
    amount = float(match.group(1))
    unit = (match.group(2) or "s").lower()
    multiplier = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}[unit]
    return amount * multiplier


def _normalize_barrier_cids(raw_cids: Optional[Sequence[str]]) -> List[str]:
    """Flatten comma- or whitespace-delimited CID arguments while preserving order."""
    if not raw_cids:
        return []
    out: List[str] = []
    seen: set[str] = set()
    for item in raw_cids:
        for part in re.split(r"[\s,]+", str(item or "").strip()):
            cid = part.strip()
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
    return out


def _default_barrier_state_reader(
    target_cids: Sequence[str],
    *,
    workspace_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    stale_threshold: int = 300,
    dead_threshold: int = 1800,
) -> Dict[str, Dict[str, Any]]:
    """Read live liveness snapshots for barrier CIDs via zero-token `probe_subagent_liveness`."""
    from harness.subagents.liveness import probe_subagent_liveness

    statuses = probe_subagent_liveness(
        workspace_dir=workspace_dir,
        brain_dir=brain_dir,
        show_all=True,
        stale_threshold=stale_threshold,
        dead_threshold=dead_threshold,
    )
    by_cid = {s.conversation_id: s for s in statuses}
    out: Dict[str, Dict[str, Any]] = {}
    for cid in target_cids:
        st = by_cid.get(cid)
        if st is None:
            out[cid] = {
                "conversation_id": cid,
                "role": "unknown",
                "state": "UNKNOWN",
                "last_heartbeat_iso": None,
                "heartbeat_age_seconds": None,
                "activity_token": None,
            }
        else:
            out[cid] = {
                "conversation_id": st.conversation_id,
                "role": st.role,
                "state": st.liveness_state,
                "last_heartbeat_iso": st.last_heartbeat_iso,
                "heartbeat_age_seconds": st.heartbeat_age_seconds,
                "activity_token": st.last_heartbeat_iso,
            }
    return out


def _build_barrier_rows_and_counts(
    target_cids: Sequence[str],
    snapshot: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, int], List[str], Tuple[Tuple[str, str, str], ...]]:
    """Normalize per-CID barrier snapshot rows, status counts, pending CIDs, and activity signature."""
    rows: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {"completed": 0, "waiting": 0, "dead": 0, "active": 0, "unknown": 0}
    pending: List[str] = []
    sig_parts: List[Tuple[str, str, str]] = []

    for cid in target_cids:
        raw = snapshot.get(cid) if isinstance(snapshot, Mapping) else None
        info = dict(raw) if isinstance(raw, Mapping) else {}
        state = str(info.get("state") or info.get("liveness_state") or "UNKNOWN").strip().upper() or "UNKNOWN"
        role = str(info.get("role") or "subagent")
        last_hb = info.get("last_heartbeat_iso")
        activity_tok = info.get("activity_token")
        if activity_tok is None:
            activity_tok = last_hb if last_hb is not None else info.get("step_count", "")
        is_ready = state in BARRIER_TERMINAL_STATES
        if not is_ready:
            pending.append(cid)

        if state == "COMPLETED":
            counts["completed"] += 1
        elif state in {"PARKED", "WAITING", "STOPPED"}:
            counts["waiting"] += 1
        elif state in {"DEAD", "KILLED"}:
            counts["dead"] += 1
        elif state in {"ACTIVE", "STALE", "WORKING", "RUNNING"}:
            counts["active"] += 1
        else:
            counts["unknown"] += 1

        rows.append({
            "conversation_id": cid,
            "role": role,
            "state": state,
            "ready": is_ready,
            "last_heartbeat_iso": last_hb,
            "heartbeat_age_seconds": info.get("heartbeat_age_seconds"),
        })
        sig_parts.append((cid, state, str(activity_tok or "")))

    return rows, counts, pending, tuple(sig_parts)


def wait_for_subagent_barrier(
    cids: Sequence[str],
    *,
    quiet_window_s: float = 15.0,
    timeout_s: float = 300.0,
    poll_interval_s: float = 1.0,
    workspace_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    stale_threshold: int = 300,
    dead_threshold: int = 1800,
    clock: Optional[Callable[[], float]] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    state_reader: Optional[Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Wait until all target subagent CIDs reach waiting/terminal state and remain quiet for `quiet_window_s`."""
    target_cids = _normalize_barrier_cids(cids)
    eff_quiet = max(0.0, float(quiet_window_s))
    eff_timeout = max(0.0, float(timeout_s))
    eff_poll = max(0.01, float(poll_interval_s))
    if not target_cids:
        return {
            "released": False,
            "status": "error",
            "error": "No target subagent CIDs specified (pass --cids cid1,cid2 ...).",
            "cids": [],
            "pending_cids": [],
            "quiet_window_s": eff_quiet,
            "quiet_elapsed_s": 0.0,
            "elapsed_s": 0.0,
            "polls": 0,
            "counts": {"completed": 0, "waiting": 0, "dead": 0, "active": 0, "unknown": 0},
            "subagents": [],
            "summary": "Barrier error: no target CIDs provided.",
        }

    eff_clock = clock or time.monotonic
    eff_sleep = sleeper or time.sleep
    eff_reader = state_reader or (
        lambda ids: _default_barrier_state_reader(
            ids,
            workspace_dir=workspace_dir,
            brain_dir=brain_dir,
            stale_threshold=stale_threshold,
            dead_threshold=dead_threshold,
        )
    )

    start_t = float(eff_clock())
    quiet_since: Optional[float] = None
    last_sig: Optional[Tuple[Tuple[str, str, str], ...]] = None
    polls = 0
    rows: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {"completed": 0, "waiting": 0, "dead": 0, "active": 0, "unknown": 0}
    pending: List[str] = list(target_cids)

    while polls < _MAX_BARRIER_POLLS:
        now = float(eff_clock())
        polls += 1
        snapshot = eff_reader(target_cids)
        rows, counts, pending, sig = _build_barrier_rows_and_counts(target_cids, snapshot)
        elapsed = max(0.0, now - start_t)

        if not pending:
            if quiet_since is None or sig != last_sig:
                quiet_since = now
                last_sig = sig
            quiet_elapsed = max(0.0, now - quiet_since)
            if quiet_elapsed >= eff_quiet:
                summary = (
                    f"Barrier released: {len(target_cids)}/{len(target_cids)} subagents quiet for "
                    f"{quiet_elapsed:.1f}s (completed={counts['completed']}, waiting={counts['waiting']}, dead={counts['dead']})."
                )
                return {
                    "released": True,
                    "status": "released",
                    "cids": target_cids,
                    "pending_cids": [],
                    "quiet_window_s": eff_quiet,
                    "quiet_elapsed_s": round(quiet_elapsed, 3),
                    "elapsed_s": round(elapsed, 3),
                    "polls": polls,
                    "counts": counts,
                    "subagents": rows,
                    "summary": summary,
                }
        else:
            quiet_since = None
            last_sig = sig

        if elapsed >= eff_timeout:
            break

        rem_timeout = max(0.0, eff_timeout - elapsed)
        if not pending and quiet_since is not None:
            rem_quiet = max(0.0, eff_quiet - (now - quiet_since))
            step = min(eff_poll, rem_timeout, rem_quiet)
        else:
            step = min(eff_poll, rem_timeout)
        eff_sleep(max(0.0, step))

    final_now = float(eff_clock())
    final_elapsed = max(0.0, final_now - start_t)
    quiet_elapsed = max(0.0, final_now - quiet_since) if quiet_since is not None else 0.0
    summary = (
        f"Barrier timed out after {final_elapsed:.1f}s: "
        f"{len(target_cids) - len(pending)}/{len(target_cids)} ready, pending={pending}."
    )
    return {
        "released": False,
        "status": "timeout",
        "cids": target_cids,
        "pending_cids": pending,
        "quiet_window_s": eff_quiet,
        "quiet_elapsed_s": round(quiet_elapsed, 3),
        "elapsed_s": round(final_elapsed, 3),
        "polls": polls,
        "counts": counts,
        "subagents": rows,
        "summary": summary,
    }


def render_barrier_cli(result: Dict[str, Any]) -> str:
    """Render one coalesced human-readable summary for `agyis subagents barrier`."""
    lines = [str(result.get("summary") or "")]
    subagents = result.get("subagents") or []
    if subagents:
        headers = ["Conversation ID", "Role", "State", "Ready", "Last Heartbeat"]
        rows = [
            [
                str(s.get("conversation_id") or "")[:16],
                str(s.get("role") or "")[:24],
                str(s.get("state") or "UNKNOWN"),
                "YES" if s.get("ready") else "NO",
                str(s.get("last_heartbeat_iso") or "-"),
            ]
            for s in subagents
        ]
        lines.append(theme.format_table(headers, rows))
    return "\n".join(lines)


def _cmd_subagents_barrier(args: argparse.Namespace) -> int:
    """Execute `agyis subagents barrier --cids ... [--quiet-window 15s] [--timeout 300] [--json]`."""
    try:
        quiet_s = parse_duration_seconds(getattr(args, "quiet_window", "15"), default=15.0)
        timeout_s = parse_duration_seconds(getattr(args, "timeout", "300"), default=300.0)
        poll_s = parse_duration_seconds(getattr(args, "poll_interval", "1.0"), default=1.0)
    except ValueError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"released": False, "status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"Barrier error: {exc}")
        return 1

    raw_cids = getattr(args, "cids", None)
    ws_dir = getattr(args, "workspace", None) or getattr(args, "workspace_dir", None)
    b_dir = getattr(args, "brain_dir", None)
    result = wait_for_subagent_barrier(
        raw_cids or [],
        quiet_window_s=quiet_s,
        timeout_s=timeout_s,
        poll_interval_s=poll_s,
        workspace_dir=ws_dir,
        brain_dir=b_dir,
        stale_threshold=int(getattr(args, "stale_threshold", 300) or 300),
        dead_threshold=int(getattr(args, "dead_threshold", 1800) or 1800),
    )
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(render_barrier_cli(result))
    return 0 if result.get("released") else 1


def format_subagents_table(statuses: List[Any], heartbeat: Optional[dict] = None) -> str:
    """Format a list of SubagentContextStatus as an ASCII table."""
    if not statuses:
        return "No active subagents found."

    if heartbeat is None:
        try:
            from harness.subagents.heartbeat import read_stage_heartbeat
            heartbeat = read_stage_heartbeat()
        except Exception:
            heartbeat = None

    is_active = bool(
        heartbeat
        and not heartbeat.get("is_stale", False)
        and heartbeat.get("status") in {"dispatched", "in_progress", "verifying"}
    )
    stage = heartbeat.get("stage", "") if is_active else ""
    active_agent_id = heartbeat.get("active_agent_id", "") if is_active else ""
    subagent_role = heartbeat.get("subagent_role", "") if is_active else ""

    headers = [
        "Conversation ID",
        "Role",
        "Steps",
        "Tokens",
        "Health Zone",
        "Recommendation",
        "Latency",
    ]
    rows = []
    for s in statuses:
        cid = s.conversation_id[:12] if len(s.conversation_id) > 12 else s.conversation_id
        hz_badge = theme.badge(s.health_zone, s.health_zone) if s.health_zone in {"HEALTHY", "AMBER", "RED_ALERT"} else s.health_zone

        role_display = s.role
        if is_active:
            matches = (
                (active_agent_id and (active_agent_id in s.conversation_id or s.conversation_id in active_agent_id))
                or (stage and stage.lower() in s.role.lower())
                or (subagent_role and s.role.lower() in subagent_role.lower())
                or len(statuses) == 1
            )
            if matches:
                stage_badge = stage.title()
                if f"({stage_badge})" not in role_display:
                    role_display = f"{role_display} ({stage_badge})"

        rows.append([
            cid,
            role_display[:28],
            str(s.step_count),
            f"{s.token_count:,}",
            hz_badge,
            s.recommendation,
            f"{s.latency_ms:.1f}ms",
        ])

    return theme.format_table(headers, rows)


def _format_age_human(age_seconds: float) -> str:
    """Format heartbeat age in seconds to human-readable string."""
    age = int(round(age_seconds))
    if age < 60:
        return f"{age}s ago"
    elif age < 3600:
        mins = age // 60
        secs = age % 60
        return f"{mins}m {secs}s ago"
    else:
        hours = age // 3600
        mins = (age % 3600) // 60
        return f"{hours}h {mins}m ago"


def format_liveness_table(statuses: List[Any]) -> str:
    """Format a list of SubagentLivenessStatus as an ASCII table."""
    if not statuses:
        return "No active subagents found."

    headers = [
        "Conversation ID",
        "Role",
        "Heartbeat Age",
        "Liveness State",
        "Progress Source",
    ]
    rows = []
    for s in statuses:
        cid = s.conversation_id[:12] if len(s.conversation_id) > 12 else s.conversation_id
        st = s.liveness_state
        if st in {"ACTIVE", "STALE", "PARKED", "COMPLETED", "DEAD"}:
            liveness_badge = theme.badge(st, st)
        else:
            liveness_badge = st

        age_display = _format_age_human(s.heartbeat_age_seconds)
        src = "transcript"
        if s.progress_file:
            src = Path(s.progress_file).name

        rows.append([
            cid,
            s.role[:28],
            age_display,
            liveness_badge,
            src,
        ])

    return theme.format_table(headers, rows)


def cmd_subagents(args: argparse.Namespace) -> int:
    """Renders active subagents table, zero-token context health gauge, or coalescing barrier."""
    if getattr(args, "action", None) == "barrier":
        return _cmd_subagents_barrier(args)

    if getattr(args, "liveness", False):
        from harness.subagents.liveness import probe_subagent_liveness
        ws_dir = getattr(args, "workspace", None) or getattr(args, "workspace_dir", None)
        b_dir = getattr(args, "brain_dir", None)
        stale_th = getattr(args, "stale_threshold", 300)
        dead_th = getattr(args, "dead_threshold", 1800)
        conv_id = getattr(args, "session", None) or getattr(args, "conversation_id", None)
        show_all = bool(getattr(args, "all", False))
        liveness_statuses = probe_subagent_liveness(
            workspace_dir=ws_dir,
            brain_dir=b_dir,
            conv_id=conv_id,
            show_all=show_all,
            stale_threshold=stale_th,
            dead_threshold=dead_th,
        )

        if getattr(args, "json", False):
            data = [
                {
                    "conversation_id": s.conversation_id,
                    "role": s.role,
                    "last_heartbeat_iso": s.last_heartbeat_iso,
                    "heartbeat_age_seconds": s.heartbeat_age_seconds,
                    "liveness_state": s.liveness_state,
                    "progress_file": s.progress_file,
                    "is_parked": s.is_parked,
                    "safety_retry_streak": getattr(s, "safety_retry_streak", 0),
                    "safety_retries_remaining": getattr(s, "safety_retries_remaining", None),
                    "safety_warning": getattr(s, "safety_warning", False),
                }
                for s in liveness_statuses
            ]
            print(json.dumps(data, indent=2))
            return 0

        if not liveness_statuses:
            print("No active subagents found.")
            return 0

        if show_all:
            print(f"Agyis Subagent Liveness (All Sessions: {len(liveness_statuses)} subagents):")
        else:
            from harness.subagents.liveness import resolve_active_root_conversation_id
            resolved_id = conv_id or resolve_active_root_conversation_id(brain_dir=b_dir)
            if resolved_id:
                print(f"Agyis Subagent Liveness (Session: {resolved_id[:12]}, {len(liveness_statuses)} active delegates):")
            else:
                print(f"Agyis Subagent Liveness ({len(liveness_statuses)} active subagents):")

        print(format_liveness_table(liveness_statuses))
        warn_rows = [s for s in liveness_statuses if getattr(s, "safety_warning", False)]
        for ws_row in warn_rows:
            rem = getattr(ws_row, "safety_retries_remaining", None)
            rem_txt = f", Retries remaining: {rem}" if rem is not None else ""
            print(
                f"⚠ SAFETY RETRY WARNING: {ws_row.conversation_id[:12]} ({ws_row.role}) "
                f"has {ws_row.safety_retry_streak} consecutive output safety classifier retries{rem_txt}"
            )
        print()
        return 0

    from harness.subagents import list_active_subagent_statuses
    try:
        from harness.subagents.heartbeat import read_stage_heartbeat
        workspace_dir = getattr(args, "workspace_dir", None)
        heartbeat = read_stage_heartbeat(workspace_dir=workspace_dir)
    except Exception:
        heartbeat = None

    brain_dir = getattr(args, "brain_dir", None)
    conv_id = getattr(args, "conv_id", None) or getattr(args, "session", None)
    statuses = list_active_subagent_statuses(brain_dir=brain_dir, root_conv_id=conv_id)

    is_active = bool(
        heartbeat
        and not heartbeat.get("is_stale", False)
        and heartbeat.get("status") in {"dispatched", "in_progress", "verifying"}
    )
    stage = heartbeat.get("stage", "") if is_active else ""
    active_agent_id = heartbeat.get("active_agent_id", "") if is_active else ""
    subagent_role = heartbeat.get("subagent_role", "") if is_active else ""

    if getattr(args, "json", False):
        data = []
        for s in statuses:
            matches = is_active and (
                (active_agent_id and (active_agent_id in s.conversation_id or s.conversation_id in active_agent_id))
                or (stage and stage.lower() in s.role.lower())
                or (subagent_role and s.role.lower() in subagent_role.lower())
                or len(statuses) == 1
            )
            item = {
                "conversation_id": s.conversation_id,
                "role": s.role,
                "step_count": s.step_count,
                "token_count": s.token_count,
                "health_zone": s.health_zone,
                "recommendation": s.recommendation,
                "latency_ms": s.latency_ms,
            }
            if matches:
                item["ladder_stage"] = stage
            data.append(item)
        print(json.dumps(data, indent=2))
        return 0

    if not statuses:
        if is_active:
            print(f"Active Ladder Stage: {stage.title()} [{heartbeat.get('status', '').upper()}] (Task: {heartbeat.get('task_id', 'N/A')})")
        print("No active subagents found in brain directory.")
        return 0

    if is_active:
        print(f"Active Ladder Stage: {stage.title()} [{heartbeat.get('status', '').upper()}] (Task: {heartbeat.get('task_id', 'N/A')})")
    print(f"Agyis Active Subagents ({len(statuses)} active):")
    print(format_subagents_table(statuses, heartbeat=heartbeat))
    print()
    return 0
