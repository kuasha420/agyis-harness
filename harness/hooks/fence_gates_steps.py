# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Focused Gate-Evaluation Step Helpers for Completion Fence Hook (ADR-022).

Extracted from `fence_gates.py` for modular complexity and AFF compliance:
- Staged/diff commit mutation gate helpers
- Stop bypass, orchestrator caller detection, turn/truth-anchor sync, and dirty stop gate evaluation
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import Optional

from harness.discovery import detect_project_test_runner, get_git_modified_files, is_git_repo
from harness.hooks.fence_classifiers import (
    DECLARATIVE_SPEC_EXTENSIONS,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_SWARM_ORCHESTRATOR,
    check_has_mutable_code,
    is_artifact_or_scratch_path,
    is_cleanroom_contract_file,
    is_code_file,
    is_manifest_verified,
    is_test_file,
    resolve_artifact_dir,
)
from harness.hooks.fence_dispatch import _emit_stop_deadlock_diagnostic
from harness.hooks.fence_state import clear_spec_dirty, load_repo_mutation_receipt, save_state
from harness.hooks.fence_tasks import _resolve_transcript_path, resolve_turn_id
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import has_parent_conversation
from harness.hooks.wire_compat import emit_stderr_diagnostic
from harness.trajectory.transcript_reader import load_transcript_steps
from harness.utils.git import find_git_root, run_git_stdout
from harness.utils.workspace import is_harness_workspace

_STOP_BYPASS_TERMINATION_REASONS: frozenset[str] = frozenset({
    "USER_CANCELED",
    "ERROR",
    "MAX_TOKEN_BUDGET_EXCEEDED",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "TERMINAL_CUSTOM_HOOK",
})

_ORCH_TOKENS = ("cockpit", "orchestrator", "flight_director", "sentinel", "coordinator", "main", "main_agent")
_NON_ORCH_EXACT = frozenset({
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
})


_NON_ONBOARDED_MUTATION_SKIP_MSG = (
    "[AGYIS FENCE] Skipping micro-mutation gate: repository not onboarded with /onboard (.agyis/ absent)."
)
_DEV_PROFILE_MUTATION_SKIP_MSG = (
    "[AGYIS FENCE] Skipping micro-mutation gate: profile is not enabled in verification.mutation_enabled_profiles."
)
_LOW_RISK_MUTATION_SKIP_MSG = (
    "[AGYIS FENCE] Skipping micro-mutation gate: no modified files match verification.mutation_risk_paths."
)


def _matches_risk_paths(files: list[str], risk_paths: tuple[str, ...]) -> list[str]:
    """Returns files matching any normalized POSIX segment in mutation_risk_paths."""
    if not files or not risk_paths:
        return []
    normalized_risks = [
        str(rp).replace("\\", "/").strip("/").lower()
        for rp in risk_paths
        if str(rp).strip("/ ")
    ]
    if not normalized_risks:
        return []
    matched: list[str] = []
    for raw_file in files:
        if raw_file == "<shell-mutation>":
            matched.append(raw_file)
            continue
        norm = str(raw_file).replace("\\", "/").lower()
        segments = [seg for seg in norm.split("/") if seg]
        if any(
            (rp in segments) if "/" not in rp else (f"/{rp}/" in f"/{norm}/" or norm.endswith(f"/{rp}") or norm == rp)
            for rp in normalized_risks
        ):
            matched.append(raw_file)
    return matched


def _is_force_mutation_gate() -> bool:
    """Returns True when AGYIS_FORCE_MUTATION_GATE is explicitly enabled."""
    return os.environ.get("AGYIS_FORCE_MUTATION_GATE", "").strip().lower() in ("1", "true", "yes")


def _resolve_gate_profile(repo_root: Path):
    """Resolve (effective_profile, policy) using Policy v3 with env override support."""
    from harness.mutation.probe_safety import iter_repo_onboarding_roots
    from harness.policy.loader import load_policy_safe, resolve_effective_profile

    policy_root = Path(repo_root)
    for base in iter_repo_onboarding_roots(policy_root):
        if (base / ".agyis").is_dir() or is_harness_workspace(base):
            policy_root = base
            break
    policy = load_policy_safe(workspace_root=policy_root)
    if (
        os.environ.get("AGYIS_STRICT_PROFILE", "").strip().lower() in ("1", "true", "yes")
        or _is_force_mutation_gate()
    ):
        return "strict", policy
    if not is_repo_onboarded_for_mutation(repo_root):
        return "external", policy
    profile = resolve_effective_profile(policy_root, policy)
    if profile == "external" and is_harness_workspace(policy_root):
        return policy.verification.profile, policy
    return profile, policy


def is_repo_onboarded_for_mutation(repo_root: Path) -> bool:
    """Returns True when repo_root, an intermediate ancestor, git root, or linked-worktree primary root is onboarded."""
    if _is_force_mutation_gate():
        return True

    from harness.mutation.probe_safety import iter_repo_onboarding_roots

    for base in iter_repo_onboarding_roots(Path(repo_root)):
        if is_harness_workspace(base):
            return True
        agyis_dir = base / ".agyis"
        try:
            if (
                (agyis_dir / "config.json").is_file()
                or (agyis_dir / "test_manifest.json").is_file()
                or (agyis_dir / "policy.toml").is_file()
            ):
                return True
        except OSError:
            continue
    return False


def _receipt_matches_staged(rcpt: object, staged_diff_hash: str, staged_file_hashes: dict) -> bool:
    """Returns True when a mutation receipt matches the staged diff or file hashes."""
    if not isinstance(rcpt, dict) or not bool(rcpt.get("passed", True)):
        return False
    rcpt_file_hashes = rcpt.get("file_hashes")
    return (rcpt.get("diff_hash") == staged_diff_hash) or (
        bool(staged_file_hashes)
        and isinstance(rcpt_file_hashes, dict)
        and all(rcpt_file_hashes.get(k) == v for k, v in staged_file_hashes.items())
    )


def is_merge_in_progress(repo_root: Path) -> bool:
    """Returns True when a git merge commit is in progress (.git/MERGE_HEAD exists)."""
    if (repo_root / ".git" / "MERGE_HEAD").is_file():
        return True
    git_path = run_git_stdout(["rev-parse", "--git-path", "MERGE_HEAD"], cwd=repo_root)
    if git_path:
        cand = Path(git_path)
        if not cand.is_absolute():
            cand = repo_root / cand
        return cand.is_file()
    return False


def _check_staged_commit_mutation(
    repo_root: Path,
    state: dict,
    state_dir: Path | None,
) -> tuple[bool, Optional[dict]]:
    """Checks staged git diff candidates against repo/state mutation receipts and Policy v3 profiles."""
    profile, policy = _resolve_gate_profile(repo_root)
    if profile == "external":
        emit_stderr_diagnostic(_NON_ONBOARDED_MUTATION_SKIP_MSG)
        return True, None
    if profile not in policy.verification.mutation_enabled_profiles:
        emit_stderr_diagnostic(_DEV_PROFILE_MUTATION_SKIP_MSG)
        return True, None

    if is_merge_in_progress(repo_root):
        return True, None

    staged_files: list[str] = []
    try:
        staged_names_proc = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if staged_names_proc.returncode == 0:
            staged_files = [f.strip() for f in staged_names_proc.stdout.splitlines() if f.strip()]
        has_staged_changes = bool(staged_files)
    except (subprocess.SubprocessError, OSError):
        has_staged_changes = False

    if not has_staged_changes:
        return False, None

    staged_code_files = [f for f in staged_files if is_code_file(f) and not is_test_file(f)]
    if not staged_code_files:
        return True, None

    if not _is_force_mutation_gate() and not _matches_risk_paths(staged_code_files, policy.verification.mutation_risk_paths):
        emit_stderr_diagnostic(_LOW_RISK_MUTATION_SKIP_MSG)
        return True, None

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
        return True, None

    staged_diff_hash, staged_file_hashes = compute_mutable_diff_hashes(staged_cands)
    mutation_verified = bool(state.get("mutation_verified", False))
    state_receipt = state.get("mutation_receipt")
    repo_receipt = load_repo_mutation_receipt(repo_root, state_dir=state_dir)

    if _receipt_matches_staged(repo_receipt, staged_diff_hash, staged_file_hashes):
        mutation_ok = True
    elif isinstance(state_receipt, dict):
        mutation_ok = mutation_verified and _receipt_matches_staged(state_receipt, staged_diff_hash, staged_file_hashes)
    elif isinstance(repo_receipt, dict):
        mutation_ok = False
    else:
        mutation_ok = mutation_verified

    if not mutation_ok:
        return True, {
            "decision": "deny",
            "reason": (
                "Commit Verification Required: Staged changes contain unverified mutable code. "
                "Run 'agyis test --mutation --staged' before committing."
            ),
        }
    return True, None


def _check_diff_or_push_mutation(
    state: dict,
    effective_cwd: Path | str | None,
    repo_root: Path,
    is_push_or_pr: bool,
    artifact_dir: Path | str | None = None,
) -> Optional[dict]:
    """Checks diff-aware micro-mutation verification for push/PR or non-staged commits."""
    profile, policy = _resolve_gate_profile(repo_root)
    if profile == "external":
        emit_stderr_diagnostic(_NON_ONBOARDED_MUTATION_SKIP_MSG)
        return None
    if profile not in policy.verification.mutation_enabled_profiles:
        emit_stderr_diagnostic(_DEV_PROFILE_MUTATION_SKIP_MSG)
        return None

    modified_code_files = [
        f for f in state.get("session_modified_files", [])
        if (is_code_file(f) or f == "<shell-mutation>")
        and not is_test_file(f)
        and not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=artifact_dir)
    ]
    if (
        not _is_force_mutation_gate()
        and modified_code_files
        and not _matches_risk_paths(modified_code_files, policy.verification.mutation_risk_paths)
    ):
        emit_stderr_diagnostic(_LOW_RISK_MUTATION_SKIP_MSG)
        return None

    if is_push_or_pr:
        has_mutables = check_has_mutable_code(
            state.get("session_modified_files", []), cwd=effective_cwd, artifact_dir=artifact_dir
        )
        if has_mutables and not state.get("mutation_verified", False):  # agyis: no-mutant default false check
            return {
                "decision": "deny",
                "reason": (
                    "Commit Verification Required: Git push and PR creation require verified diff-aware micro-mutation testing "
                    "('agyis test --mutation --branch main' or 'agyis test --mutation --staged') before pushing."
                ),
            }
        return None

    has_mutables = check_has_mutable_code(
        state.get("session_modified_files", []), cwd=effective_cwd, artifact_dir=artifact_dir
    )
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


def _should_bypass_stop(payload: Optional[dict]) -> bool:
    """Returns True when env disable flag or terminal/continuation payload bypasses stop gating."""
    if os.environ.get("AGYIS_COMPLETION_FENCE_DISABLED", "").lower() in ("1", "true", "yes"):
        return True
    if not payload:
        return False
    if payload.get("continuationActive"):
        return True
    term_reason = str(payload.get("terminationReason") or payload.get("termination_reason") or "").strip().upper()
    err_val = payload.get("error")
    has_err = bool(err_val) and (not isinstance(err_val, str) or bool(err_val.strip()))
    return term_reason in _STOP_BYPASS_TERMINATION_REASONS or has_err


def _is_orchestrator_stop_caller(
    conv_id: str,
    payload: Optional[dict],
    state_dir: Path | None,
    brain_dir: Path | str | None,
    effective_cwd: Path | str | None,
) -> tuple[bool, bool]:
    """Determines (is_orchestrator, is_planner) for the calling conversation."""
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
    ).strip().lower()
    eff_role_token = (exact_agent or resolved_role or raw_role or "").strip().lower()
    is_planner = "planner" in eff_role_token or "planner" in raw_role
    has_explicit_orch_raw = any(r in raw_role for r in _ORCH_TOKENS)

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
        any(r in eff_role_token for r in _ORCH_TOKENS)
        or (resolved_role in (ROLE_FLIGHT_DIRECTOR, ROLE_SWARM_ORCHESTRATOR))
    ) and eff_role_token not in _NON_ORCH_EXACT
    if is_child and not has_explicit_orch_raw:
        is_orchestrator = False
    return is_orchestrator, is_planner


def _sync_turn_and_truth_anchor(
    state: dict,
    conv_id: str,
    state_dir: Path | None,
    brain_dir: Path | str | None,
    effective_cwd: Path | str | None,
    turn_id: str | None,
    payload: Optional[dict],
    artifact_dir: Path | str | None = None,
) -> bool:
    """Updates active_turn_id and reconciles empty last_modified_files against git status."""
    effective_turn_id = resolve_turn_id(
        payload, conv_id=conv_id, brain_dir=brain_dir, cwd=effective_cwd, turn_id=turn_id,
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

    eff_ad = resolve_artifact_dir(payload, artifact_dir=artifact_dir, brain_dir=brain_dir)
    code_dirty = bool(state.get("code_dirty", False))
    if code_dirty:
        clean_mods = [
            f for f in state.get("last_modified_files", [])
            if not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=eff_ad)
        ]
        state["last_modified_files"] = clean_mods
        if not clean_mods:
            git_mods = [
                f for f in get_git_modified_files(effective_cwd)
                if not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=eff_ad)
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
    return code_dirty


def _is_recognized_code_project(
    effective_cwd: Path | str | None,
    modified_files: list[str],
) -> bool:
    """
    Returns True when effective_cwd represents a recognized software project whose
    code edits warrant test-runner verification, False for $HOME, /, ~/.gemini,
    or non-project directories lacking manifests and relevant git repo files.
    """
    if not effective_cwd:
        return False
    try:
        cwd_path = Path(effective_cwd).expanduser().resolve()
    except (ValueError, OSError):
        return False
    if not cwd_path.is_dir():
        return False

    if is_harness_workspace(cwd_path):
        return True
    if detect_project_test_runner(cwd_path) is not None:
        return True

    try:
        home_resolved = Path.home().resolve()
    except (ValueError, OSError):
        home_resolved = None

    if cwd_path == cwd_path.parent:
        return False
    if home_resolved is not None and (
        cwd_path == home_resolved or cwd_path.is_relative_to(home_resolved / ".gemini")
    ):
        return False

    git_root = find_git_root(cwd_path)
    if git_root is not None and (
        git_root == git_root.parent or (home_resolved is not None and git_root == home_resolved)
    ):
        return False

    in_git = bool(git_root is not None or is_git_repo(cwd_path))
    if not in_git:
        return False

    repo_base = git_root if git_root is not None else cwd_path
    for f in modified_files:
        if not f:
            continue
        if f == "<shell-mutation>":
            return True
        try:
            p = Path(f).expanduser()
            target = p.resolve() if p.is_absolute() else (cwd_path / p).resolve()
            if target.is_relative_to(repo_base):
                return True
        except (ValueError, OSError):
            continue
    return False


def _evaluate_stop_dirty_gates(
    state: dict,
    effective_cwd: Path | str | None,
    conv_id: str,
    state_dir: Path | None,
    code_dirty: bool,
    spec_dirty: bool,
    artifact_dir: Path | str | None = None,
) -> dict:
    """Evaluates background-test wait, pure spec_dirty, and code_dirty stop blocks."""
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

    modified_files = [
        f for f in state.get("last_modified_files", [])
        if not is_artifact_or_scratch_path(f, cwd=effective_cwd, artifact_dir=artifact_dir)
    ]
    if (
        not spec_dirty
        and not any(is_cleanroom_contract_file(f) for f in modified_files)
        and not _is_recognized_code_project(effective_cwd, modified_files)
    ):
        state["code_dirty"] = False
        state["turn_mutated"] = False
        state["turn_modified_files"] = []
        state["last_modified_files"] = []
        state["block_count"] = 0
        save_state(state, conv_id=conv_id, state_dir=state_dir)
        msg = "[AGYIS FENCE] Non-project CWD without test runner; allowing stop cleanly."
        emit_stderr_diagnostic(msg)
        return {"decision": "allow"}

    block_count = state.get("block_count", 0)
    if block_count < 2:
        state["block_count"] = block_count + 1
        save_state(state, conv_id=conv_id, state_dir=state_dir)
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
