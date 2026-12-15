# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Spawned Subagent Extraction & Active Status Helpers (ADR-035).

Leaf helper module extracted from `transcript_reader.py` to enforce AFF
complexity/line limits and prevent `send_message` replies from being
misattributed as subagent spawns (#173).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from harness.trajectory.health import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    SubagentContextStatus,
    classify_context_health,
    is_transcript_checkpoint_step,
)
from harness.trajectory.sqlite_reader import read_db_trajectory_state
from harness.utils.context import get_active_brain_dir, get_brain_dir_candidates
from harness.utils.tokens import estimate_tokens

_CID_PAIR_RE = re.compile(
    r'conversation_?[iI]d\\?["\']?\s*:\s*\\?["\']?([A-Za-z0-9][A-Za-z0-9\-_]{7,63})'
)
_MESSAGE_SENDER_RE = re.compile(r"\[Message\][^\n]*?\bsender=([A-Za-z0-9][A-Za-z0-9_\-]{3,63})")
_EXCLUDED_CIDS = frozenset({
    "Optional",
    "conversation_id",
    "conversationId",
    "target_conv_id",
    "parent_id",
    "active_id",
    "string",
    "object",
})
_SPAWN_TOOL_NAMES = frozenset({"invoke_subagent", "spawn_subagent"})


def valid_child_cid(raw_cid: Any, parent_cid: str) -> str:
    """Normalizes and validates a candidate spawned child conversation ID."""
    cid = str(raw_cid or "").strip()
    if not cid or cid == parent_cid or "\\" in cid or cid in _EXCLUDED_CIDS:
        return ""
    return cid


def _parse_json_dict(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except (json.JSONDecodeError, ValueError):
            return None
    return None


def _resolve_spawn_tool_role(t_name: str, t_args: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Returns (is_spawn_tool, role, direct_arg_cid) for an actual subagent spawn call."""
    if t_name in _SPAWN_TOOL_NAMES:
        role = str(t_args.get("TypeName") or t_args.get("Role") or "subagent").strip() or "subagent"
        arg_cid = str(t_args.get("conversationId") or t_args.get("conversation_id") or "").strip()
        return True, role, arg_cid
    if t_name == "swarm":
        raw_action = t_args.get("action")
        if isinstance(raw_action, str):
            raw_action = raw_action.strip().strip('"').strip("'")
        if raw_action == "add":
            raw_name = t_args.get("name") or "subagent"
            if isinstance(raw_name, str):
                raw_name = raw_name.strip().strip('"').strip("'")
            return True, str(raw_name or "subagent"), ""
    return False, "", ""


def _record_spawn_result(
    res: Any,
    parent_cid: str,
    role: str,
    children: Dict[str, str],
    inbound_senders: set[str],
) -> bool:
    """Extracts child conversation IDs from an actual spawn tool result."""
    if not res:
        return False
    matched = False
    res_obj = _parse_json_dict(res)
    if res_obj is not None:
        res_cid = valid_child_cid(res_obj.get("conversationId") or res_obj.get("conversation_id"), parent_cid)
        res_name = str(res_obj.get("name") or "").strip()
        if res_cid and res_cid not in inbound_senders:
            children[res_cid] = res_name or role or children.get(res_cid, "subagent")
            matched = True
    res_str = json.dumps(res_obj) if res_obj is not None else str(res)
    for raw_cid in _CID_PAIR_RE.findall(res_str):
        cid = valid_child_cid(raw_cid, parent_cid)
        if cid and cid not in inbound_senders:
            children.setdefault(cid, role or "subagent")
            matched = True
    return matched


def _process_step_tool_calls(
    raw_tcs: Any,
    parent_cid: str,
    children: Dict[str, str],
    inbound_senders: set[str],
) -> str:
    """Processes tool calls in a step; returns unresolved pending_role if a spawn awaits GENERIC output."""
    if not isinstance(raw_tcs, list):
        return ""
    pending_role = ""
    for tc in raw_tcs:
        if not isinstance(tc, dict):
            continue
        t_name = str(tc.get("name") or "")
        t_args = _parse_json_dict(tc.get("args") or tc.get("arguments")) or {}
        is_spawn, role, arg_cid = _resolve_spawn_tool_role(t_name, t_args)
        if not is_spawn:
            # Non-spawn tools (including send_message) never carry forward a prior spawn's role.
            pending_role = ""
            continue
        pending_role = role
        clean_arg = valid_child_cid(arg_cid, parent_cid)
        if clean_arg and clean_arg not in inbound_senders:
            children[clean_arg] = role or children.get(clean_arg, "subagent")
        if _record_spawn_result(tc.get("result") or tc.get("output"), parent_cid, role, children, inbound_senders):
            pending_role = ""
    return pending_role


def _extract_generic_spawn_step(
    step: Dict[str, Any],
    parent_cid: str,
    pending_role: str,
    children: Dict[str, str],
    inbound_senders: set[str],
) -> str:
    """Extracts spawned child IDs from a GENERIC spawn output step."""
    if step.get("type") != "GENERIC":
        return pending_role
    content_str = str(step.get("content") or "")
    if not content_str or "Command output:" in content_str or "[Message]" in content_str:
        return pending_role

    has_spawn_banner = "Created the following subagent" in content_str
    g_obj = _parse_json_dict(content_str.lstrip()) if content_str.lstrip().startswith("{") else None
    is_swarm_added = isinstance(g_obj, dict) and g_obj.get("status") == "added"
    if not (pending_role or has_spawn_banner or is_swarm_added):
        return pending_role

    if isinstance(g_obj, dict):
        g_cid = valid_child_cid(g_obj.get("conversation_id") or g_obj.get("conversationId"), parent_cid)
        if g_cid and g_cid not in inbound_senders:
            g_name = str(g_obj.get("name") or "").strip()
            children[g_cid] = g_name or pending_role or children.get(g_cid, "subagent")
            return ""

    if has_spawn_banner or (pending_role and ("conversationId" in content_str or "conversation_id" in content_str)):
        for raw_cid in _CID_PAIR_RE.findall(content_str):
            cid = valid_child_cid(raw_cid, parent_cid)
            if cid and cid not in inbound_senders:
                children[cid] = pending_role or children.get(cid, "subagent")
                pending_role = ""
    return pending_role


def extract_spawned_subagents_impl(steps: List[Dict[str, Any]], parent_cid: str = "") -> Dict[str, str]:
    """Extracts {child_conversation_id: role} strictly from actual spawn tools and chronological outputs."""
    children: Dict[str, str] = {}
    inbound_senders: set[str] = set()
    pending_role = ""

    for step in steps:
        if not isinstance(step, dict):
            continue
        stype = str(step.get("type") or "").upper()
        if stype in ("SYSTEM_MESSAGE", "USER_INPUT"):
            content_str = str(step.get("content") or "")
            for m_send in _MESSAGE_SENDER_RE.finditer(content_str):
                sender_cid = valid_child_cid(m_send.group(1), parent_cid)
                if sender_cid and sender_cid not in children:
                    inbound_senders.add(sender_cid)
            continue

        if stype == "PLANNER_RESPONSE":
            pending_role = ""

        raw_tcs = step.get("tool_calls") or step.get("toolCalls") or []
        if raw_tcs:
            pending_role = _process_step_tool_calls(raw_tcs, parent_cid, children, inbound_senders)

        pending_role = _extract_generic_spawn_step(step, parent_cid, pending_role, children, inbound_senders)

    return children


def resolve_brain_dir_for_parent(
    norm_parent: str,
    brain_dir: Optional[Union[str, Path]] = None,
) -> Optional[Path]:
    """Resolves the active brain directory containing or hosting norm_parent."""
    candidates = get_brain_dir_candidates(brain_dir)
    b_dir = get_active_brain_dir(brain_dir)
    if brain_dir is None:
        for cand_b in candidates:
            if (cand_b / norm_parent).is_dir():
                return cand_b
        for cand_b in candidates:
            if cand_b.is_dir():
                return cand_b
    return b_dir if b_dir.is_dir() else None


def collect_candidate_subagent_ids(
    b_dir: Path,
    norm_parent: str,
    spawned_map: Dict[str, str],
    summary_children: Dict[str, Dict[str, Any]],
    cutoff: float,
    include_completed: bool,
    load_meta_parent_fn: Callable[..., Tuple[Optional[str], Optional[str]]],
) -> set[str]:
    """Collects candidate child conversation IDs scoped strictly to norm_parent."""
    for sc_id, sc_info in summary_children.items():
        if not include_completed and sc_info.get("killed"):
            continue
        spawned_map.setdefault(sc_id, sc_info.get("agent_name") or "subagent")

    candidate_ids = set(spawned_map.keys())
    try:
        for entry in b_dir.iterdir():
            if not entry.is_dir() or entry.name == norm_parent or entry.name in candidate_ids:
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    continue
            except OSError:
                continue
            meta_pid, _ = load_meta_parent_fn(entry, cutoff=cutoff, check_summaries_db=False)
            if meta_pid == norm_parent:
                candidate_ids.add(entry.name)
    except OSError:
        pass
    return candidate_ids


def _resolve_subagent_role(
    resolved_cid: str,
    steps: List[Dict[str, Any]],
    spawned_map: Dict[str, str],
    sc_meta: Optional[Dict[str, Any]],
    meta_role: Optional[str],
    swarm_plan_tasks: Dict[str, str],
    extract_role_fn: Callable[[str], Optional[str]],
) -> str:
    role = spawned_map.get(resolved_cid) or meta_role or "subagent"
    if role == "subagent" and sc_meta and sc_meta.get("agent_name"):
        role = sc_meta["agent_name"]
    if role == "subagent" and steps:
        first_type = str(steps[0].get("type") or "").upper()
        if first_type in ("USER_INPUT", "SYSTEM_MESSAGE", "PLANNER_RESPONSE", ""):
            detected_role = extract_role_fn(str(steps[0].get("content") or ""))
            if detected_role:
                role = detected_role
    if role in swarm_plan_tasks and sc_meta and sc_meta.get("agent_name"):
        role = sc_meta["agent_name"]
    return role


def _compute_step_tokens(active_slice: List[Dict[str, Any]]) -> Tuple[int, bool]:
    token_count = sum(
        int(
            s.get("tokens")
            or s.get("token_count")
            or (int(s.get("input_tokens") or 0) + int(s.get("cache_read_tokens") or 0))
            or 0
        )
        or (estimate_tokens(str(s.get("content") or "")) + estimate_tokens(str(s.get("thinking") or "")))
        for s in active_slice
    )
    return token_count, token_count > 0


def build_subagent_status(
    cid: str,
    norm_parent: str,
    b_dir: Path,
    db_dir: Optional[Path],
    cutoff: float,
    include_completed: bool,
    spawned_map: Dict[str, str],
    summary_children: Dict[str, Dict[str, Any]],
    swarm_plan_tasks: Dict[str, str],
    *,
    find_transcript_fn: Callable[..., Tuple[Optional[Path], str]],
    is_completed_fn: Callable[[Path], bool],
    load_steps_fn: Callable[[Path], Tuple[List[Dict[str, Any]], List[int], Dict[int, float]]],
    load_meta_parent_fn: Callable[..., Tuple[Optional[str], Optional[str]]],
    extract_role_fn: Callable[[str], Optional[str]],
) -> Optional[SubagentContextStatus]:
    """Builds SubagentContextStatus for a candidate child if active and owned by norm_parent."""
    sc_meta = summary_children.get(cid)
    if not include_completed and sc_meta and sc_meta.get("killed"):
        return None
    t0 = time.perf_counter()
    t_path, resolved_cid = find_transcript_fn(cid, brain_dir=b_dir)
    if t_path is None:
        return None
    try:
        mtime = t_path.stat().st_mtime
        if mtime < cutoff:
            return None
    except OSError:
        return None
    if not include_completed and is_completed_fn(t_path):
        return None

    steps, _, ts_map = load_steps_fn(t_path)
    db_metrics = read_db_trajectory_state(resolved_cid, db_dir=db_dir, transcript_timestamps=ts_map)
    meta_pid, meta_role = load_meta_parent_fn(b_dir / resolved_cid)
    if meta_pid and meta_pid != norm_parent:
        return None

    role = _resolve_subagent_role(resolved_cid, steps, spawned_map, sc_meta, meta_role, swarm_plan_tasks, extract_role_fn)
    cp_indices = [i for i, s in enumerate(steps) if is_transcript_checkpoint_step(s)]
    active_slice = steps[cp_indices[-1] :] if cp_indices else steps
    checkpoint_steps = db_metrics.checkpoint_steps if db_metrics.total_steps > 0 else len(active_slice)
    max_ctx = db_metrics.max_context_tokens or DEFAULT_CONTEXT_WINDOW_TOKENS

    if db_metrics.tokens > 0:
        token_count, is_prov = db_metrics.tokens, db_metrics.is_provisional
    else:
        token_count, is_prov = _compute_step_tokens(active_slice)

    health_zone, recommendation = classify_context_health(token_count, checkpoint_steps, max_context_tokens=max_ctx)
    last_iso = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return SubagentContextStatus(
        conversation_id=resolved_cid,
        role=role,
        step_count=len(steps) or db_metrics.total_steps,
        token_count=token_count,
        health_zone=health_zone,
        recommendation=recommendation,
        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        parent_conversation_id=meta_pid or norm_parent,
        max_context_tokens=max_ctx,
        checkpoint_step_count=checkpoint_steps,
        is_provisional=is_prov,
        transcript_path=str(t_path),
        last_updated=last_iso,
    )
