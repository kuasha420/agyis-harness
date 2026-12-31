# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Role-Tailored Persona Prompts, Re-Anchors, and Compaction Advisories (#85, #109, #110).

Extracted leaf module from `role_pinning.py` for AFF compliance and shared import.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Tuple

from harness.trajectory import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    RED_THRESHOLD,
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    normalize_cid,
    normalize_role_str,
)

ROLE_PERSONA_PROMPTS: Dict[str, str] = {
    ROLE_FLIGHT_DIRECTOR: (
        "[AGYIS:ROLE role=flight_director stage=coordination]\n"
        "delegate=role_pinned_subagents direct_edits=forbidden git_destructive=banned polling=reactive_wait"
    ),
    ROLE_DEEP_EXECUTION: (
        "[AGYIS:ROLE role=deep_execution stage=execution]\n"
        "edits=surgical_contiguous scope=plan_only verify=native_tests git_destructive=banned"
    ),
    ROLE_FORENSIC_AUDITOR: (
        "[AGYIS:ROLE role=forensic_auditor stage=audit]\n"
        "mode=read_only_verdict direct_fixes=forbidden verify=clean_head_tests cleanroom=strict"
    ),
    ROLE_SWARM_ORCHESTRATOR: (
        "[AGYIS:ROLE role=swarm_orchestrator stage=mesh]\n"
        "coord=swarm_board state=artifacts_only git_destructive=banned"
    ),
}


def build_role_persona_prompt(role: str) -> str:
    """Returns compact 2-line [AGYIS:ROLE ...] persona anchor for Turn-0 explicit role pinning."""
    return ROLE_PERSONA_PROMPTS.get(
        role,
        (
            f"[AGYIS:ROLE role={role}]\n"
            "scope=plan_only verify=native_tests git_destructive=banned polling=reactive_wait"
        ),
    )


_RE_WORKSPACE_REMINDER = (
    "\n[AGYIS:RE_TOOLS priority=agyis_re_cli>decompile>rea_mcp>rea_cli adhoc_scrapers=banned]"
)


_STALE_CHECKPOINT_WARNING = (
    "\n[AGYIS:CHECKPOINT status=stale_or_missing truth=<CONTEXT_SUMMARY>+git_status]"
)


def build_post_compaction_persona_prompt(
    role: str,
    checkpoint_path: Optional[str] = None,
    re_workspace_active: bool = False,
    checkpoint_stale: bool = False,
    wakeup_envelope: Optional[Dict[str, Any]] = None,
) -> str:
    """Returns compact single-shot post-/compact restore directive referencing per-CID checkpoint."""
    cp_hint = checkpoint_path or ".agents/artifacts/checkpoints/<session_id>.md"
    re_suffix = _RE_WORKSPACE_REMINDER if re_workspace_active else ""
    stale_suffix = _STALE_CHECKPOINT_WARNING if checkpoint_stale else ""
    wakeup_suffix = ""
    if wakeup_envelope:
        try:
            from harness.trajectory.wakeup_envelope import format_wakeup_prompt_block

            wakeup_block = format_wakeup_prompt_block(wakeup_envelope)
            if wakeup_block:
                wakeup_suffix = f"\n\n{wakeup_block}"
        except Exception as exc:
            sys.stderr.write(f"[AGYIS ROLE PROMPTS] Failed formatting wake-up envelope: {exc}\n")
    if role == ROLE_FLIGHT_DIRECTOR:
        return (
            f"[AGYIS:RESTORE role=flight_director checkpoint={cp_hint} direct_edits=forbidden]\n"
            "action=read_checkpoint_and_resume delegate=role_pinned_subagents git_destructive=banned"
            f"{re_suffix}{stale_suffix}{wakeup_suffix}"
        )
    return (
        f"[AGYIS:RESTORE role={role} checkpoint={cp_hint}]\n"
        "action=read_checkpoint_and_git_status resume=autonomous git_destructive=banned"
        f"{re_suffix}{stale_suffix}{wakeup_suffix}"
    )


def _resolve_role_from_state_file(
    role: str,
    state_dir: Optional[Path],
    conv_id: Optional[str],
) -> Tuple[str, Optional[str]]:
    """Resolves pinned role and display label from `role_state_<cid>.json` across compaction."""
    eff_role = str(role or "").strip()
    display_label: Optional[str] = None
    if state_dir is None or not conv_id or conv_id == "default":
        return eff_role, display_label
    norm_cid = normalize_cid(conv_id)
    state_path = Path(state_dir) / f"role_state_{norm_cid}.json"
    if not state_path.is_file():
        return eff_role, display_label
    try:
        if not (0 < state_path.stat().st_size <= 65_536):
            return eff_role, display_label
        parsed = json.loads(state_path.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(parsed, dict) or parsed.get("conversation_id") != norm_cid:
            return eff_role, display_label
        if parsed.get("is_fallback"):
            return eff_role, display_label
        raw_pinned = str(parsed.get("pinned_role") or parsed.get("role") or "").strip()
        raw_label = str(parsed.get("crosstalk_role") or parsed.get("agent_name") or "").strip()
        norm_pinned = normalize_role_str(raw_pinned) if raw_pinned else None
        if norm_pinned:
            eff_role = norm_pinned
        if raw_label:
            display_label = raw_label.lower()
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return eff_role, display_label
    return eff_role, display_label


def build_compaction_advisory(
    role: str,
    tokens: int,
    threshold: int = RED_THRESHOLD,
    max_context_tokens: Optional[int] = None,
    checkpoint_path: Optional[str] = None,
    is_subagent: bool = False,
    *,
    state_dir: Optional[Path] = None,
    conv_id: Optional[str] = None,
) -> str:
    """Generates compact 2-line [AGYIS:CTX ...] advisory for red-zone compaction or subagent continuity."""
    role, display_label = _resolve_role_from_state_file(role, state_dir, conv_id)
    role_val = (display_label or role or "general").lower()
    if max_context_tokens and max_context_tokens > 0:
        win = max_context_tokens
    elif threshold > RED_THRESHOLD:
        win = int(round(threshold * DEFAULT_CONTEXT_WINDOW_TOKENS / RED_THRESHOLD))
    else:
        win = DEFAULT_CONTEXT_WINDOW_TOKENS
    cp_hint = checkpoint_path or ".agents/artifacts/checkpoints/<session_id>.md"
    pct = int(round(100 * tokens / win)) if win > 0 else 0
    if is_subagent:
        return (
            f"[AGYIS:CTX mode=subagent_continuity role={role_val} tokens={tokens}/{win} pct={pct}%]\n"
            f"action=continue_full_deliverable auto_compact=native checkpoint={cp_hint} git_destructive=banned"
        )
    runway_cap = int(round(win * 246_000 / DEFAULT_CONTEXT_WINDOW_TOKENS))
    tok_per_turn = max(3500, int(round(3500 * win / DEFAULT_CONTEXT_WINDOW_TOKENS)))
    est_turns = max(1, (runway_cap - tokens) // tok_per_turn) if tokens < runway_cap else 1
    role_focus_map = {
        ROLE_DEEP_EXECUTION: "resume=git_status_diff_tests",
        ROLE_SWARM_ORCHESTRATOR: "persist=roster_branches_gates",
        ROLE_FORENSIC_AUDITOR: "resume=verify_clean_head_tests",
        ROLE_FLIGHT_DIRECTOR: "persist=roster_steering_decisions",
    }
    focus = role_focus_map.get(role, "resume=git_status_diff")
    return (
        f"[AGYIS:CTX zone=red role={role_val} tokens={tokens}/{win} threshold={threshold} runway=~{est_turns}t]\n"
        f"action=agyis_checkpoint_prep_then_compact checkpoint={cp_hint} handoff=/crosstalk {focus} git_destructive=banned"
    )


__all__ = [
    "ROLE_PERSONA_PROMPTS",
    "build_compaction_advisory",
    "build_post_compaction_persona_prompt",
    "build_role_persona_prompt",
]
