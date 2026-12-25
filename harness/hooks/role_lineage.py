# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Shared Role & Exact Agent-Name Resolver for Lifecycle Hooks (Wave 1.2 / RCA 450616c1).

Propagates both the normalized canonical role bucket (`deep_execution`, `forensic_auditor`,
`flight_director`, `swarm_orchestrator`) and exact specialist role/agent token (`custodian`,
`investigator`, `builder`, `reviewer`, `planner`, `auditor`, or legacy `agyis_*` monikers)
from Turn-0 `[AGYIS-ROLE: ...]` / `[CROSSTALK-ROLE: ...]` markers, payload, sticky CID state,
and native `conversation_summaries.db` lineage.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from harness.hooks.role_pinning import (
    _CANONICAL_ROLE_BUCKETS,
    _EPHEMERAL_CIDS,
    _WRAPPER_AGENT_NAMES,
    _collect_search_paths,
    check_pillar_3_explicit_role,
    extract_crosstalk_role_from_payload,
    has_parent_conversation,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
)
from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_SWARM_ORCHESTRATOR,
    normalize_role_str,
    read_conversation_lineage,
)

_EXPLICIT_ROLE_KEYS: Tuple[str, ...] = (
    "agentName",
    "agent_name",
    "subagentType",
    "subagent_role",
    "subagentRole",
    "typeName",
    "agentType",
    "agent_type",
    "archetype",
    "role",
)


def _extract_explicit_role_tokens(
    payload: Dict[str, Any],
    role: Optional[str],
    *,
    allow_wrappers: bool = False,
    include_env: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Extracts (normalized_role, exact_agent_name) from explicit role arg, payload, and optional env."""
    norm_role: Optional[str] = None
    exact_agent: Optional[str] = None

    if isinstance(role, str) and role.strip():
        raw_r = role.strip()
        matched_r = normalize_role_str(raw_r)
        if matched_r and (allow_wrappers or raw_r.lower() not in _WRAPPER_AGENT_NAMES):
            norm_role = matched_r
            if raw_r.lower() not in _CANONICAL_ROLE_BUCKETS:
                exact_agent = raw_r

    holders = [
        payload,
        *(pd for pk in ("agent", "subagent", "metadata", "context") if isinstance((pd := payload.get(pk)), dict)),
    ]
    for holder in holders:
        for key in _EXPLICIT_ROLE_KEYS:
            val = holder.get(key)
            if not isinstance(val, str) or not val.strip():
                continue
            raw_v = val.strip()
            if not allow_wrappers and raw_v.lower() in _WRAPPER_AGENT_NAMES:
                continue
            matched = normalize_role_str(raw_v)
            if not matched:
                continue
            if norm_role is None:
                norm_role = matched
            if exact_agent is None and raw_v.lower() not in _CANONICAL_ROLE_BUCKETS and matched == norm_role:
                exact_agent = raw_v
            if norm_role is not None and exact_agent is not None:
                return norm_role, exact_agent

    if include_env:
        for env_key in ("AGYIS_AGENT_NAME", "AGYIS_ROLE", "ANTIGRAVITY_AGENT_ROLE"):
            env_val = (os.environ.get(env_key) or "").strip()
            if not env_val or (not allow_wrappers and env_val.lower() in _WRAPPER_AGENT_NAMES):
                continue
            matched = normalize_role_str(env_val)
            if not matched:
                continue
            if norm_role is None:
                norm_role = matched
            if exact_agent is None and env_val.lower() not in _CANONICAL_ROLE_BUCKETS and matched == norm_role:
                exact_agent = env_val
    return norm_role, exact_agent


def _load_cid_sticky_state(
    eff_cid: str,
    payload: Dict[str, Any],
    state_dir: Optional[Path],
) -> Optional[Dict[str, Any]]:
    """Loads sticky role state across explicit state_dir, brain/<cid>/.agyis, and workspace checkpoints."""
    if not eff_cid or eff_cid in _EPHEMERAL_CIDS:
        return None
    cand_dirs: list[Path] = []

    def _add_dir(d: Optional[Path]) -> None:
        if d is not None and d not in cand_dirs:
            cand_dirs.append(d)

    if state_dir is not None:
        _add_dir(state_dir)
        _add_dir(state_dir / "checkpoints" / eff_cid)

    ws_dirs = _collect_search_paths(payload, include_cwd=False)
    for ws_dir in ws_dirs:
        _add_dir(resolve_cid_state_dir(eff_cid, workspace_dir=ws_dir, payload=payload))
        _add_dir(ws_dir / ".agents" / "artifacts" / "checkpoints" / eff_cid)
    if not ws_dirs:
        _add_dir(resolve_cid_state_dir(eff_cid, workspace_dir=None, payload=payload))

    fallback_match: Optional[Dict[str, Any]] = None
    for d in cand_dirs:
        st = load_sticky_role_state(d, eff_cid)
        if st is None:
            continue
        if not st.get("is_fallback"):
            return st
        if fallback_match is None:
            fallback_match = st
    return fallback_match


def _resolve_sticky_state_role(
    eff_cid: str,
    eff_payload: Dict[str, Any],
    state_dir: Optional[Path],
    is_child: bool,
    norm_role: Optional[str],
    exact_agent: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Consults CID-scoped sticky role state while guarding against poisoned or stale fallback entries."""
    sticky = _load_cid_sticky_state(eff_cid, eff_payload, state_dir)
    if not sticky:
        return norm_role, exact_agent

    sticky_role = normalize_role_str(sticky.get("pinned_role") or sticky.get("role"))
    sticky_agent = sticky.get("agent_name") if isinstance(sticky.get("agent_name"), str) else None
    sticky_agent_role = normalize_role_str(sticky_agent) if sticky_agent else None
    sticky_origin = str(sticky.get("sticky_origin") or sticky.get("source") or "").strip().lower()
    has_delegated = bool(sticky.get("has_delegated"))
    allow_coordinator_fallback = bool(
        not is_child
        and sticky_role in (ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR)
        and (has_delegated or sticky_origin in ("explicit", "crosstalk_role", "crosstalk_baton", "pillar_3", "pillar_1", "pillar_2"))
    )
    poisoned = bool(
        (is_child and sticky_role == ROLE_FLIGHT_DIRECTOR and sticky_agent_role != ROLE_FLIGHT_DIRECTOR)
        or (sticky_agent_role is not None and sticky_role != sticky_agent_role)
        or (bool(sticky.get("is_fallback")) and not allow_coordinator_fallback)
    )
    if poisoned:
        return norm_role, exact_agent

    if norm_role is None and sticky_role:
        norm_role = sticky_role
    if exact_agent is None and sticky_agent and (normalize_role_str(sticky_agent) == norm_role or norm_role is None):
        exact_agent = sticky_agent
    return norm_role, exact_agent


def _apply_wrapper_tokens(
    eff_payload: Dict[str, Any],
    role: Optional[str],
    norm_role: Optional[str],
    exact_agent: Optional[str],
    *,
    include_env: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Applies wrapper-tolerant explicit role extraction when norm_role is still unresolved."""
    if norm_role is not None:
        return norm_role, exact_agent
    w_role, w_agent = _extract_explicit_role_tokens(
        eff_payload, role, allow_wrappers=True, include_env=include_env
    )
    if w_role is not None:
        norm_role = w_role
        if exact_agent is None:
            exact_agent = w_agent
    return norm_role, exact_agent


def _resolve_with_lineage(
    eff_payload: Dict[str, Any],
    eff_cid: str,
    eff_brain: Optional[Path],
    has_cid: bool,
    role: Optional[str],
    state_dir: Optional[Path],
    db_dir: Optional[Path],
    norm_role: Optional[str],
    exact_agent: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Resolves role and agent name using DB lineage, sticky state, Pillar 3, and child defaults."""
    parent_cid, db_agent_name, depth = (
        read_conversation_lineage(eff_cid, brain_dir=eff_brain, db_dir=db_dir)
        if has_cid
        else (None, None, 0)
    )
    is_child = bool(
        parent_cid
        or depth > 0
        or has_parent_conversation(eff_payload, eff_cid, brain_dir=eff_brain, db_dir=db_dir)
    )

    wrapper_db_role: Optional[str] = None
    wrapper_db_agent: Optional[str] = None
    if db_agent_name:
        db_role = normalize_role_str(db_agent_name)
        if db_agent_name.strip().lower() in _WRAPPER_AGENT_NAMES:
            wrapper_db_role = db_role
            wrapper_db_agent = db_agent_name
        else:
            if norm_role is None and db_role:
                norm_role = db_role
            if exact_agent is None:
                exact_agent = db_agent_name

    if has_cid and (norm_role is None or exact_agent is None):
        norm_role, exact_agent = _resolve_sticky_state_role(
            eff_cid, eff_payload, state_dir, is_child, norm_role, exact_agent
        )

    norm_role, exact_agent = _apply_wrapper_tokens(
        eff_payload, role, norm_role, exact_agent, include_env=not is_child
    )

    if norm_role is None:
        norm_role = check_pillar_3_explicit_role(eff_payload, conversation_id=eff_cid, is_child=is_child)
    if norm_role is None and wrapper_db_role:
        norm_role = wrapper_db_role
    if norm_role is None and is_child:
        norm_role = ROLE_DEEP_EXECUTION
    if exact_agent is None and wrapper_db_agent and (wrapper_db_role is None or wrapper_db_role == norm_role):
        exact_agent = wrapper_db_agent
    return norm_role, exact_agent


def resolve_hook_role_and_agent(
    payload: Optional[Dict[str, Any]],
    *,
    role: Optional[str] = None,
    conv_id: str = "",
    state_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    db_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolves (normalized_role, exact_agent_name) for PreToolUse, PreInvocation, and Stop hooks."""
    eff_payload = payload if isinstance(payload, dict) else {}
    norm_role, exact_agent = _extract_explicit_role_tokens(eff_payload, role, include_env=False)
    if norm_role is not None and exact_agent is not None:
        return norm_role, exact_agent

    eff_cid, art_brain = resolve_conv_and_brain(eff_payload, conv_id)
    eff_brain = brain_dir or (art_brain.parent if (art_brain is not None and art_brain.name == eff_cid) else None)
    has_cid = bool(eff_cid and eff_cid not in _EPHEMERAL_CIDS)

    if norm_role is None:
        xt_role, xt_raw = extract_crosstalk_role_from_payload(
            eff_payload,
            conversation_id=eff_cid if has_cid else "",
            db_dir=db_dir,
            brain_dir=eff_brain,
        )
        if xt_role:
            norm_role = xt_role
            if exact_agent is None and xt_raw and xt_raw.lower() not in _CANONICAL_ROLE_BUCKETS:
                exact_agent = xt_raw

    is_child_hint = has_parent_conversation(eff_payload, eff_cid, brain_dir=eff_brain, db_dir=db_dir)
    if has_cid or brain_dir is not None or db_dir is not None or is_child_hint:
        return _resolve_with_lineage(
            eff_payload, eff_cid, eff_brain, has_cid, role, state_dir, db_dir, norm_role, exact_agent
        )
    return _apply_wrapper_tokens(eff_payload, role, norm_role, exact_agent, include_env=True)


__all__ = ["resolve_hook_role_and_agent"]
