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
from pathlib import Path
from typing import Any, List, Optional

from harness.utils import theme
from harness.utils.context import get_active_conversation_id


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
    """Renders active subagents table and zero-token context health gauge."""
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
