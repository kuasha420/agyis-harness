# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PreToolUse & Stop Gate Evaluators for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
from typing import Optional

from harness.hooks.fence_classifiers import (
    CODE_MUTATION_TOOLS, ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR, TIER_RANKS,
    check_has_mutable_code, is_artifact_or_scratch_path, is_code_file, is_commit_or_pr_command,
    is_test_file, normalize_role, resolve_artifact_dir, strip_quoted_shell_args,
)
from harness.hooks.fence_dispatch import (  # noqa: F401 - re-exported for test contracts
    _classify_dispatched_subagents,
    _emit_stop_deadlock_diagnostic,
    _evaluate_orchestrator_stop,
    _has_crosstalk_handoff,
    _has_dispatched_subagents,
    _resolve_isolated_native_dirs,
)
from harness.hooks.fence_gates_steps import (  # noqa: F401 - re-exported for test contracts
    _DEV_PROFILE_MUTATION_SKIP_MSG,
    _LOW_RISK_MUTATION_SKIP_MSG,
    _STOP_BYPASS_TERMINATION_REASONS,
    _check_diff_or_push_mutation,
    _check_staged_commit_mutation,
    _evaluate_stop_dirty_gates,
    _is_orchestrator_stop_caller,
    _matches_risk_paths,
    _resolve_gate_profile,
    _should_bypass_stop,
    _sync_turn_and_truth_anchor,
    is_repo_onboarded_for_mutation,
)
from harness.hooks.fence_state import (
    load_state,
    load_valid_test_receipt,
    reconcile_clean_git_state,
    save_state,
)
from harness.hooks.fence_tasks import _resolve_transcript_path, resolve_turn_id, sync_background_tasks  # noqa: F401
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.wire_compat import emit_stderr_diagnostic
from harness.trajectory.health import (
    CONTEXT_WINDOW_TOKENS,
    SOFT_CHECKPOINT_STEP_ADVISORY,  # noqa: F401
    extract_payload_context_window,
    get_scaled_step_horizon,
)
from harness.trajectory.sqlite_reader import (
    read_db_trajectory_state,
    resolve_checkpoint_invocation_count,
    resolve_checkpoint_step_count,
)


def check_pre_tool_use(
    tool_name: str,
    tool_args: dict,
    payload: dict | None = None,
    step_count: int | None = None,
    role: str | None = None,
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
) -> dict:
    """
    Evaluates PreToolUse constraints including stderr-only checkpoint horizon diagnostics.
    PreInvocation (`pre_invocation_steps.py`) is the single canonical injector for model-facing
    horizon advisories so PreToolUse never duplicates `pending_advisories`.
    Exempts non-executioner roles (flight_director, forensic_auditor).
    """
    effective_step = resolve_checkpoint_invocation_count(payload, conv_id=conv_id, explicit_step=step_count)

    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        role=role,
        conv_id=conv_id,
        state_dir=state_dir,
    )
    norm_role = normalize_role(resolved_role or exact_agent)
    if norm_role and norm_role != ROLE_DEEP_EXECUTION:
        return {"decision": "allow"}

    if norm_role == ROLE_DEEP_EXECUTION and effective_step is not None and effective_step >= 40:
        if tool_name in CODE_MUTATION_TOOLS:
            max_ctx = extract_payload_context_window(payload)
            if max_ctx is None and conv_id and conv_id != "default":
                db_metrics = read_db_trajectory_state(conv_id)
                max_ctx = db_metrics.max_context_tokens if db_metrics else CONTEXT_WINDOW_TOKENS
            horizon = get_scaled_step_horizon(max_ctx)
            if effective_step >= horizon:
                emit_stderr_diagnostic(
                    f"[AGYIS:HORIZON step={effective_step}/{horizon} tool={tool_name}]"
                )
                return {"decision": "allow"}

    return {"decision": "allow"}


check_completion_fence_pre_tool = check_pre_tool_use


def evaluate_commit_gate(
    state: dict,
    effective_cwd: Path | str | None,
    verified_tier: str | None = None,
    session_has_code: Optional[bool] = None,
    payload: Optional[dict] = None,
    cmd: str = "",
    state_dir: Path | None = None,
) -> Optional[dict]:
    """Canonical commit/PR verification gate shared by PreToolUse and Stop evaluators."""
    if not (is_commit_or_pr_command(cmd) or (payload and payload.get("gate_type") == "commit")):
        return None
    cmd_unquoted = strip_quoted_shell_args((cmd or "").strip()).lower()
    is_git_commit = bool(re.search(r"\bgit\s+commit\b", cmd_unquoted))
    has_commit_all = bool(re.search(r"(?:^|\s)(?:-[a-z]*a[a-z]*|--all)\b", cmd_unquoted))
    is_push_or_pr = bool(re.search(r"\bgit\s+push\b|\bgh\s+pr\s+create\b", cmd_unquoted))

    eff_ad = resolve_artifact_dir(payload)
    if session_has_code is None:
        reconcile_clean_git_state(
            state,
            effective_cwd,
            conv_id=state.get("conversation_id"),
            state_dir=state_dir,
        )
        session_has_code = any(
            (is_code_file(f) or f == "<shell-mutation>")
            and not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=eff_ad)
            for f in state.get("session_modified_files", [])
        ) or bool(state.get("code_dirty"))
    if not session_has_code and not (is_git_commit and not has_commit_all):
        return None
    repo_root = Path(effective_cwd or Path.cwd())
    profile, _policy = _resolve_gate_profile(repo_root)
    eff_tier = verified_tier if verified_tier is not None else state.get("verified_tier")
    eff_tier_rank = TIER_RANKS.get(eff_tier or "", 0)
    if session_has_code and eff_tier_rank < TIER_RANKS["pkg"]:
        is_external = profile == "external"
        has_valid_receipt = load_valid_test_receipt(repo_root, state_dir=state_dir, max_age_s=600.0) is not None
        if not has_valid_receipt:
            diff_receipt = (
                load_valid_test_receipt(repo_root, state_dir=state_dir, max_age_s=600.0, min_tier="diff")
                if is_external
                else None
            )
            if is_external and (eff_tier_rank >= TIER_RANKS["diff"] or diff_receipt is not None):
                label = eff_tier if eff_tier_rank >= TIER_RANKS["diff"] else diff_receipt["tier"]
                emit_stderr_diagnostic(
                    f"[AGYIS FENCE] Advisory: non-onboarded repo (.agyis/ absent); "
                    f"accepting recent exit-0 '{label}' test verification for commit."
                )
            else:
                recovery_cmd = "agyis test --diff" if is_external else "agyis test --full"
                return {
                    "decision": "deny",
                    "reason": (
                        "Commit Verification Required: Git commit and PR creation require full package or workspace test suite "
                        "('agyis test', 'agyis test --full', or 'pnpm test:full') before committing. "
                        f"Recovery: {recovery_cmd}"
                    ),
                }
    mutation_bypass = bool(os.environ.get("AGYIS_NO_MUTATION") == "1" or os.environ.get("AGYIS_FENCE_BYPASS") == "1")  # agyis: no-mutant bypass check
    if mutation_bypass:
        return None

    if is_git_commit and not has_commit_all:
        has_staged_changes, staged_deny = _check_staged_commit_mutation(repo_root, state, state_dir)
        if has_staged_changes:
            return staged_deny
        if not session_has_code:
            return None

    return _check_diff_or_push_mutation(state, effective_cwd, repo_root, is_push_or_pr, artifact_dir=eff_ad)


def _evaluate_commit_gate(
    state: dict,
    effective_cwd: Path | str,
    verified_tier: str | None,
    session_has_code: bool,
    payload: Optional[dict],
    state_dir: Path | None = None,
) -> Optional[dict]:
    """Evaluates commit verification gate when explicitly requested in payload."""
    return evaluate_commit_gate(
        state=state,
        effective_cwd=effective_cwd,
        verified_tier=verified_tier,
        session_has_code=session_has_code,
        payload=payload,
        state_dir=state_dir,
    )


def _evaluate_smell_gate(
    state: dict,
    effective_cwd: Path | str,
    conv_id: str,
    state_dir: Path | None,
) -> Optional[dict]:
    """Evaluates Turn-Level Static AST Test Smell Linting Fence."""
    if os.environ.get("AGYIS_ANTI_SYNTHETIC_BYPASS") == "1" or os.environ.get("AGYIS_FENCE_BYPASS") == "1":  # agyis: no-mutant bypass check
        return None
    candidate_files = list(dict.fromkeys(state.get("turn_modified_files", []) + state.get("last_modified_files", [])))
    test_files = [f for f in candidate_files if is_test_file(f)]
    if not test_files:
        return None

    from harness.test_smells.test_smells import audit_file_smells
    hard_rejections = []
    for tf in test_files:
        tf_path = Path(tf)
        if not tf_path.is_absolute() and effective_cwd:  # agyis: no-mutant path resolution
            tf_path = Path(effective_cwd) / tf_path
        if tf_path.is_file():
            try:
                for smell in audit_file_smells(tf_path):
                    if getattr(smell, "severity", "").lower() in ("hard_rejection", "error", "reject", "hard_reject"):
                        hard_rejections.append(smell)
            except Exception as exc:
                sys.stderr.write(f"[AGYIS FENCE] Warning: AST smell audit failed for '{tf_path}': {exc}\n")
    if not hard_rejections:
        return None

    first_smell = hard_rejections[0]
    block_count = state.get("block_count", 0)
    if block_count < 2:
        state["block_count"] = block_count + 1
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return {
            "decision": "continue",
            "reason": (
                f"Anti-Synthetic AST Linter Error: Synthetic Test Smell Rejection ({first_smell.rule_id} / zero-state-tautology): {first_smell.message} "
                f"in {first_smell.file_path}:{first_smell.line_number}. "
                "Resolve the synthetic test smell before stopping, or bypass with # agyis: no-smell <reason>."
            ),
        }
    state["turn_mutated"] = False  # agyis: no-mutant anti-deadlock reset
    state["turn_modified_files"] = []
    state["block_count"] = 0
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return _emit_stop_deadlock_diagnostic(
        conv_id,
        "Anti-deadlock valve tripped after 2 verification blocks. Exiting despite synthetic test smell.",
        state_dir,
    )


def _evaluate_handoff_gate(
    state: dict,
    effective_cwd: Path | str,
    verified_tier: str | None,
    session_has_code: bool,
    conv_id: str,
    state_dir: Path | None,
    payload: Optional[dict],
    artifact_dir: Path | str | None = None,
) -> Optional[dict]:
    """Evaluates subagent handoff / milestone verification and micro-mutation gates."""
    is_handoff_gate = bool(state.get("handoff_modified", False))
    if payload and (payload.get("gate_type") in ("handoff", "milestone") or payload.get("action") == "evaluate_handoff"):
        is_handoff_gate = True
    if os.environ.get("AGYIS_COMPLETION_FENCE_GATE", "").lower() in ("handoff", "milestone"):
        is_handoff_gate = True

    all_mods = set(state.get("last_modified_files", []) + state.get("turn_modified_files", []) + state.get("session_modified_files", []))
    for f in all_mods:
        norm_f = str(f).replace("\\", "/").lower()
        if ".agents/artifacts/crosstalk/" in norm_f:
            continue
        p_name = Path(f).name.lower()
        if p_name == "handoff.md" or (p_name.startswith("handoff") and p_name.endswith(".md")):
            is_handoff_gate = True
            break

    if not (is_handoff_gate and session_has_code):
        return None

    def _trip_handoff_deadlock() -> dict:
        state["turn_mutated"] = False  # agyis: no-mutant anti-deadlock reset
        state["turn_modified_files"] = []
        state["handoff_modified"] = False  # agyis: no-mutant handoff flag reset
        state["block_count"] = 0
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return _emit_stop_deadlock_diagnostic(
            conv_id,
            "Anti-deadlock valve tripped after 2 verification blocks. Exiting despite unverified handoff.",
            state_dir,
        )

    repo_root = Path(effective_cwd or Path.cwd())
    profile, policy = _resolve_gate_profile(repo_root)
    required_tier = "diff" if profile == "external" else "affected"
    eff_tier_rank = TIER_RANKS.get(verified_tier or "", 0)
    if eff_tier_rank < TIER_RANKS[required_tier]:
        block_count = state.get("block_count", 0)
        if block_count < 2:
            state["block_count"] = block_count + 1
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return {
                "decision": "continue",
                "reason": (
                    "Handoff Verification Required: Subagent handoff detected ('handoff.md'). "
                    "Subagent handoffs and milestone completion require Tier 1B affected tests "
                    "('agyis test --affected' or 'pnpm test:affected') before completing handoff."
                ),
            }
        return _trip_handoff_deadlock()

    if profile == "external":
        emit_stderr_diagnostic(
            "[AGYIS FENCE] Advisory: external profile; skipping micro-mutation gate for handoff."
        )
        return None
    if profile not in policy.verification.mutation_enabled_profiles:
        emit_stderr_diagnostic(_DEV_PROFILE_MUTATION_SKIP_MSG)
        return None

    mutation_bypass = bool(os.environ.get("AGYIS_NO_MUTATION") == "1" or os.environ.get("AGYIS_FENCE_BYPASS") == "1")  # agyis: no-mutant bypass check
    modified_code_files = [
        f for f in state.get("session_modified_files", [])
        if (is_code_file(f) or f == "<shell-mutation>")
        and not is_test_file(f)
        and not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=artifact_dir)
    ]
    if modified_code_files and not _matches_risk_paths(modified_code_files, policy.verification.mutation_risk_paths):
        emit_stderr_diagnostic(_LOW_RISK_MUTATION_SKIP_MSG)
        return None

    has_mutables = check_has_mutable_code(
        state.get("session_modified_files", []), cwd=effective_cwd, artifact_dir=artifact_dir
    )
    if not mutation_bypass and has_mutables and not state.get("mutation_verified", False):  # agyis: no-mutant default false check
        block_count = state.get("block_count", 0)
        if block_count < 2:
            state["block_count"] = block_count + 1
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return {
                "decision": "continue",
                "reason": (
                    "Micro-Mutation Verification Required: Subagent handoff detected ('handoff.md'). "
                    "Subagent handoffs and milestone completion require verified diff-aware micro-mutation testing "
                    "('agyis test --mutation') on modified code before completing handoff."
                ),
            }
        return _trip_handoff_deadlock()

    return None


def evaluate_stop(
    conv_id: str = "default",
    state_dir: Path | None = None,
    cwd: Path | str | None = None,
    turn_id: str | None = None,
    brain_dir: Path | str | None = None,
    payload: Optional[dict] = None,
    artifact_dir: Path | str | None = None,
) -> dict:
    """
    Evaluates whether an agent may stop.
    Phase-aware cleanroom fence logic (ADR-022, ADR-028, RFC-051):
    1. Reconciles background tasks via sync_background_tasks().
    2. If neither code_dirty nor spec_dirty: allows stop.
    3. If turn_mutated is False: allows stop (unblocking conversational & read-only turns).
    4. If code_dirty is True and background test is in progress: waits for reactive wakeup.
    5. Pure spec_dirty: requires verified manifest.json or trips anti-deadlock.
    6. code_dirty: requires recognized project test suite pass or trips anti-deadlock.
    """
    if _should_bypass_stop(payload):
        return {"decision": "allow"}

    sync_background_tasks(conv_id=conv_id, state_dir=state_dir, cwd=cwd, brain_dir=brain_dir, payload=payload)
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    effective_cwd = cwd if cwd is not None else (state.get("cwd") or Path.cwd())
    eff_ad = resolve_artifact_dir(payload, artifact_dir=artifact_dir, brain_dir=brain_dir)

    is_orchestrator, is_planner = _is_orchestrator_stop_caller(conv_id, payload, state_dir, brain_dir, effective_cwd)
    if is_orchestrator:
        if not is_planner or _has_dispatched_subagents(effective_cwd, payload, conv_id=conv_id, brain_dir=brain_dir):
            return _evaluate_orchestrator_stop(state, effective_cwd, conv_id, state_dir, brain_dir, payload)

    code_dirty = _sync_turn_and_truth_anchor(
        state, conv_id, state_dir, brain_dir, effective_cwd, turn_id, payload, artifact_dir=eff_ad
    )
    spec_dirty = bool(state.get("spec_dirty", False))
    turn_mutated = bool(state.get("turn_mutated", False))
    verified_tier = state.get("verified_tier")

    session_has_code = any(
        (is_code_file(f) or f == "<shell-mutation>")
        and not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=eff_ad)
        for f in state.get("session_modified_files", [])
    ) or code_dirty

    for gate_res in (
        _evaluate_commit_gate(state, effective_cwd, verified_tier, session_has_code, payload, state_dir=state_dir),
        _evaluate_smell_gate(state, effective_cwd, conv_id, state_dir),
        _evaluate_handoff_gate(
            state, effective_cwd, verified_tier, session_has_code, conv_id, state_dir, payload, artifact_dir=eff_ad
        ),
    ):
        if gate_res is not None:
            return gate_res

    if not code_dirty and not spec_dirty:
        state["turn_mutated"] = False
        state["turn_modified_files"] = []
        state["handoff_modified"] = False
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return {"decision": "allow"}

    if not turn_mutated:
        state["turn_mutated"] = False
        state["turn_modified_files"] = []
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return {"decision": "allow"}

    return _evaluate_stop_dirty_gates(
        state, effective_cwd, conv_id, state_dir, code_dirty, spec_dirty, artifact_dir=eff_ad
    )
