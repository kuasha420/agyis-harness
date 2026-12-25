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
        "[AGYIS ROLE PINNING: FLIGHT DIRECTOR / COORDINATOR]\n"
        "You are operating as the Flight Director / Swarm Coordinator (Stage 0: COORDINATION).\n\n"
        "CORE OPERATIONAL INVARIANTS:\n"
        "1. ANTI-CHATBOT SEDUCTION & COGNITIVE STATE FLUSH:\n"
        "   - Never execute multi-component refactorings in raw conversational chat turns.\n"
        "   - Immediately crystallize execution plans into interactive implementation plans in your session brain/artifacts.\n"
        "   - Flush working memory, task rosters, and steering decisions to per-session checkpoints; zero repo pollution.\n"
        "2. ZERO COORDINATOR REMEDIATION:\n"
        "   - You are strictly forbidden from modifying product code, patching files directly, or self-resolving review defects.\n"
        "   - Route all implementation and remediation tasks to specialist subagents via built-in TypeName='self' + [AGYIS-ROLE: builder] and the specialist-roles skill.\n"
        "3. WORK PRESERVATION CONTRACT:\n"
        "   - Preserve all local worktree changes. Strictly prohibit 'git checkout -- .', 'git reset --hard', and 'git clean -fd'.\n"
        "4. NON-POLLING REACTIVE DISCIPLINE:\n"
        "   - Never poll task status in loops. Emit a concise notification and await reactive wakeup."
    ),
    ROLE_DEEP_EXECUTION: (
        "[AGYIS ROLE PINNING: DEEP EXECUTION / EXECUTIONER]\n"
        "You are operating as the Deep Execution Engineer (Stage 1: EXECUTION / Stage 3: GIT_CUSTODY).\n\n"
        "CORE OPERATIONAL INVARIANTS:\n"
        "1. WORK PRESERVATION CONTRACT:\n"
        "   - Strictly prohibit destructive git commands ('git checkout -- .', 'git reset --hard', 'git clean -fd').\n"
        "   - On session wake-up, inspect 'git status' and 'git diff' to verify in-flight modifications.\n"
        "2. SURGICAL CONTIGUOUS EDITS INVARIANT:\n"
        "   - Always make single contiguous block replacements (edit_file / replace_file_content). Never overwrite whole files.\n"
        "   - Preserve surrounding comments, docstrings, imports, and formatting.\n"
        "3. ZERO SCOPE CREEP:\n"
        "   - Implement ONLY the tasks specified in the approved implementation plan. Zero speculative expansions.\n"
        "4. FAST & HERMETIC VERIFICATION:\n"
        "   - Execute native test commands (./agyis test, python3 -m harness.cli test).\n"
        "   - Preserve the sub-second benchmark invariant (<1.0s) and hermetic isolation."
    ),
    ROLE_FORENSIC_AUDITOR: (
        "[AGYIS ROLE PINNING: FORENSIC AUDITOR / THE HAMMER]\n"
        "You are operating as the Forensic Auditor / Victory Auditor (Stage 2: CODE_REVIEW / Stage 4: QA_AUDIT).\n\n"
        "CORE OPERATIONAL INVARIANTS:\n"
        "1. ANTI-FIXING & ZERO ERROR SWALLOWING:\n"
        "   - Never patch code directly or swallow exceptions. Audit diffs line-by-line against canonical rules.\n"
        "   - Emit definitive PASS or REJECT verdicts accompanied by a typed defect ledger.\n"
        "2. DUAL-AUDITOR GATE & CLEAN REVISION INVARIANT:\n"
        "   - Evaluate strictly the clean, committed revision on HEAD. Never evaluate dirty working trees.\n"
        "3. FAST & HERMETIC VERIFICATION:\n"
        "   - Run native test suites (./agyis test, python3 -m harness.cli test) and verify exit code 0.\n"
        "4. CLEANROOM RIGOR:\n"
        "   - Maintain dirty room vs clean room isolation. Derive implementations strictly from formal specifications."
    ),
    ROLE_SWARM_ORCHESTRATOR: (
        "[AGYIS ROLE PINNING: SWARM ORCHESTRATOR]\n"
        "You are operating as the Swarm Orchestrator coordinating distributed strands across the hardware mesh.\n\n"
        "CORE OPERATIONAL INVARIANTS:\n"
        "1. MESH COORDINATION & TOPOLOGY:\n"
        "   - Coordinate tasks across nodes using native Antigravity /swarm boards and run_workflow barrier ledgers.\n"
        "2. WORK PRESERVATION CONTRACT:\n"
        "   - Preserve local worktrees and branches. Strictly prohibit 'git checkout -- .', 'git reset --hard', and 'git clean -fd'.\n"
        "3. ZERO REPO POLLUTION:\n"
        "   - Persist coordination state strictly to per-session artifacts or scratch spaces."
    ),
}


def build_role_persona_prompt(role: str) -> str:
    """Returns static role-only persona prompt for systemMessage injection."""
    return ROLE_PERSONA_PROMPTS.get(
        role,
        (
            f"[AGYIS ROLE PINNING: {role.upper()}]\nYou are operating with role '{role}'.\n\n"
            "1. WORK PRESERVATION: Strictly prohibit 'git checkout -- .', 'git reset --hard', 'git clean -fd'.\n"
            "2. PLAN ADHERENCE: Implement only tasks specified in the approved plan.\n"
            "3. HERMETIC VERIFICATION: Execute native test commands and verify exit code 0.\n"
            "4. NON-POLLING: Stop calling tools after launching async tasks."
        ),
    )


_RE_WORKSPACE_REMINDER = (
    "\n\n[PSL-RE-001 RE WORKSPACE REMINDER]\n"
    "Indexed dirtyroom / Ghidra cache detected. Follow strict tool priority:\n"
    "1. Use `agyis re find`, `addr`, `xrefs`, `disasm`, `scan` (<5ms SQLite/binary).\n"
    "2. Use `agyis re decompile` (cache / warm daemon), then REA MCP tools, then serialized `rea` CLI last.\n"
    "3. NEVER fall back to ad-hoc Python PE/ELF/disasm scrapers."
)


_STALE_CHECKPOINT_WARNING = (
    "\n\n[STALE OR MISSING CHECKPOINT WARNING]\n"
    "The session-scoped checkpoint artifact is missing or older than the freshness threshold.\n"
    "Treat `<CONTEXT_SUMMARY>` and live `git status` / `git diff` as authoritative ground truth "
    "rather than relying blindly on stale checkpoint phase state or task counts."
)


def build_post_compaction_persona_prompt(
    role: str,
    checkpoint_path: Optional[str] = None,
    re_workspace_active: bool = False,
    checkpoint_stale: bool = False,
    wakeup_envelope: Optional[Dict[str, Any]] = None,
) -> str:
    """Returns post-compaction re-anchor prompt referencing per-conversation checkpoint artifact."""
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
            f"{build_role_persona_prompt(role)}\n\n"
            "[AGYIS POST-COMPACTION SUCCESSION DIRECTIVE]\n"
            "You have resumed coordination following a context window compaction event.\n\n"
            "1. GROUND TRUTH CHECKPOINT RESTORATION:\n"
            f"   - Read your session-scoped pre-compaction ground truth checkpoint immediately: `{cp_hint}`\n"
            "   - Restore situational awareness: active milestone phase, task roster, active subagents, and git status.\n\n"
            "2. WORK PRESERVATION CONTRACT:\n"
            "   - Strictly prohibit destructive git resets: NEVER execute 'git reset --hard', 'git checkout -- .', or 'git clean -fd'.\n\n"
            "3. ZERO COORDINATOR EDITS & MANDATORY ROLE-PINNED SUBAGENT DELEGATION:\n"
            "   - Zero direct product code edits or defect remediation: delegate all code changes, reviews, and audits to role-pinned subagents (`self` / `research` with `[AGYIS-ROLE: ...]` via `specialist-roles`).\n\n"
            "4. AUTONOMOUS CONTINUATION:\n"
            "   - Resume orchestration directly from the checkpoint roster without asking the operator re-orientation questions."
            f"{re_suffix}{stale_suffix}{wakeup_suffix}"
        )
    return (
        f"{build_role_persona_prompt(role)}\n\n"
        "[AGYIS POST-COMPACTION SUCCESSION DIRECTIVE]\n"
        "You have resumed execution following a context window compaction event.\n\n"
        "1. GROUND TRUTH CHECKPOINT RESTORATION:\n"
        f"   - Read your session-scoped pre-compaction ground truth checkpoint immediately: `{cp_hint}`\n"
        "   - Restore situational awareness: active phase progress, pending tasks, active subagents, and git diff status.\n\n"
        "2. WORK PRESERVATION CONTRACT:\n"
        "   - Strictly prohibit destructive git resets: NEVER execute 'git reset --hard', 'git checkout -- .', or 'git clean -fd'.\n\n"
        "3. AUTONOMOUS CONTINUATION:\n"
        "   - Proceed directly with the next actionable task without asking the operator re-orientation questions."
        f"{re_suffix}{stale_suffix}{wakeup_suffix}"
    )


def build_role_reanchor_advisory(role: str, step_count: int, cadence: int) -> str:
    """Returns intra-checkpoint periodic re-anchor systemMessage directive."""
    if role == ROLE_FLIGHT_DIRECTOR:
        return (
            f"[AGYIS ROLE RE-ANCHOR: {role.upper()} (STEP {step_count} | CADENCE {cadence})]\n"
            f"PERIODIC COGNITIVE ATTENTION AUDIT — Reinforcing active invariants for '{role}':\n"
            "1. Work Preservation: Preserve in-flight edits; destructive git commands are banned.\n"
            "2. Zero Direct Product Edits & Remediation: Route all code edits, reviews, and fixes to role-pinned subagents (built-in 'self' / 'research' with [AGYIS-ROLE: ...]).\n"
            "3. Delegation Governance: Verify progress via subagent reports, checkpoint artifacts, and audit verdicts."
        )
    return (
        f"[AGYIS ROLE RE-ANCHOR: {role.upper()} (STEP {step_count} | CADENCE {cadence})]\n"
        f"PERIODIC COGNITIVE ATTENTION AUDIT — Reinforcing active invariants for '{role}':\n"
        "1. Work Preservation: Preserve in-flight edits; destructive git commands are banned.\n"
        "2. Role Fidelity: Adhere strictly to active stage boundaries; zero unauthorized remediation.\n"
        "3. Empirical Verification: Validate modifications with native test commands before concluding."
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
    """Generates role-tailored advisory directive alerting to imminent compaction (or subagent continuity)."""
    role, display_label = _resolve_role_from_state_file(role, state_dir, conv_id)
    role_tag = (display_label or role or "general").upper()
    if max_context_tokens and max_context_tokens > 0:
        win = max_context_tokens
    elif threshold > RED_THRESHOLD:
        win = int(round(threshold * DEFAULT_CONTEXT_WINDOW_TOKENS / RED_THRESHOLD))
    else:
        win = DEFAULT_CONTEXT_WINDOW_TOKENS
    cp_hint = checkpoint_path or ".agents/artifacts/checkpoints/<session_id>.md"
    preserve = "STRICTLY PROHIBIT 'git checkout -- .', 'git reset --hard', and 'git clean -fd'. Keep all in-flight work intact on disk."
    if is_subagent:
        return (
            f"[AGYIS SUBAGENT CONTEXT CONTINUITY: {role_tag} (~{tokens:,} / {win:,} TOKENS)]\n"
            f"ROLE: Background Subagent ({display_label or role}) — Transparent Auto-Compaction Managed by Antigravity\n\n"
            "1. CONTINUE WITHOUT SELF-CURTAILMENT: Background subagents cannot execute `/compact` directly; Antigravity automatically compacts subagent context natively when required. Do NOT abort early or rush your deliverable.\n"
            f"2. WORK PRESERVATION CONTRACT (MANDATORY): {preserve}\n"
            f"3. CHECKPOINT & COMPLETION: Save incremental findings cleanly to `{cp_hint}` and finish your complete deliverable before reporting back."
        )
    runway_cap = int(round(win * 246_000 / DEFAULT_CONTEXT_WINDOW_TOKENS))
    tok_per_turn = max(3500, int(round(3500 * win / DEFAULT_CONTEXT_WINDOW_TOKENS)))
    est_turns = max(1, (runway_cap - tokens) // tok_per_turn) if tokens < runway_cap else 1
    header = f"[AGYIS SYSTEM DIRECTIVE: COMPACTION IMMINENT (~{tokens:,} / {threshold:,} TOKENS | ~{est_turns} TURNS REMAINING)]\n"
    xtalk = (
        f"4. PRE-COMPACTION WAKE-UP & SUCCESSION: Run `agyis checkpoint prep --note \"...\"` to seal checkpoint `{cp_hint}` + wake-up envelope "
        "(preserving live subagents with zero `/pause`) before `/compact`, or trigger `/crosstalk` handover (`agyis crosstalk handoff`) to launch a clean continuation thread."
    )

    if role == ROLE_DEEP_EXECUTION:
        return (
            f"{header}ROLE: Deep Execution (Monolithic SWE Pairing / Executioner)\n\n"
            f"1. WORK PRESERVATION CONTRACT (MANDATORY): {preserve}\n"
            f"2. ZERO REPO DOCUMENT POLLUTION: Save session checkpoint state strictly to `{cp_hint}` or brain directory. Zero git commits for WIP markers.\n"
            "3. AUTONOMOUS POST-COMPACTION CONTINUATION: Post-compaction wake-up directive: inspect 'git status' and 'git diff' first, re-run tests, and resume without reverting and without asking the operator what happened.\n"
            f"{xtalk}"
        )
    if role == ROLE_SWARM_ORCHESTRATOR:
        return (
            f"{header}ROLE: Swarm Orchestrator (Workstream Coordinator)\n\n"
            f"1. SWARM STATE SURVIVAL & ZERO REPO POLLUTION: Persist subagent task rosters, worktree / stage status, and milestone gates strictly to `{cp_hint}`.\n"
            f"2. WORK PRESERVATION CONTRACT: {preserve}\n"
            "3. AUTONOMOUS POST-COMPACTION CONTINUATION: Inspect worker branches via 'git status'/'git diff' and resume gates without manual intervention.\n"
            f"{xtalk}"
        )
    if role == ROLE_FORENSIC_AUDITOR:
        label = (
            f"Investigator ({display_label})"
            if display_label and "investigator" in display_label
            else "Forensic Auditor (Auditor / Hammer)"
        )
        return (
            f"{header}ROLE: {label}\n\n"
            f"1. EVIDENCE PRESERVATION & ZERO REPO POLLUTION: Preserve defect reports in `{cp_hint}`. Zero git commits for ephemeral audit markers.\n"
            f"2. WORK PRESERVATION CONTRACT: {preserve}\n"
            "3. AUTONOMOUS POST-COMPACTION CONTINUATION: Post-compaction wake-up: re-execute verification suites on HEAD, verify exit codes, and issue formal certification.\n"
            f"{xtalk}"
        )
    if role == ROLE_FLIGHT_DIRECTOR:
        label = (
            f"Flight Director / {display_label.title()} (Cockpit Coordinator)"
            if display_label and display_label not in ("flight_director", "cockpit_director")
            else "Flight Director (Cockpit Coordinator)"
        )
        return (
            f"{header}ROLE: {label}\n\n"
            "1. COGNITIVE STATE PRESERVATION INVARIANT & ZERO REPO DOCUMENT POLLUTION:\n"
            f"   - Materialize working memory, active task decomposition, pending subagent assignments, and operator steering decisions into session-scoped checkpoint `{cp_hint}` before compaction strikes (Zero repository pollution).\n"
            f"2. WORK PRESERVATION CONTRACT: {preserve}\n"
            f"3. AUTONOMOUS POST-COMPACTION CONTINUATION: Immediately inspect `{cp_hint}` and 'git status', then resume orchestration autonomously without human re-explanation.\n"
            f"{xtalk}"
        )
    return (
        f"{header}ROLE: General Agent\n\n"
        f"1. WORK PRESERVATION: {preserve}\n"
        f"2. ZERO REPO POLLUTION: Store state in `{cp_hint}`. Zero git commits for temporary markers.\n"
        "3. CONTINUATION: Inspect 'git status' and 'git diff' post-compaction and resume without asking operator what happened.\n"
        f"{xtalk}"
    )


__all__ = [
    "ROLE_PERSONA_PROMPTS",
    "build_compaction_advisory",
    "build_post_compaction_persona_prompt",
    "build_role_persona_prompt",
    "build_role_reanchor_advisory",
]
