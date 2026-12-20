# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: Sticky Role Classification, State Isolation & Prompt Builders (#110, #111).

Consumes `harness.trajectory` SSOT metrics and transcripts rather than re-parsing SQLite
or protobufs, pins roles per `(conversation_id, checkpoint_index)` at Turn 0 / compaction,
eliminates mid-flight Pillar 2 auto-flipping, and isolates per-CID state files.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.hooks.role_prompts import (
    ROLE_PERSONA_PROMPTS,
    build_compaction_advisory,
    build_post_compaction_persona_prompt,
    build_role_persona_prompt,
    build_role_reanchor_advisory,
)
from harness.hooks.role_state_store import (
    CODING_KEYWORDS,
    DEFAULT_ROLE_PINNING_CADENCE,
    NATIVE_SYSTEM_SLASH_COMMANDS,
    ORCHESTRATOR_KEYWORDS,
    REVIEWER_AUDITOR_KEYWORDS,
    TEST_RUNNER_KEYWORDS,
    _CANONICAL_ROLE_BUCKETS,
    _CHILD_INDICATOR_KEYS,
    _EPHEMERAL_CIDS,
    _WRAPPER_AGENT_NAMES,
    _build_fallback_checkpoint_dirs,
    _build_role_meta,
    _collect_search_paths,
    _collect_tool_pairs,
    _extract_plan_role_from_file,
    _find_transcript_crosstalk_role,
    _has_child_indicator_in_payload,
    _iter_payload_prompt_snippets,
    _read_role_json_file,
    _score_pillar_1_combined,
    extract_crosstalk_role_hint,
    get_role_pinning_cadence,
    has_delegation_tool_calls,
    is_native_slash_command,
    load_sticky_role_state,
    migrate_sticky_role_state,
    normalize_sticky_role_state,
    resolve_conv_and_brain,
    save_sticky_role_state,
    score_pillar_2_tools,
    update_sticky_role_state,
)
from harness.trajectory import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    TrajectoryMetrics,
    extract_role_from_text,
    find_transcript_path,
    load_transcript_steps,
    normalize_cid,
    normalize_role_str,
    read_conversation_lineage,
    read_db_trajectory_state,
)
from harness.trajectory.sqlite_step_parser import (
    _is_sdk_injection_text,
    has_native_compaction_summary,
    strip_compaction_summary_text,
)
from harness.utils.context import (
    get_active_brain_dir,
    get_active_conversation_id,
    is_child_from_root_conversation_id,
    is_in_live_home_gemini,
    is_in_temp_dir,
)
from harness.utils.state import sanitize_conv_id

_ORIG_GET_ACTIVE_BRAIN_DIR = get_active_brain_dir


def _resolve_isolated_brain_root(
    workspace_dir: Optional[Path] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Path], str]:
    """Resolves brain root while ignoring host ~/.gemini ambient env under temp isolation."""
    state_root = (os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip()
    state_is_temp = is_in_temp_dir(Path(os.path.expanduser(state_root))) if state_root else False
    cwd_is_temp = is_in_temp_dir(Path.cwd())
    ws_is_temp = is_in_temp_dir(workspace_dir) if workspace_dir is not None else False
    payload_paths = _collect_search_paths(payload, None, include_cwd=False) if payload else []
    payload_is_temp = any(is_in_temp_dir(p) for p in payload_paths)
    isolated = state_is_temp or cwd_is_temp or ws_is_temp or payload_is_temp

    agyis_brain = (os.environ.get("AGYIS_BRAIN_DIR") or "").strip()
    if agyis_brain:
        return Path(os.path.expanduser(agyis_brain)), state_root
    agyis_app = (os.environ.get("AGYIS_APP_DATA_DIR") or "").strip()
    if agyis_app:
        return Path(os.path.expanduser(agyis_app)) / "brain", state_root

    if get_active_brain_dir is not _ORIG_GET_ACTIVE_BRAIN_DIR:
        return get_active_brain_dir(), state_root

    ag_brain = (os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    if ag_brain:
        p = Path(os.path.expanduser(ag_brain))
        if not (isolated and is_in_live_home_gemini(p)):
            return p, state_root

    ag_app = (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
    if ag_app:
        p = Path(os.path.expanduser(ag_app))
        if not (isolated and is_in_live_home_gemini(p)):
            return p / "brain", state_root

    if (os.environ.get("GEMINI_BRAIN_DIR") or "").strip() or not isolated:
        return get_active_brain_dir(), state_root
    return None, state_root


def resolve_cid_state_dir(
    conv_id: str,
    workspace_dir: Optional[Path] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """Resolves isolated per-conversation state directory, migrating early SessionStart state if needed."""
    norm_cid = normalize_cid(conv_id)
    if norm_cid in _EPHEMERAL_CIDS:
        return None
    canonical_dir: Optional[Path] = None
    if payload:
        _, art_dir = resolve_conv_and_brain(payload, norm_cid)
        if art_dir is not None and art_dir.name == norm_cid:
            canonical_dir = art_dir / ".agyis"
    brain_root, state_root = _resolve_isolated_brain_root(workspace_dir=workspace_dir, payload=payload)
    if canonical_dir is None and brain_root is not None and (session_brain := brain_root / norm_cid).is_dir():
        canonical_dir = session_brain / ".agyis"
    if canonical_dir is not None:
        safe_cid = sanitize_conv_id(norm_cid)
        missing_state = any(
            not (canonical_dir / fname).is_file()
            for fname in (
                f"role_state_{norm_cid}.json",
                f".role_prompt_{safe_cid}.json",
                f".compaction_alert_{safe_cid}.json",
                f".horizon_alert_{safe_cid}.json",
            )
        )
        if missing_state:
            fb_dirs = _build_fallback_checkpoint_dirs(norm_cid, workspace_dir, payload, state_root)
            migrate_sticky_role_state(canonical_dir, fb_dirs, norm_cid)
        return canonical_dir
    if workspace_dir is not None:
        return workspace_dir / ".agents" / "artifacts" / "checkpoints" / norm_cid
    safe_cid = sanitize_conv_id(norm_cid)
    for root in _collect_search_paths(payload or {}, None, include_cwd=False):
        cand = root / ".agents" / "artifacts" / "checkpoints" / norm_cid
        if (cand / f"role_state_{norm_cid}.json").is_file() or (cand / f".role_prompt_{safe_cid}.json").is_file():
            return cand
    return (Path(os.path.expanduser(state_root)) / "checkpoints" / norm_cid) if state_root else None


def has_parent_conversation(
    payload: Union[Dict[str, Any], str],
    conv_id: Union[str, Dict[str, Any]] = "",
    *,
    brain_dir: Optional[Path] = None,
    db_dir: Optional[Path] = None,
) -> bool:
    """Returns True when the active conversation is a spawned child subagent."""
    if isinstance(payload, str):
        eff_conv_id = payload
        eff_payload: Dict[str, Any] = conv_id if isinstance(conv_id, dict) else {}
    else:
        eff_payload = payload if isinstance(payload, dict) else {}
        eff_conv_id = conv_id if isinstance(conv_id, str) else ""

    if _has_child_indicator_in_payload(eff_payload):
        return True
    norm_cid = normalize_cid(eff_conv_id)
    has_payload_root = any(
        k in eff_payload
        for k in ("rootConversationId", "root_conversation_id", "antigravity.google/root_conversation_id")
    )
    root_child = is_child_from_root_conversation_id(
        eff_payload,
        norm_cid if norm_cid not in _EPHEMERAL_CIDS else "",
        env={} if norm_cid in _EPHEMERAL_CIDS else None,
    )
    if root_child is True:
        return True
    if root_child is False and has_payload_root:
        return False
    if norm_cid in _EPHEMERAL_CIDS:
        return False

    eff_brain_dir = brain_dir
    if eff_brain_dir is None:
        _, art_brain = resolve_conv_and_brain(eff_payload, norm_cid)
        if art_brain is not None and art_brain.name == norm_cid:
            eff_brain_dir = art_brain.parent
        elif get_active_brain_dir is not _ORIG_GET_ACTIVE_BRAIN_DIR:
            eff_brain_dir = get_active_brain_dir()

    parent_cid, _, depth = read_conversation_lineage(norm_cid, brain_dir=eff_brain_dir, db_dir=db_dir)
    return bool(parent_cid or depth > 0)


def check_pillar_3_explicit_role(
    payload: Dict[str, Any],
    workspace_dir: Optional[Path] = None,
    conversation_id: str = "",
    *,
    is_child: Optional[bool] = None,
) -> Optional[str]:
    """Pillar 3: Checks CID-scoped/workspace session_role.json, active plan, and role env vars."""
    search_dirs = _collect_search_paths(payload, workspace_dir)
    eff_cid, art_brain_dir = resolve_conv_and_brain(payload, conversation_id)
    if is_child is None:
        is_child = has_parent_conversation(payload, eff_cid)

    folders: List[str] = [eff_cid] if (eff_cid and eff_cid != "default") else (
        [] if is_child else ([env_cid] if (env_cid := get_active_conversation_id()) else []) + ["session"]
    )
    expected_role_cid = eff_cid if (eff_cid and eff_cid != "default") else (folders[0] if folders else "")
    for root in search_dirs:
        cands: List[Path] = [root / ".agents" / "artifacts" / "checkpoints" / f / "session_role.json" for f in folders]
        if not is_child:
            cands.extend([
                root / ".agents" / "session_role.json", root / ".agents" / "artifacts" / "session_role.json",
                root / "session_role.json", root / ".agents" / "artifacts" / "plan.json",
                root / ".agents" / "plan.json", root / "plan.json",
            ])
        for cand in cands:
            if matched := _read_role_json_file(cand, expected_cid=expected_role_cid):
                return matched

    if eff_cid and eff_cid != "default":
        brain_base, _ = _resolve_isolated_brain_root(workspace_dir=workspace_dir, payload=payload)
        if brain_base is not None:
            for b_cand in (brain_base / eff_cid / ".agyis" / "session_role.json", brain_base / eff_cid / "session_role.json"):
                if matched := _read_role_json_file(b_cand):
                    return matched

    try:
        from harness.utils.plan_parser import find_active_plan
        plan_ws = None if is_child else (workspace_dir or (search_dirs[0] if search_dirs else None))
        if not is_child or eff_cid != "default" or art_brain_dir is not None:
            plan_path = find_active_plan(conv_id=eff_cid if eff_cid != "default" else None, workspace_root=plan_ws, brain_dir=art_brain_dir)
            if is_child and plan_path is not None and not (eff_cid != "default" and eff_cid in str(plan_path)) and not (art_brain_dir is not None and art_brain_dir in plan_path.parents):
                plan_path = None
            if matched := _extract_plan_role_from_file(plan_path):
                return matched
    except Exception as exc:
        sys.stderr.write(f"[AGYIS ROLE PINNING] Failed inspecting active plan role: {exc}\n")

    env_role = os.environ.get("AGYIS_ROLE") or os.environ.get("ANTIGRAVITY_AGENT_ROLE")
    return normalize_role_str(env_role) if env_role else None


def _load_crosstalk_sticky_fallback(
    eff_cid: str,
    payload: Dict[str, Any],
    workspace_dir: Optional[Path],
    brain_dir: Optional[Path],
) -> Tuple[Optional[str], Optional[str]]:
    """Honors persisted `crosstalk_role`/`crosstalk_baton` sticky state so steers don't revert to Turn 0."""
    cand_dirs: List[Optional[Path]] = [resolve_cid_state_dir(eff_cid, workspace_dir, payload)]
    if brain_dir is not None:
        cand_dirs.append(brain_dir / eff_cid / ".agyis")
    for sdir in cand_dirs:
        sticky = load_sticky_role_state(sdir, eff_cid)
        if not sticky or sticky.get("is_fallback"):
            continue
        origin = str(sticky.get("sticky_origin") or sticky.get("source") or "").strip().lower()
        if origin not in ("crosstalk_role", "crosstalk_baton"):
            continue
        pinned = normalize_role_str(sticky.get("pinned_role") or sticky.get("role"))
        ag = sticky.get("agent_name") if isinstance(sticky.get("agent_name"), str) else None
        ag_role = normalize_role_str(ag) if ag else None
        if pinned and (ag_role is None or ag_role == pinned):
            raw_tok = sticky.get("crosstalk_role") or ag or pinned
            return pinned, str(raw_tok).strip() if raw_tok else pinned
    return None, None


def extract_crosstalk_role_from_payload(
    payload: Dict[str, Any],
    conversation_id: str = "",
    db_dir: Optional[Path] = None,
    timeout: Optional[float] = None,
    db_metrics: Optional[TrajectoryMetrics] = None,
    brain_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolves (canonical_role, raw_role_token) from [AGYIS-ROLE: ...] / [CROSSTALK-ROLE: ...] markers or metadata."""
    for holder in (
        payload,
        *(pd for pk in ("metadata", "crosstalk", "context") if isinstance((pd := payload.get(pk)), dict)),
    ):
        for hk in ("role_hint", "roleHint", "crosstalkRole", "crosstalk_role", "agyis_role", "agyisRole", "ag_role"):
            hv = holder.get(hk)
            if isinstance(hv, str) and hv.strip():
                raw_h = hv.strip()
                if matched_h := normalize_role_str(raw_h):
                    return matched_h, raw_h

    for snip in _iter_payload_prompt_snippets(payload):
        if raw_tag := extract_crosstalk_role_hint(snip):
            if matched := normalize_role_str(raw_tag):
                return matched, raw_tag

    eff_cid, art_brain = resolve_conv_and_brain(payload, conversation_id)
    if not eff_cid or eff_cid in _EPHEMERAL_CIDS:
        return None, None

    metrics = db_metrics
    if metrics is None:
        metrics = read_db_trajectory_state(eff_cid, db_dir=db_dir, timeout=timeout)
    if metrics is not None and metrics.latest_user_prompt:
        if raw_tag := extract_crosstalk_role_hint(metrics.latest_user_prompt):
            if matched := normalize_role_str(raw_tag):
                return matched, raw_tag

    b_dir = brain_dir or (
        art_brain.parent if (art_brain is not None and art_brain.name == eff_cid)
        else (get_active_brain_dir() if get_active_brain_dir is not _ORIG_GET_ACTIVE_BRAIN_DIR else None)
    )
    sticky_role, sticky_raw = _load_crosstalk_sticky_fallback(eff_cid, payload, workspace_dir, b_dir)
    if sticky_role:
        return sticky_role, sticky_raw

    if metrics is not None and metrics.turn0_prompt:
        if raw_tag := extract_crosstalk_role_hint(metrics.turn0_prompt):
            if matched := normalize_role_str(raw_tag):
                return matched, raw_tag

    t_path, _ = find_transcript_path(eff_cid, brain_dir=b_dir)
    return _find_transcript_crosstalk_role(t_path)


def _has_child_message_marker(snippets: List[str]) -> bool:
    """Returns True when prompt snippets carry parent-to-child delegation message markers."""
    for s in snippets:
        if "Message from Parent Agent:" in s or ("[Message]" in s and "sender=" in s):
            return True
    return False


def check_pillar_1_intent(
    payload: Dict[str, Any],
    conversation_id: str = "",
    db_dir: Optional[Path] = None,
    timeout: Optional[float] = None,
    db_metrics: Optional[TrajectoryMetrics] = None,
    *,
    is_child: Optional[bool] = None,
) -> Optional[str]:
    """Pillar 1: Early-turn intent classification using prompt + SSOT Turn-0 SQLite/transcript."""
    snippets = _iter_payload_prompt_snippets(payload)

    eff_cid, art_brain = resolve_conv_and_brain(payload, conversation_id)
    eff_brain_dir = (
        art_brain.parent if (art_brain is not None and art_brain.name == eff_cid)
        else (get_active_brain_dir() if get_active_brain_dir is not _ORIG_GET_ACTIVE_BRAIN_DIR else None)
    )
    metrics = db_metrics
    if metrics is None and eff_cid and eff_cid != "default":
        metrics = read_db_trajectory_state(eff_cid, db_dir=db_dir, timeout=timeout)
    if metrics is not None:
        if metrics.turn0_prompt and not _is_sdk_injection_text(metrics.turn0_prompt):
            cleaned_t0 = strip_compaction_summary_text(metrics.turn0_prompt).strip()
            if cleaned_t0:
                snippets.append(cleaned_t0)
        if metrics.latest_user_prompt and not snippets and not _is_sdk_injection_text(metrics.latest_user_prompt):
            cleaned_lu = strip_compaction_summary_text(metrics.latest_user_prompt).strip()
            if cleaned_lu:
                snippets.append(cleaned_lu)

    for snip in snippets:
        if raw_tag := extract_crosstalk_role_hint(snip):
            if matched := normalize_role_str(raw_tag):
                return matched

    if not snippets and eff_cid and eff_cid != "default":
        t_path, _ = find_transcript_path(eff_cid, brain_dir=eff_brain_dir)
        if t_path is not None:
            t_steps, _, _ = load_transcript_steps(t_path)
            for ts in t_steps[:5]:
                if not isinstance(ts, dict) or str(ts.get("source") or "").strip().upper() == "SYSTEM_SDK":
                    continue
                content = ts.get("content") or ts.get("userInput") or ""
                if isinstance(content, str) and content.strip():
                    if _is_sdk_injection_text(content):
                        continue
                    cleaned = strip_compaction_summary_text(content).strip()
                    if not cleaned:
                        continue
                    snippets.append(cleaned)
                    if raw_xt := extract_crosstalk_role_hint(cleaned):
                        if matched_xt := normalize_role_str(raw_xt):
                            return matched_xt
                    role_hint = extract_role_from_text(cleaned)
                    if role_hint:
                        matched = normalize_role_str(role_hint)
                        if matched:
                            return matched

    scored = _score_pillar_1_combined(snippets)
    if scored == ROLE_FORENSIC_AUDITOR:
        eff_child = (
            is_child
            if is_child is not None
            else (
                has_parent_conversation(payload, eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir)
                or _has_child_message_marker(snippets)
            )
        )
        if not eff_child:
            combined = " ".join(snippets).lower()
            return ROLE_DEEP_EXECUTION if any(kw in combined for kw in CODING_KEYWORDS) else None
    return scored


def check_pillar_2_behavior(
    payload: Dict[str, Any],
    conversation_id: str = "",
    tokens: int = 0,
    db_dir: Optional[Path] = None,
    timeout: Optional[float] = None,
    db_metrics: Optional[TrajectoryMetrics] = None,
    is_post_compaction: bool = False,
) -> Optional[str]:
    """
    Behavioral diagnostic (stateless fallback & drift check only; never overrides pinned Turn-0 role,
    and never promotes child subagents or `send_message` calls into root orchestrators).
    """
    try:
        payload_tok = next(
            (int(v) for k in ("tokens", "token_count", "tokenCount", "num_tokens", "numTokens")
             if isinstance((v := payload.get(k)), (int, float)) and not isinstance(v, bool) and int(v) > 0),
            0,
        )
        eff_cid, art_brain = resolve_conv_and_brain(payload, conversation_id)
        m = db_metrics or (read_db_trajectory_state(eff_cid, db_dir=db_dir, timeout=timeout) if eff_cid and eff_cid != "default" else None)
        eff_brain_dir = art_brain.parent if (art_brain is not None and art_brain.name == eff_cid) else None
        is_child = has_parent_conversation(payload, eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir)
        sticky = load_sticky_role_state(resolve_cid_state_dir(eff_cid, None, payload), eff_cid) if eff_cid not in _EPHEMERAL_CIDS else None
        sticky_delegated = bool(sticky and sticky.get("has_delegated"))
        has_delegated = (not is_child) and (bool(payload.get("has_delegated")) or sticky_delegated)

        pairs = _collect_tool_pairs(payload, eff_cid, db_dir, timeout, m)
        spawned_in_pairs, is_swarm_pairs = has_delegation_tool_calls(pairs) if not is_child else (False, False)
        if has_delegated:
            sticky_role = normalize_role_str((sticky or {}).get("pinned_role") or (sticky or {}).get("role"))
            return ROLE_SWARM_ORCHESTRATOR if (is_swarm_pairs or sticky_role == ROLE_SWARM_ORCHESTRATOR) else ROLE_FLIGHT_DIRECTOR

        cur_tokens = max(tokens, payload_tok, m.tokens if m else 0)
        step_val = payload.get("step_count") or payload.get("stepCount") or payload.get("initialNumSteps") or 0
        total_steps = max(
            int(step_val) if isinstance(step_val, (int, float)) and not isinstance(step_val, bool) else 0,
            m.total_steps if m else 0,
        )
        raw_win = payload.get("maxContextTokens") or payload.get("max_context_tokens")
        eff_win = int(raw_win) if isinstance(raw_win, (int, float)) and not isinstance(raw_win, bool) and int(raw_win) > 0 else (
            m.max_context_tokens if m and m.max_context_tokens > 0 else DEFAULT_CONTEXT_WINDOW_TOKENS
        )
        if cur_tokens < int(round(eff_win * 200_000 / DEFAULT_CONTEXT_WINDOW_TOKENS)) and total_steps < 100 and not payload.get("force_pillar_2"):
            return None
        if not pairs:
            return None
        if spawned_in_pairs:
            return ROLE_SWARM_ORCHESTRATOR if is_swarm_pairs else ROLE_FLIGHT_DIRECTOR
        return score_pillar_2_tools(pairs, is_post_compaction=is_post_compaction, is_child=is_child)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS ROLE PINNING] Pillar 2 behavior check error: {exc}\n")
    return None


def _resolve_sticky_pin_match(
    sticky: Dict[str, Any],
    *,
    is_child: bool,
    has_delegated: bool,
    is_post_compaction: bool,
    db_metrics: Optional[TrajectoryMetrics],
) -> Optional[Tuple[str, Optional[str], Optional[str], str]]:
    """Returns (pinned_role, agent_name, crosstalk_role, origin) if sticky pin is valid, else None."""
    cp_idx = db_metrics.checkpoint_index if db_metrics is not None else 0
    raw_cp = sticky.get("checkpoint")
    if raw_cp is None:
        raw_cp = sticky.get("epoch")
    if isinstance(raw_cp, bool) or raw_cp is None:
        sticky_cp = 0
    else:
        try:
            sticky_cp = int(raw_cp)
        except (TypeError, ValueError):
            sticky_cp = 0
    pinned = normalize_role_str(sticky.get("pinned_role") or sticky.get("role"))
    sticky_agent = sticky.get("agent_name")
    sticky_agent_role = normalize_role_str(sticky_agent) if isinstance(sticky_agent, str) else None
    sticky_origin = str(sticky.get("sticky_origin") or sticky.get("source") or "").strip().lower()
    coordinator_carry = bool(
        not is_child
        and pinned in (ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR)
        and (is_post_compaction or has_delegated)
    )
    stale_root_auditor = bool(
        not is_child
        and pinned == ROLE_FORENSIC_AUDITOR
        and (is_post_compaction or has_delegated or sticky_origin not in ("crosstalk_role", "crosstalk_baton"))
    )
    invalidated = bool(
        stale_root_auditor
        or (is_child and pinned == ROLE_FLIGHT_DIRECTOR and sticky_agent_role != ROLE_FLIGHT_DIRECTOR)
        or (sticky_agent_role is not None and pinned != sticky_agent_role)
        or (sticky.get("is_fallback") and not coordinator_carry)
    )
    same_cp = (not is_post_compaction) and (sticky_cp == cp_idx)
    carry_across_compaction = (
        not invalidated
        and (
            (not is_child and pinned in (ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR))
            or sticky_origin in ("explicit", "crosstalk_role", "crosstalk_baton", "pillar_3", "lineage")
        )
    )
    if pinned and not invalidated and (same_cp or carry_across_compaction):
        xt_saved = sticky.get("crosstalk_role") or (
            sticky_agent if sticky_origin in ("crosstalk_role", "crosstalk_baton") else None
        )
        return pinned, (sticky_agent if isinstance(sticky_agent, str) else None), xt_saved, (sticky_origin or "sticky")
    return None


_EXPLICIT_ROLE_KEYS = (
    "agentName", "agent_name", "subagentType", "subagent_role", "subagentRole",
    "typeName", "agentType", "agent_type", "archetype", "role",
)


def _match_explicit_role_in_payload(
    payload: Dict[str, Any],
    eff_cid: str,
    eff_brain_dir: Optional[Path],
    db_dir: Optional[Path],
    has_delegated: bool,
    sticky: Optional[Dict[str, Any]],
) -> Tuple[Optional[Tuple[str, Dict[str, Any]]], Optional[Tuple[str, Dict[str, Any]]]]:
    """Scans payload and nested holder dicts for explicit role markers."""
    holders = [payload, *(pd for pk in ("agent", "subagent", "metadata", "context") if isinstance((pd := payload.get(pk)), dict))]
    wrapper_explicit: Optional[Tuple[str, Dict[str, Any]]] = None
    for holder in holders:
        for key in _EXPLICIT_ROLE_KEYS:
            raw_v = holder.get(key)
            if isinstance(raw_v, str) and (matched := normalize_role_str(raw_v)):
                ag = raw_v.strip() if raw_v.strip().lower() not in _CANONICAL_ROLE_BUCKETS else None
                pid = holder.get("parentConversationId") or holder.get("parent_conversation_id")
                exp_child = bool(pid) or has_parent_conversation(payload, eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir)
                entry = (matched, _build_role_meta(
                    matched, agent_name=ag, parent_cid=pid, source="explicit",
                    is_fallback=False, is_child=exp_child,
                    has_delegated=(has_delegated and not exp_child), sticky=sticky,
                ))
                if raw_v.strip().lower() in _WRAPPER_AGENT_NAMES:
                    if wrapper_explicit is None:
                        wrapper_explicit = entry
                else:
                    return entry, wrapper_explicit
    return None, wrapper_explicit


def _resolve_delegation_flag(
    payload: Dict[str, Any],
    eff_cid: str,
    db_dir: Optional[Path],
    timeout: Optional[float],
    db_metrics: Optional[TrajectoryMetrics],
    is_child: bool,
    has_delegated: bool,
) -> bool:
    """Computes whether the root conversation has delegated work to subagents."""
    if is_child:
        return False
    if has_delegated:
        return True
    if db_metrics and db_metrics.recent_tools and has_delegation_tool_calls(db_metrics.recent_tools)[0]:
        return True
    if payload.get("tool_calls") or payload.get("tools"):
        return has_delegation_tool_calls(_collect_tool_pairs(payload, eff_cid, db_dir, timeout, db_metrics))[0]
    return False


def _classify_by_fallback_tiers(
    payload: Dict[str, Any],
    eff_cid: str,
    eff_brain_dir: Optional[Path],
    db_dir: Optional[Path],
    workspace_dir: Optional[Path],
    tokens: int,
    timeout: Optional[float],
    db_metrics: Optional[TrajectoryMetrics],
    is_post_compaction: bool,
    parent_cid: Optional[str],
    native_agent_name: Optional[str],
    is_child: bool,
    has_delegated: bool,
    sticky: Optional[Dict[str, Any]],
    wrapper_explicit: Optional[Tuple[str, Dict[str, Any]]],
) -> Tuple[str, Dict[str, Any]]:
    """Evaluates crosstalk, wrapper, pillar, lineage, sticky, workspace, and fallback tiers."""
    def _mk(role: str, source: str, *, agent: Any = native_agent_name, pid: Any = parent_cid,
            fb: bool = False, child: bool = is_child, delegated: bool = has_delegated,
            xt: Optional[str] = None, origin: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
        return role, _build_role_meta(
            role, agent_name=agent, parent_cid=pid, source=source, is_fallback=fb,
            is_child=child, has_delegated=delegated, sticky=sticky, crosstalk_role=xt, sticky_origin=origin,
        )

    xt_role, xt_raw = extract_crosstalk_role_from_payload(
        payload, conversation_id=eff_cid, db_dir=db_dir, timeout=timeout,
        db_metrics=db_metrics, brain_dir=eff_brain_dir, workspace_dir=workspace_dir,
    )
    if xt_role:
        ag = (
            xt_raw if (xt_raw and xt_raw.lower() not in _CANONICAL_ROLE_BUCKETS)
            else (None if (native_agent_name or "").strip().lower() in _WRAPPER_AGENT_NAMES else native_agent_name)
        )
        return _mk(xt_role, "crosstalk_role", agent=ag, xt=xt_raw or xt_role)

    if wrapper_explicit is not None:
        return wrapper_explicit

    if p3 := check_pillar_3_explicit_role(payload, workspace_dir=workspace_dir, conversation_id=eff_cid, is_child=is_child):
        return _mk(p3, "pillar_3")

    if native_agent_name and (native_role := normalize_role_str(native_agent_name)):
        return _mk(native_role, "lineage")

    if eff_cid not in _EPHEMERAL_CIDS and sticky:
        if sticky_match := _resolve_sticky_pin_match(
            sticky, is_child=is_child, has_delegated=has_delegated,
            is_post_compaction=is_post_compaction, db_metrics=db_metrics,
        ):
            pinned, st_agent, xt_saved, st_origin = sticky_match
            return _mk(
                pinned, "sticky", agent=(st_agent or native_agent_name),
                pid=(parent_cid or sticky.get("parent_conversation_id")), xt=xt_saved, origin=st_origin,
            )

    if p1 := check_pillar_1_intent(
        payload, conversation_id=eff_cid, db_dir=db_dir, timeout=timeout, db_metrics=db_metrics, is_child=is_child,
    ):
        return _mk(p1, "pillar_1")

    if p2 := check_pillar_2_behavior(
        payload, conversation_id=eff_cid, tokens=tokens, db_dir=db_dir,
        timeout=timeout, db_metrics=db_metrics, is_post_compaction=is_post_compaction,
    ):
        return _mk(p2, "pillar_2")

    for root in _collect_search_paths(payload, workspace_dir, include_cwd=False):
        if (matched := normalize_role_str(str(root))) and not (is_child and matched == ROLE_FLIGHT_DIRECTOR):
            return _mk(matched, "workspace")

    if is_child:
        return _mk(ROLE_DEEP_EXECUTION, "child_fallback", fb=True, child=True, delegated=False)
    return _mk(ROLE_FLIGHT_DIRECTOR, "root_fallback", fb=True)


def classify_agent_role_details(
    payload: Dict[str, Any],
    conversation_id: str = "",
    db_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    tokens: int = 0,
    timeout: Optional[float] = None,
    db_metrics: Optional[TrajectoryMetrics] = None,
    is_post_compaction: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Classifies role and returns (canonical_role, lineage_metadata) across priority tiers."""
    parent_cid: Optional[str] = None
    native_agent_name: Optional[str] = None
    is_child = False
    sticky: Optional[Dict[str, Any]] = None
    has_delegated = bool(payload.get("has_delegated"))

    try:
        eff_cid, art_brain_dir = resolve_conv_and_brain(payload, conversation_id)
        eff_brain_dir = (
            art_brain_dir.parent if (art_brain_dir is not None and art_brain_dir.name == eff_cid)
            else (get_active_brain_dir() if get_active_brain_dir is not _ORIG_GET_ACTIVE_BRAIN_DIR else None)
        )
        if eff_cid not in _EPHEMERAL_CIDS:
            sticky = load_sticky_role_state(resolve_cid_state_dir(eff_cid, workspace_dir, payload), eff_cid)
            if sticky and sticky.get("has_delegated"):
                has_delegated = True

        direct_entry, wrapper_explicit = _match_explicit_role_in_payload(
            payload, eff_cid, eff_brain_dir, db_dir, has_delegated, sticky,
        )
        if direct_entry is not None:
            return direct_entry

        root_keys = ("rootConversationId", "root_conversation_id", "antigravity.google/root_conversation_id")
        root_child = is_child_from_root_conversation_id(
            payload,
            eff_cid if eff_cid not in _EPHEMERAL_CIDS else "",
            env={} if eff_cid in _EPHEMERAL_CIDS else None,
        )
        if root_child is True:
            is_child = True
            parent_cid = next(
                (normalize_cid(payload[k]) for k in root_keys if isinstance(payload.get(k), str) and payload[k].strip()),
                None,
            )
            if not parent_cid:
                parent_cid, native_agent_name, _ = read_conversation_lineage(
                    eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir, timeout=timeout or 0.5,
                )
        elif root_child is False and any(k in payload for k in root_keys):
            is_child = _has_child_indicator_in_payload(payload)
        else:
            parent_cid, native_agent_name, depth = read_conversation_lineage(
                eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir, timeout=timeout or 0.5,
            )
            is_child = bool(parent_cid or depth > 0 or has_parent_conversation(payload, eff_cid, brain_dir=eff_brain_dir, db_dir=db_dir))
        has_delegated = _resolve_delegation_flag(
            payload, eff_cid, db_dir, timeout, db_metrics, is_child, has_delegated,
        )

        return _classify_by_fallback_tiers(
            payload, eff_cid, eff_brain_dir, db_dir, workspace_dir,
            tokens, timeout, db_metrics, is_post_compaction,
            parent_cid, native_agent_name, is_child, has_delegated, sticky, wrapper_explicit,
        )
    except Exception as exc:
        sys.stderr.write(f"[AGYIS ROLE PINNING] Role classification fallback error: {exc}\n")
    fallback_role = ROLE_DEEP_EXECUTION if is_child else ROLE_FLIGHT_DIRECTOR
    fallback_source = "child_fallback" if is_child else "root_fallback"
    return fallback_role, _build_role_meta(
        fallback_role, agent_name=native_agent_name, parent_cid=parent_cid,
        source=fallback_source, is_fallback=True, is_child=is_child,
        has_delegated=False if is_child else has_delegated, sticky=sticky,
    )


def classify_agent_role(
    payload: Dict[str, Any],
    conversation_id: str = "",
    db_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    tokens: int = 0,
    timeout: Optional[float] = None,
    db_metrics: Optional[TrajectoryMetrics] = None,
    is_post_compaction: bool = False,
) -> str:
    """Sticky role classification across explicit metadata, Pillar 3, native lineage, sticky pin, and behavior."""
    role, _ = classify_agent_role_details(
        payload, conversation_id=conversation_id, db_dir=db_dir, workspace_dir=workspace_dir,
        tokens=tokens, timeout=timeout, db_metrics=db_metrics, is_post_compaction=is_post_compaction,
    )
    return role


__all__ = [
    "CODING_KEYWORDS", "DEFAULT_ROLE_PINNING_CADENCE", "NATIVE_SYSTEM_SLASH_COMMANDS",
    "ORCHESTRATOR_KEYWORDS", "REVIEWER_AUDITOR_KEYWORDS", "ROLE_PERSONA_PROMPTS",
    "TEST_RUNNER_KEYWORDS", "build_compaction_advisory", "build_post_compaction_persona_prompt",
    "build_role_persona_prompt", "build_role_reanchor_advisory", "check_pillar_1_intent",
    "check_pillar_2_behavior", "check_pillar_3_explicit_role", "classify_agent_role",
    "classify_agent_role_details", "extract_crosstalk_role_from_payload", "extract_crosstalk_role_hint",
    "get_role_pinning_cadence", "has_delegation_tool_calls", "has_native_compaction_summary",
    "has_parent_conversation", "is_native_slash_command", "load_sticky_role_state",
    "migrate_sticky_role_state", "normalize_sticky_role_state", "resolve_cid_state_dir",
    "resolve_conv_and_brain", "save_sticky_role_state", "strip_compaction_summary_text",
    "update_sticky_role_state",
]
