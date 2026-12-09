# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PreToolUse & Stop Gate Evaluators for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Optional

from harness.discovery import detect_project_test_runner, get_git_modified_files
from harness.hooks.fence_classifiers import (
    CODE_MUTATION_TOOLS, DECLARATIVE_SPEC_EXTENSIONS,
    ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR, TIER_RANKS,
    check_has_mutable_code, is_cleanroom_contract_file, is_code_file,
    is_commit_or_pr_command, is_ephemeral_scratch_path, is_manifest_verified, is_test_file, normalize_role,
)
from harness.hooks.fence_dispatch import (
    _classify_dispatched_subagents,
    _emit_stop_deadlock_diagnostic,
    _evaluate_orchestrator_stop,
    _has_crosstalk_handoff,
    _has_dispatched_subagents,
    _resolve_isolated_native_dirs,
)
from harness.hooks.fence_state import clear_spec_dirty, get_brain_dir, load_repo_mutation_receipt, load_state, save_state
from harness.hooks.fence_tasks import _resolve_transcript_path, resolve_turn_id, sync_background_tasks
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import has_parent_conversation
from harness.hooks.wire_compat import emit_stderr_diagnostic, enqueue_pending_advisory
from harness.trajectory.health import (
    CONTEXT_WINDOW_TOKENS,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    extract_payload_context_window,
    get_scaled_step_horizon,
)
from harness.trajectory.sqlite_reader import read_db_trajectory_state, resolve_checkpoint_step_count
from harness.trajectory.transcript_reader import load_transcript_steps
from harness.utils.workspace import is_harness_workspace

_STOP_BYPASS_TERMINATION_REASONS: frozenset[str] = frozenset({
    "USER_CANCELED",
    "ERROR",
    "MAX_TOKEN_BUDGET_EXCEEDED",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "TERMINAL_CUSTOM_HOOK",
})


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
    Evaluates PreToolUse constraints including the Soft Checkpoint Horizon Advisory (Issue #109).
    When role is ROLE_DEEP_EXECUTION and checkpoint step_count >= SOFT_CHECKPOINT_STEP_ADVISORY (80):
    emits stderr diagnostics and queues a bounded PreInvocation nudge on code mutation tools
    without blocking execution or emitting phantom wire keys.
    Exempts non-executioner roles (flight_director, forensic_auditor).
    """
    effective_step = resolve_checkpoint_step_count(payload, conv_id=conv_id, explicit_step=step_count)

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
                msg = (
                    f"[CHECKPOINT HORIZON: {effective_step}/{horizon} STEPS] "
                    "Extended checkpoint window reached — verify diffs, update checkpoints, or compact when convenient."
                )
                emit_stderr_diagnostic(msg)
                enqueue_pending_advisory(conv_id, msg, state_dir=state_dir)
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
    cmd_lower = (cmd or "").strip().lower()
    is_git_commit = bool(re.search(r"\bgit\s+commit\b", cmd_lower))
    has_commit_all = bool(re.search(r"(?:^|\s)(?:-[a-z]*a[a-z]*|--all)\b", cmd_lower))
    is_push_or_pr = bool(re.search(r"\bgit\s+push\b|\bgh\s+pr\s+create\b", cmd_lower))

    if session_has_code is None:
        session_has_code = any(
            is_code_file(f) or f == "<shell-mutation>" for f in state.get("session_modified_files", [])
        ) or bool(state.get("code_dirty"))
    if not session_has_code and not (is_git_commit and not has_commit_all):
        return None
    eff_tier = verified_tier if verified_tier is not None else state.get("verified_tier")
    if session_has_code and TIER_RANKS.get(eff_tier or "", 0) < TIER_RANKS["pkg"]:
        return {
            "decision": "deny",
            "reason": (
                "Commit Verification Required: Git commit and PR creation require full package or workspace test suite "
                "('agyis test', 'agyis test --full', or 'pnpm test:full') before committing."
            ),
        }
    mutation_bypass = bool(os.environ.get("AGYIS_NO_MUTATION") == "1" or os.environ.get("PSL_FENCE_BYPASS") == "1")  # agyis: no-mutant bypass check
    if mutation_bypass:
        return None

    repo_root = Path(effective_cwd or Path.cwd())

    if is_git_commit and not has_commit_all:
        try:
            staged_names_proc = subprocess.run(
                ["git", "diff", "--cached", "--name-only"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=5,
            )
            has_staged_changes = staged_names_proc.returncode == 0 and bool(staged_names_proc.stdout.strip())
        except (subprocess.SubprocessError, OSError):
            has_staged_changes = False

        if has_staged_changes:
            try:
                from harness.mutation.probe_safety import extract_diff_mutation_candidates
                from harness.mutation.sampling import compute_mutable_diff_hashes

                staged_diff_proc = subprocess.run(
                    ["git", "diff", "--cached", "-U0"],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                staged_diff = staged_diff_proc.stdout if staged_diff_proc.returncode == 0 else ""
                staged_cands = extract_diff_mutation_candidates(staged_diff)
            except Exception as exc:
                sys.stderr.write(f"[AGYIS FENCE] Warning: Staged diff mutant scan failed: {exc}\n")
                staged_cands = []

            if not staged_cands:
                return None

            staged_diff_hash, staged_file_hashes = compute_mutable_diff_hashes(staged_cands)
            mutation_verified = bool(state.get("mutation_verified", False))
            state_receipt = state.get("mutation_receipt")
            repo_receipt = load_repo_mutation_receipt(repo_root, state_dir=state_dir)

            def _receipt_matches(rcpt: object) -> bool:
                if not isinstance(rcpt, dict) or not bool(rcpt.get("passed", True)):
                    return False
                rcpt_file_hashes = rcpt.get("file_hashes")
                return (rcpt.get("diff_hash") == staged_diff_hash) or (
                    bool(staged_file_hashes)
                    and isinstance(rcpt_file_hashes, dict)
                    and all(rcpt_file_hashes.get(k) == v for k, v in staged_file_hashes.items())
                )

            if _receipt_matches(repo_receipt):
                mutation_ok = True
            elif isinstance(state_receipt, dict):
                mutation_ok = mutation_verified and _receipt_matches(state_receipt)
            elif isinstance(repo_receipt, dict):
                mutation_ok = False
            else:
                mutation_ok = mutation_verified

            if not mutation_ok:
                return {
                    "decision": "deny",
                    "reason": (
                        "Commit Verification Required: Staged changes contain unverified mutable code. "
                        "Run 'agyis test --mutation --staged' before committing."
                    ),
                }
            return None

        if not session_has_code:
            return None

    if is_push_or_pr:
        has_mutables = check_has_mutable_code(state.get("session_modified_files", []), cwd=effective_cwd)
        if has_mutables and not state.get("mutation_verified", False):  # agyis: no-mutant default false check
            return {
                "decision": "deny",
                "reason": (
                    "Commit Verification Required: Git push and PR creation require verified diff-aware micro-mutation testing "
                    "('agyis test --mutation --branch main' or 'agyis test --mutation --staged') before pushing."
                ),
            }
        return None

    has_mutables = check_has_mutable_code(state.get("session_modified_files", []), cwd=effective_cwd)
    if not has_mutables:
        try:
            from harness.mutation.micro_probe import generate_mutants_for_diff
            if generate_mutants_for_diff(repo_root=repo_root):
                has_mutables = True
        except Exception as exc:
            sys.stderr.write(f"[AGYIS FENCE] Warning: Diff mutant scan failed: {exc}\n")
    if has_mutables and not state.get("mutation_verified", False):  # agyis: no-mutant default false check
        return {
            "decision": "deny",
            "reason": (
                "Commit Verification Required: Git commit and PR creation require verified diff-aware micro-mutation testing "
                "('agyis test --mutation') on modified code before committing (unverified mutants)."
            ),
        }
    return None


def _evaluate_commit_gate(
    state: dict,
    effective_cwd: Path | str,
    verified_tier: str | None,
    session_has_code: bool,
    payload: Optional[dict],
) -> Optional[dict]:
    """Evaluates commit verification gate when explicitly requested in payload."""
    return evaluate_commit_gate(
        state=state,
        effective_cwd=effective_cwd,
        verified_tier=verified_tier,
        session_has_code=session_has_code,
        payload=payload,
    )


def _evaluate_smell_gate(
    state: dict,
    effective_cwd: Path | str,
    conv_id: str,
    state_dir: Path | None,
) -> Optional[dict]:
    """Evaluates Turn-Level Static AST Test Smell Linting Fence."""
    if os.environ.get("AGYIS_ANTI_SYNTHETIC_BYPASS") == "1" or os.environ.get("PSL_FENCE_BYPASS") == "1":  # agyis: no-mutant bypass check
        return None
    candidate_files = list(dict.fromkeys(state.get("turn_modified_files", []) + state.get("last_modified_files", [])))
    test_files = [f for f in candidate_files if is_test_file(f)]
    if not test_files:
        return None

    from harness.doctor.test_smells import audit_file_smells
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
) -> Optional[dict]:
    """Evaluates subagent handoff / milestone verification and micro-mutation gates."""
    is_handoff_gate = bool(state.get("handoff_modified", False))
    if payload and (payload.get("gate_type") in ("handoff", "milestone") or payload.get("action") == "evaluate_handoff"):
        is_handoff_gate = True
    if os.environ.get("PSL_COMPLETION_FENCE_GATE", "").lower() in ("handoff", "milestone"):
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

    if TIER_RANKS.get(verified_tier or "", 0) < TIER_RANKS["affected"]:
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

    mutation_bypass = bool(os.environ.get("AGYIS_NO_MUTATION") == "1" or os.environ.get("PSL_FENCE_BYPASS") == "1")  # agyis: no-mutant bypass check
    has_mutables = check_has_mutable_code(state.get("session_modified_files", []), cwd=effective_cwd)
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
    if os.environ.get("PSL_COMPLETION_FENCE_DISABLED", "").lower() in ("1", "true", "yes"):
        return {"decision": "allow"}

    if payload:
        if payload.get("continuationActive"):
            return {"decision": "allow"}
        term_reason = str(payload.get("terminationReason") or payload.get("termination_reason") or "").strip().upper()
        err_val = payload.get("error")
        has_err = bool(err_val) and (not isinstance(err_val, str) or bool(err_val.strip()))
        if term_reason in _STOP_BYPASS_TERMINATION_REASONS or has_err:
            return {"decision": "allow"}

    sync_background_tasks(conv_id=conv_id, state_dir=state_dir, cwd=cwd, brain_dir=brain_dir, payload=payload)
    state = load_state(conv_id=conv_id, state_dir=state_dir)
    effective_cwd = cwd if cwd is not None else (state.get("cwd") or Path.cwd())

    eff_brain_parent = (
        Path(brain_dir).parent
        if (brain_dir is not None and Path(brain_dir).name == conv_id)
        else (Path(brain_dir) if brain_dir is not None else None)
    )
    resolved_role, exact_agent = resolve_hook_role_and_agent(
        payload,
        conv_id=conv_id,
        state_dir=state_dir,
        brain_dir=eff_brain_parent,
    )
    raw_role = (
        (payload.get("agent_role") if payload else "")
        or (payload.get("agentRole") if payload else "")
        or (payload.get("role") if payload else "")
        or os.environ.get("AGYIS_ROLE", "")
        or os.environ.get("PSL_AGENT_ROLE", "")
    ).strip().lower()
    eff_role_token = (exact_agent or resolved_role or raw_role or "").strip().lower()
    is_planner = "planner" in eff_role_token or "planner" in raw_role
    orch_tokens = ("cockpit", "orchestrator", "flight_director", "sentinel", "coordinator", "main", "main_agent")
    has_explicit_orch_raw = any(r in raw_role for r in orch_tokens)
    is_child = has_parent_conversation(payload or {}, conv_id, brain_dir=eff_brain_parent)
    if not is_child:
        t_path = _resolve_transcript_path(conv_id, payload=payload, brain_dir=brain_dir, cwd=effective_cwd)
        if t_path is not None:
            t_steps, _, _ = load_transcript_steps(t_path)
            for st in t_steps[:5]:
                if (
                    isinstance(st, dict)
                    and str(st.get("type") or "").upper() == "SYSTEM_MESSAGE"
                    and str(st.get("source") or "").upper() == "SYSTEM"
                    and "[Message]" in str(st.get("content") or "")
                    and "sender=" in str(st.get("content") or "")
                ):
                    is_child = True
                    break

    is_orchestrator = (
        any(r in eff_role_token for r in orch_tokens)
        or (resolved_role in (ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR))
    ) and eff_role_token not in (
        "builder",
        "reviewer",
        "custodian",
        "auditor",
        "investigator",
        "agyis_builder",
        "agyis_reviewer",
        "agyis_custodian",
        "agyis_auditor",
        "agyis_investigator",
    )
    if is_child and not has_explicit_orch_raw:
        is_orchestrator = False

    if is_orchestrator:
        if not is_planner or _has_dispatched_subagents(effective_cwd, payload, conv_id=conv_id, brain_dir=brain_dir):
            return _evaluate_orchestrator_stop(state, effective_cwd, conv_id, state_dir, brain_dir, payload)

    effective_turn_id = resolve_turn_id(
        payload,
        conv_id=conv_id,
        brain_dir=brain_dir,
        cwd=effective_cwd,
        turn_id=turn_id,
    )
    if effective_turn_id is not None:
        current_turn = state.get("active_turn_id")
        if current_turn is not None and effective_turn_id != current_turn:
            state["active_turn_id"] = effective_turn_id
            state["turn_mutated"] = False
            state["turn_modified_files"] = []
            state["handoff_modified"] = False
            save_state(state, conv_id=conv_id, state_dir=state_dir)
        elif current_turn is None:
            state["active_turn_id"] = effective_turn_id
            save_state(state, conv_id=conv_id, state_dir=state_dir)

    code_dirty = state.get("code_dirty", False)
    spec_dirty = state.get("spec_dirty", False)
    turn_mutated = state.get("turn_mutated", False)
    verified_tier = state.get("verified_tier")

    # Truth Anchor: reconcile empty last_modified_files against git status
    if code_dirty:
        clean_mods = [
            f for f in state.get("last_modified_files", [])
            if not is_ephemeral_scratch_path(f, cwd=effective_cwd)
        ]
        state["last_modified_files"] = clean_mods
        if not clean_mods:
            git_mods = [
                f for f in get_git_modified_files(effective_cwd)
                if not is_ephemeral_scratch_path(f, cwd=effective_cwd)
            ]
            if not git_mods:
                state["code_dirty"] = False
                state["turn_mutated"] = False
                state["turn_modified_files"] = []
                state["block_count"] = 0
                save_state(state, conv_id=conv_id, state_dir=state_dir)
                code_dirty = False
            else:
                state["last_modified_files"] = git_mods
                save_state(state, conv_id=conv_id, state_dir=state_dir)

    session_has_code = any(
        is_code_file(f) or f == "<shell-mutation>" for f in state.get("session_modified_files", [])
    ) or bool(code_dirty)

    for gate_res in (
        _evaluate_commit_gate(state, effective_cwd, verified_tier, session_has_code, payload),
        _evaluate_smell_gate(state, effective_cwd, conv_id, state_dir),
        _evaluate_handoff_gate(state, effective_cwd, verified_tier, session_has_code, conv_id, state_dir, payload),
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

    pending_tests = state.get("pending_background_tests", {})
    if code_dirty and pending_tests:
        active_list = ", ".join(f"{t}: {info.get('command')}" for t, info in pending_tests.items())
        block_count = state.get("block_count", 0)
        if block_count < 2:
            state["block_count"] = block_count + 1
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return {
                "decision": "continue",
                "reason": (
                    f"Background Test In Progress: Waiting for test task(s) to finish: [{active_list}]. "
                    "Await reactive wakeup before stopping."
                ),
            }

    if not code_dirty and spec_dirty:
        if is_manifest_verified(effective_cwd):
            clear_spec_dirty(conv_id=conv_id, state_dir=state_dir)
            state["turn_mutated"] = False
            state["turn_modified_files"] = []
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            return {"decision": "allow"}

        block_count = state.get("block_count", 0)
        if block_count < 2:
            state["block_count"] = block_count + 1
            save_state(state, conv_id=conv_id, state_dir=state_dir)
            modified_files = [f for f in state.get("last_modified_files", []) if is_cleanroom_contract_file(f)]
            files_str = ", ".join(modified_files) if modified_files else "cleanroom contract files"
            return {
                "decision": "continue",
                "reason": (
                    f"Cleanroom Verification Required: Unverified cleanroom contract edits detected in: {files_str}. "
                    "Execute 'rea verify-reconstruction' or 'agyis verify --spec' before stopping."
                ),
            }
        state["turn_mutated"] = False
        state["turn_modified_files"] = []
        state["block_count"] = 0
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        return _emit_stop_deadlock_diagnostic(
            conv_id,
            "Anti-deadlock valve tripped after 2 verification blocks. Exiting despite unverified edits.",
            state_dir,
        )

    block_count = state.get("block_count", 0)
    if block_count < 2:
        state["block_count"] = block_count + 1
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        modified_files = [
            f for f in state.get("last_modified_files", [])
            if not is_ephemeral_scratch_path(f, cwd=effective_cwd)
        ]
        files_str = ", ".join(modified_files) if modified_files else "untracked code files"
        has_contract = any(is_cleanroom_contract_file(f) for f in modified_files)
        has_code = any(not is_cleanroom_contract_file(f) or (Path(f).suffix.lower() not in DECLARATIVE_SPEC_EXTENSIONS) for f in modified_files)
        category = "code and cleanroom contract edits" if (has_contract and has_code) else ("cleanroom contract edits" if has_contract else "code edits")

        if is_harness_workspace(effective_cwd):
            reason = (
                f"Verification Required: Unverified {category} detected in: {files_str}. "
                "Execute 'agyis test' (or 'python3 -m harness.cli test') before stopping."
            )
        else:
            detected_runner = detect_project_test_runner(effective_cwd)
            runner_str = detected_runner if detected_runner else "e.g. npm test, cargo test, pytest"
            reason = (
                f"Verification Required: Unverified {category} detected in: {files_str}. "
                f"Execute your project test suite ({runner_str}) before stopping."
            )
        return {"decision": "continue", "reason": reason}

    state["turn_mutated"] = False
    state["turn_modified_files"] = []
    state["block_count"] = 0
    save_state(state, conv_id=conv_id, state_dir=state_dir)
    return _emit_stop_deadlock_diagnostic(
        conv_id,
        "Anti-deadlock valve tripped after 2 verification blocks. Exiting despite unverified edits.",
        state_dir,
    )
