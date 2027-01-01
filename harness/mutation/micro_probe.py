# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Diff-Aware In-Harness Micro-Mutator Engine (ADR-014, ADR-015, Epic #51 Phase 3.1).

Architectural Invariants Enforced:
1. Diff-Targeted: Only mutate uncommitted working tree lines in git diff HEAD.
2. Arid-Line Suppression: Skip imports, type annotations, comments, docstrings, logs.
3. 5-6 Mutation Operators: Condition invert, logic swap, boundary shift, return stub, void delete.
4. Diversity Sampling: Cap at 5-6 mutants per modified function.
5. Affected Test Execution: Strictly execute Tier 1A affected tests via harness.discovery (shell=False).
6. Baseline Verification: Confirm unmutated tests pass before counting mutant failures as killed.
7. Inline Pragma: Support '# agyis: no-mutant <reason>' for verified equivalent mutants.
8. Crash Safety: Locked in-memory backups, try...finally restoration, atexit, and lock-free signal traps.
"""

from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from harness.discovery import (
    ResolvedTests,
    inject_non_interactive_guards,
    resolve_affected_tests,
)
from harness.discovery_py_imports import find_python_tests_importing_modules
from harness.discovery_subpkg import is_excluded_from_mutation, resolve_python_test_cmd
from harness.mutation.micro_probe_steps import (
    JS_ASSET_EXTENSIONS,
    JS_TS_TEST_EXTENSIONS,
    apply_sampling_and_dry_run,
    collect_co_modified_py_tests,
    extract_diff_and_scope,
    filter_candidates_by_files,
    find_python_tests_referencing_asset,
    plan_all_mutants,
    validate_mutation_config,
)
from harness.mutation.sampling import (
    compute_mutable_diff_hashes,
    stratified_sample_mutants,
    summarize_mutants_by_file,
)
from harness.mutation.probe_diff import (
    FunctionMutationCollector,
    Mutant,
    MutationReport,
    _compute_unified_diff,
    _replace_source_segment,
    detect_ecosystem_tools,
    generate_mutants_for_diff,
    generate_mutants_for_file,
    generate_mutants_for_function,
    run_micro_mutation_probe,
)
from harness.mutation.probe_safety import filter_risk_path_files, should_trigger_mutation
from harness.mutation.probe_operators import (
    ACTIVE_BACKUPS,
    CANONICAL_OPERATORS,
    MUTATABLE_EXTENSIONS,
    PRAGMA_PATTERN,
    TYPE_ANNOTATION_ONLY,
    FunctionMutant,
    MutationCandidate,
    MutationConfig,
    MutationResult,
    PythonAstMutator,
    SurvivingMutant,
    _SAFETY_HANDLERS_INSTALLED,
    _SAFETY_LOCK,
    _install_safety_handlers,
    _restore_all_backups,
    _sig_handler,
    apply_operator,
    check_baseline_cached,
    check_baseline_timed,
    clear_backup,
    extract_diff_mutation_candidates,
    generate_function_mutants,
    has_no_mutant_pragma,
    inject_mutation_failfast,
    is_ambient_declaration_file,
    is_arid_line,
    is_generated_build_artifact,
    is_merge_in_progress,
    is_test_file,
    mutate_python_source,
    mutate_token_source,
    parse_diff_lines,
    register_backup,
    resolve_exec_cwd,
    resolve_mutation_timeouts,
    resolve_repo_target,
    run_targeted_test_cmd,
)

_RUNNER_ERROR_EXIT_CODES = frozenset({126, 127})
SLOW_BASELINE_THRESHOLD_SEC: float = 10.0

__all__ = [
    "ACTIVE_BACKUPS",
    "CANONICAL_OPERATORS",
    "FunctionMutant",
    "FunctionMutationCollector",
    "MUTATABLE_EXTENSIONS",
    "Mutant",
    "MutationCandidate",
    "MutationConfig",
    "MutationResult",
    "PRAGMA_PATTERN",
    "PythonAstMutator",
    "SLOW_BASELINE_THRESHOLD_SEC",
    "SurvivingMutant",
    "TYPE_ANNOTATION_ONLY",
    "_SAFETY_HANDLERS_INSTALLED",
    "_SAFETY_LOCK",
    "_compute_unified_diff",
    "_install_safety_handlers",
    "_replace_source_segment",
    "_restore_all_backups",
    "_sig_handler",
    "apply_operator",
    "clear_backup",
    "detect_ecosystem_tools",
    "extract_diff_mutation_candidates",
    "filter_risk_path_files",
    "generate_function_mutants",
    "generate_mutants_for_diff",
    "generate_mutants_for_file",
    "generate_mutants_for_function",
    "has_no_mutant_pragma",
    "is_ambient_declaration_file",
    "is_arid_line",
    "is_generated_build_artifact",
    "is_merge_in_progress",
    "is_test_file",
    "mutate_python_source",
    "mutate_token_source",
    "parse_diff_lines",
    "register_backup",
    "run_micro_mutation",
    "run_micro_mutation_probe",
    "should_trigger_mutation",
]


def _normalize_scoped_files(repo_root: Path, files: Optional[List[str]]) -> List[str]:
    """Normalize --files entries to repo-relative POSIX paths when inside repo_root."""
    if not files:
        return []
    normalized: List[str] = []
    for raw in files:
        p = Path(raw)
        if p.is_absolute():
            try:
                normalized.append(p.resolve().relative_to(repo_root).as_posix())
                continue
            except ValueError:
                pass
        normalized.append(str(raw).replace("\\", "/"))
    return normalized


def _run_git_diff(repo_root: Path, args: List[str], verbose: bool) -> Tuple[int, str]:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=10,
        )
        return res.returncode, (res.stdout if res.returncode == 0 else "")
    except (subprocess.SubprocessError, OSError) as exc:
        if verbose:
            sys.stderr.write(f"[!] git {' '.join(args)} failed in {repo_root}: {exc}\n")
        return 1, ""


def _resolve_scope_and_diff(
    repo_root: Path,
    cfg: MutationConfig,
    normalized_files: List[str],
) -> Tuple[str, str, Optional[str]]:
    """Resolve mutation diff scope and extract unified diff text."""
    if cfg.staged and cfg.branch:
        return "staged", "", "--staged and --branch cannot be combined"

    path_args = ["--", *normalized_files] if normalized_files else []
    if cfg.staged:
        scope = "staged"
    elif cfg.branch:
        scope = "branch"
    elif cfg.working_tree:
        scope = "working_tree"
    else:
        rc, staged_names = _run_git_diff(repo_root, ["diff", "--cached", "--name-only"], cfg.verbose)
        scope = "staged" if (rc == 0 and staged_names.strip()) else "working_tree"

    if scope == "staged":
        _, diff_text = _run_git_diff(repo_root, ["diff", "--cached", "-U0", *path_args], cfg.verbose)
        return scope, diff_text, None

    if scope == "branch":
        rc, mb_out = _run_git_diff(repo_root, ["merge-base", "HEAD", str(cfg.branch)], cfg.verbose)
        base = mb_out.strip() if (rc == 0 and mb_out.strip()) else str(cfg.branch)
        _, diff_text = _run_git_diff(repo_root, ["diff", "-U0", base, *path_args], cfg.verbose)
        return scope, diff_text, None

    rc, diff_text = _run_git_diff(repo_root, ["diff", "-U0", "HEAD", *path_args], cfg.verbose)
    if rc != 0:
        _, diff_text = _run_git_diff(repo_root, ["diff", "--cached", "-U0", *path_args], cfg.verbose)
    return scope, diff_text, None


def _reconcile_staged_candidate(
    cand: MutationCandidate,
    lines: List[str],
    staged_mode: bool,
) -> Optional[MutationCandidate]:
    """Verify candidate line matches disk; search +/-5 lines for unique match when staged."""
    idx = cand.line_number - 1
    target_stripped = cand.content.strip()
    if 0 <= idx < len(lines) and lines[idx].strip() == target_stripped:
        return cand
    if not staged_mode:
        return cand if (0 <= idx < len(lines)) else None

    matches: List[int] = []
    for delta in range(-5, 6):
        if delta == 0:
            continue
        j = idx + delta
        if 0 <= j < len(lines) and lines[j].strip() == target_stripped:
            matches.append(j)
    if len(matches) == 1:
        return MutationCandidate(
            file_path=cand.file_path,
            line_number=matches[0] + 1,
            content=cand.content,
        )
    return None


def _resolve_mutant_tests(
    repo_root: Path,
    rel_path: str,
    co_modified_py_tests: List[Path],
) -> ResolvedTests:
    """Resolves affected tests for a mutated file, falling back to Python test references."""
    resolved = resolve_affected_tests(
        repo_root=repo_root,
        modified_files=[rel_path],
        mode="diff",
    )
    is_fallback_or_empty = resolved.is_empty or getattr(resolved, "tier_name", None) == "fallback"
    if is_fallback_or_empty and co_modified_py_tests and rel_path.endswith((".py", ".pyi")):  # agyis: no-mutant optimization guard; co_matched is empty when co_modified_py_tests is empty or non-py
        co_matched = find_python_tests_importing_modules(
            repo_root, [rel_path], test_paths=co_modified_py_tests
        )
        if co_matched:
            quoted = " ".join(shlex.quote(t) for t in co_matched)
            return ResolvedTests(
                runner_cmd=resolve_python_test_cmd(repo_root, quoted),
                test_files=co_matched,
                source_files=[rel_path],
                tier=2,
                tier_name="structural",
                scope="diff",
            )
    if (
        is_fallback_or_empty
        and not getattr(resolved, "cwd", None)
        and not getattr(resolved, "package", None)
        and not any(t.endswith(JS_TS_TEST_EXTENSIONS) for t in getattr(resolved, "test_files", []))
        and Path(rel_path).suffix.lower() in JS_ASSET_EXTENSIONS
    ):
        js_matched = (
            find_python_tests_referencing_asset(repo_root, rel_path, test_paths=co_modified_py_tests)
            if co_modified_py_tests
            else []
        )
        if not js_matched:
            js_matched = find_python_tests_referencing_asset(repo_root, rel_path)
        if js_matched:
            quoted = " ".join(shlex.quote(t) for t in js_matched)
            return ResolvedTests(
                runner_cmd=resolve_python_test_cmd(repo_root, quoted),
                test_files=js_matched,
                source_files=[rel_path],
                tier=2,
                tier_name="structural",
                scope="diff",
            )
    return resolved


def _prepare_mutant_env(
    repo_root: Path,
    resolved: ResolvedTests,
) -> Tuple[Path, str, Dict[str, str]]:
    """Build execution cwd, guarded test command, and environment for a resolved test target."""
    exec_cwd = resolve_exec_cwd(repo_root, getattr(resolved, "cwd", None))
    clean_cmd, guarded_env = inject_non_interactive_guards(resolved.runner_cmd, cwd=exec_cwd)
    guarded_env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pypath = guarded_env.get("PYTHONPATH", "")
    if str(repo_root) not in existing_pypath:
        guarded_env["PYTHONPATH"] = f"{repo_root}:{existing_pypath}".rstrip(":")
    return exec_cwd, clean_cmd, guarded_env


def _apply_slow_suite_guardrail(
    selected_planned: List[Tuple[str, Path, str, FunctionMutant]],
    idx: int,
    already_executed: int,
    base_elapsed: float,
    repo_root: Path,
    cfg: MutationConfig,
    emit_progress: bool,
) -> Tuple[List[Tuple[str, Path, str, FunctionMutant]], bool]:
    """Emit slow-baseline notice and auto-scale unconfigured monolithic suites (>10s baseline)."""
    if base_elapsed <= SLOW_BASELINE_THRESHOLD_SEC:
        return selected_planned, False

    remaining_count = len(selected_planned) - idx
    est_sec = base_elapsed * remaining_count
    if emit_progress:
        sys.stderr.write(
            f"[AGYIS MUTATION] Slow baseline detected ({base_elapsed:.1f}s; estimated ~{est_sec:.0f}s "
            f"for {remaining_count} mutants).\n"
        )
        sys.stderr.flush()

    scaled_cap = max(1, min(3, int(180 // max(1.0, base_elapsed))))
    remaining_slots = max(0, scaled_cap - (already_executed + 1))
    if cfg.max_mutants_explicit or cfg.strict_cap or remaining_count <= (1 + remaining_slots):
        return selected_planned, False

    kept_tail = stratified_sample_mutants(selected_planned[idx + 1 :], remaining_slots)
    scaled_planned = list(selected_planned[: idx + 1]) + kept_tail
    if emit_progress:
        sys.stderr.write(
            f"[AGYIS MUTATION] Auto-scaled mutation cap from {already_executed + remaining_count} "
            f"to {already_executed + 1 + len(kept_tail)} mutants "
            f"(baseline {base_elapsed:.1f}s > {SLOW_BASELINE_THRESHOLD_SEC:.0f}s). "
            "Override with --max-mutants N or configure diff-scoped tests via /onboard.\n"
        )
        sys.stderr.flush()
    return scaled_planned, True


def _execute_single_mutant(
    rel_path: str,
    file_path: Path,
    original_content: str,
    pm: FunctionMutant,
    resolved: ResolvedTests,
    repo_root: Path,
    cfg: MutationConfig,
    baseline_cache: Dict[str, Tuple[bool, str, float]],
    errors: List[str],
    deadline: Optional[float] = None,
) -> Tuple[int, Optional[SurvivingMutant], bool, bool]:
    """Verifies baseline and executes a single mutant with locked backup restoration.

    Returns `(killed_inc, survived, should_break, budget_exhausted)`.
    """
    exec_cwd, clean_cmd, guarded_env = _prepare_mutant_env(repo_root, resolved)

    base_timeout, _ = resolve_mutation_timeouts(cfg.timeout_sec, cfg.baseline_timeout_sec)
    if deadline is not None:
        rem_base = deadline - time.monotonic()
        if rem_base <= 0:
            return 0, None, True, True
        base_timeout = min(base_timeout, rem_base)
    base_ok, base_err, base_elapsed = check_baseline_timed(
        baseline_cache, clean_cmd, guarded_env, exec_cwd, base_timeout
    )
    if not base_ok:
        errors.append(base_err)
        if cfg.verbose:
            sys.stderr.write(f"[!] {base_err}\n")
        return 0, None, bool(cfg.fail_fast), False

    _, mutant_timeout = resolve_mutation_timeouts(
        cfg.timeout_sec, cfg.baseline_timeout_sec, baseline_elapsed=base_elapsed
    )
    budget_clipped = False
    if deadline is not None:
        rem_mut = deadline - time.monotonic()
        if rem_mut <= 0:
            return 0, None, True, True
        if rem_mut < mutant_timeout:
            mutant_timeout = rem_mut
            budget_clipped = True
    killed_inc = 0
    survived: Optional[SurvivingMutant] = None
    should_break = False
    budget_exhausted = False

    register_backup(file_path, original_content)
    try:
        file_path.write_text(pm.mutated_code, encoding="utf-8")
        if cfg.verbose:
            sys.stderr.write(f"[*] Mutating {rel_path}:{pm.line_number} ({pm.operator})\n")
        try:
            mutant_cmd = inject_mutation_failfast(clean_cmd)
            proc = run_targeted_test_cmd(mutant_cmd, guarded_env, exec_cwd, timeout=mutant_timeout)
            if proc.returncode in _RUNNER_ERROR_EXIT_CODES:
                errors.append(f"Test runner error (exit {proc.returncode}) for {rel_path}:{pm.line_number}")
            elif proc.returncode != 0:
                killed_inc = 1
            else:
                survived = SurvivingMutant(
                    file_path=rel_path,
                    function_name=pm.function_name,
                    line_number=pm.line_number,
                    operator=pm.operator,
                    diff_snippet=pm.diff_snippet,
                    test_target=resolved.runner_cmd,
                )
                should_break = bool(cfg.fail_fast)
        except subprocess.TimeoutExpired:
            if budget_clipped:
                budget_exhausted = True
                should_break = True
            else:
                killed_inc = 1
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(f"Mutation test execution error for {rel_path}:{pm.line_number}: {exc}")
    finally:
        try:
            file_path.write_text(original_content, encoding="utf-8")
        finally:
            clear_backup(file_path)

    return killed_inc, survived, should_break, budget_exhausted


def _format_budget_reason(wallclock_budget: Optional[float], killed: int, total: int) -> str:
    return (
        f"Cumulative wallclock budget ({float(wallclock_budget or 0.0):g}s) reached; "
        f"returning sampled receipt ({killed}/{total} killed)."
    )


def _refresh_baseline_and_guardrail(
    selected_planned: List[Tuple[str, Path, str, FunctionMutant]],
    all_planned: List[Tuple[str, Path, str, FunctionMutant]],
    idx: int,
    total_mutants: int,
    resolved: ResolvedTests,
    repo_root: Path,
    cfg: MutationConfig,
    baseline_cache: Dict[str, Tuple[bool, str, float]],
    emit_progress: bool,
    deadline: Optional[float],
) -> Tuple[List[Tuple[str, Path, str, FunctionMutant]], bool, bool]:
    """Run baseline check on cache miss and apply slow-suite auto-scaling guardrail.

    Returns `(updated_selected_planned, did_autoscale, budget_exhausted)`.
    """
    exec_cwd, clean_cmd, guarded_env = _prepare_mutant_env(repo_root, resolved)
    cache_key = f"{exec_cwd.resolve()}\0{clean_cmd}"
    if cache_key in baseline_cache:
        return selected_planned, False, False

    base_timeout, _ = resolve_mutation_timeouts(cfg.timeout_sec, cfg.baseline_timeout_sec)
    if deadline is not None:
        rem = deadline - time.monotonic()
        if rem <= 0:
            return selected_planned, False, True
        base_timeout = min(base_timeout, rem)
    base_ok, _, base_elapsed = check_baseline_timed(
        baseline_cache, clean_cmd, guarded_env, exec_cwd, base_timeout
    )
    if not base_ok:
        return selected_planned, False, False

    updated, did_autoscale = _apply_slow_suite_guardrail(
        selected_planned, idx, total_mutants, base_elapsed, repo_root, cfg, emit_progress
    )
    return updated, did_autoscale, False


def run_micro_mutation(
    target_diff: Optional[str] = None,
    files: Optional[List[str]] = None,
    config: Optional[MutationConfig] = None,
) -> MutationResult:
    """
    Executes diff-aware in-harness micro-mutation testing against uncommitted diffs.
    Validates baseline test health, executes affected test suites with shell=False,
    and guarantees repo-contained locked backups with zero source corruption.
    """
    _install_safety_handlers()
    cfg = config or MutationConfig()
    cfg_err = validate_mutation_config(cfg)
    if cfg_err is not None:
        return cfg_err

    repo_root = (cfg.repo_root or Path.cwd()).resolve()
    allowed_ops = tuple(cfg.operators) if cfg.operators else CANONICAL_OPERATORS
    normalized_files = _normalize_scoped_files(repo_root, files)

    scope, diff_text, diff_err = extract_diff_and_scope(
        target_diff, repo_root, cfg, normalized_files, _resolve_scope_and_diff
    )
    if diff_err is not None:
        return diff_err

    if scope == "staged" and not files and not cfg.allow_merge and is_merge_in_progress(repo_root):
        note = "Merge commit in progress (MERGE_HEAD detected); skipping staged merge-commit mutation."
        if not (cfg.json_output or "--json" in sys.argv):
            sys.stderr.write(f"[*] {note}\n")
            sys.stderr.flush()
        return MutationResult(
            total_mutants=0,
            killed_mutants=0,
            survived_mutants=[],
            exit_code=0,
            scope=scope,
            scoped_files=sorted(normalized_files),
            dry_run=cfg.dry_run,
            skipped_reason=note,
        )

    if not diff_text.strip() and not files:
        return MutationResult(
            total_mutants=0,
            killed_mutants=0,
            survived_mutants=[],
            exit_code=0,
            scope=scope,
            scoped_files=sorted(normalized_files),
            dry_run=cfg.dry_run,
        )

    candidates = filter_candidates_by_files(
        extract_diff_mutation_candidates(diff_text), repo_root, files, normalized_files
    )
    scoped_files = sorted(normalized_files) if files else sorted({c.file_path.replace("\\", "/") for c in candidates})
    if not candidates:
        return MutationResult(
            total_mutants=0,
            killed_mutants=0,
            survived_mutants=[],
            exit_code=0,
            scope=scope,
            scoped_files=scoped_files,
            dry_run=cfg.dry_run,
        )

    diff_hash, file_hashes = compute_mutable_diff_hashes(candidates)
    co_modified_py_tests = collect_co_modified_py_tests(diff_text, repo_root)

    by_file: Dict[str, List[MutationCandidate]] = {}
    for c in candidates:
        by_file.setdefault(c.file_path, []).append(c)

    all_planned, suppressed_by_pragma = plan_all_mutants(
        by_file, repo_root, scope, allowed_ops, cfg, _reconcile_staged_candidate
    )
    selected_planned, mutants_by_file, selected_by_file, candidates_generated, sampled, early_result = (
        apply_sampling_and_dry_run(
            all_planned, cfg, scope, diff_hash, file_hashes, scoped_files, suppressed_by_pragma
        )
    )
    if early_result is not None:
        return early_result

    total_mutants = killed_mutants = 0
    survived_mutants: List[SurvivingMutant] = []
    baseline_cache: Dict[str, Tuple[bool, str, float]] = {}
    errors: List[str] = []
    emit_progress = not (cfg.json_output or "--json" in sys.argv)
    wallclock_budget = getattr(cfg, "wallclock_budget_sec", None)
    deadline: Optional[float] = (
        time.monotonic() + float(wallclock_budget)
        if wallclock_budget is not None and float(wallclock_budget) > 0
        else None
    )
    skipped_reason: Optional[str] = None
    idx = 0

    while idx < len(selected_planned):
        if deadline is not None and time.monotonic() >= deadline:
            sampled = True
            skipped_reason = _format_budget_reason(wallclock_budget, killed_mutants, total_mutants)
            if emit_progress:
                sys.stderr.write(f"[AGYIS MUTATION] {skipped_reason}\n")
                sys.stderr.flush()
            break

        rel_path, file_path, original_content, pm = selected_planned[idx]
        resolved = _resolve_mutant_tests(repo_root, rel_path, co_modified_py_tests)
        if resolved.is_empty:
            if is_ambient_declaration_file(rel_path) or is_excluded_from_mutation(repo_root, rel_path):
                idx += 1
                continue
            if emit_progress:
                sys.stderr.write(f"[{idx + 1}/{len(selected_planned)}] {rel_path}:{pm.line_number} ({pm.operator})\n")
                sys.stderr.flush()
            total_mutants += 1
            survived_mutants.append(SurvivingMutant(
                file_path=rel_path,
                function_name=pm.function_name,
                line_number=pm.line_number,
                operator=pm.operator,
                diff_snippet=pm.diff_snippet,
                test_target="<none>",
            ))
            idx += 1
            if cfg.fail_fast:
                break
            continue

        selected_planned, did_autoscale, base_budget_exhausted = _refresh_baseline_and_guardrail(
            selected_planned, all_planned, idx, total_mutants, resolved,
            repo_root, cfg, baseline_cache, emit_progress, deadline,
        )
        if base_budget_exhausted:
            sampled = True
            skipped_reason = _format_budget_reason(wallclock_budget, killed_mutants, total_mutants)
            if emit_progress:
                sys.stderr.write(f"[AGYIS MUTATION] {skipped_reason}\n")
                sys.stderr.flush()
            break
        if did_autoscale:
            sampled = True
            _, selected_by_file = summarize_mutants_by_file(all_planned, selected_planned)

        if emit_progress:
            sys.stderr.write(f"[{idx + 1}/{len(selected_planned)}] {rel_path}:{pm.line_number} ({pm.operator})\n")
            sys.stderr.flush()

        killed_inc, survived, should_break, budget_exhausted = _execute_single_mutant(
            rel_path, file_path, original_content, pm, resolved,
            repo_root, cfg, baseline_cache, errors, deadline=deadline,
        )
        if budget_exhausted:
            sampled = True
            skipped_reason = _format_budget_reason(wallclock_budget, killed_mutants, total_mutants)
            if emit_progress:
                sys.stderr.write(f"[AGYIS MUTATION] {skipped_reason}\n")
                sys.stderr.flush()
            break
        total_mutants += 1
        killed_mutants += killed_inc
        if survived is not None:
            survived_mutants.append(survived)
        idx += 1
        if should_break:
            break

    error_message = "; ".join(errors) if errors else None
    exit_code = 1 if (len(survived_mutants) > 0 or len(errors) > 0) else 0
    return MutationResult(
        total_mutants=total_mutants,
        killed_mutants=killed_mutants,
        survived_mutants=survived_mutants,
        exit_code=exit_code,
        suppressed_by_pragma=suppressed_by_pragma,
        error_message=error_message,
        candidates_generated=candidates_generated,
        sampled=sampled,
        scope=scope,
        diff_hash=diff_hash,
        file_hashes=file_hashes,
        mutants_by_file=mutants_by_file,
        selected_by_file=selected_by_file,
        scoped_files=scoped_files,
        dry_run=False,
        skipped_reason=skipped_reason,
    )
