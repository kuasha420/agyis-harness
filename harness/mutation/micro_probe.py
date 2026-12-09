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

import ast
import math
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Dict, List, Optional, Set, Tuple

from harness.discovery import (
    ResolvedTests,
    inject_non_interactive_guards,
    is_test_file_path,
    resolve_affected_tests,
)
from harness.discovery_py_imports import find_python_tests_importing_modules
from harness.discovery_subpkg import resolve_python_test_cmd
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
    is_arid_line,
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
    "generate_function_mutants",
    "generate_mutants_for_diff",
    "generate_mutants_for_file",
    "generate_mutants_for_function",
    "has_no_mutant_pragma",
    "is_arid_line",
    "is_test_file",
    "mutate_python_source",
    "mutate_token_source",
    "parse_diff_lines",
    "register_backup",
    "run_micro_mutation",
    "run_micro_mutation_probe",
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
    if cfg.timeout_sec is not None and (not math.isfinite(cfg.timeout_sec) or cfg.timeout_sec <= 0):
        return MutationResult(
            total_mutants=0,
            killed_mutants=0,
            exit_code=2,
            scope="working_tree",
            error_message="--timeout must be greater than 0",
        )
    if cfg.baseline_timeout_sec is not None and (
        not math.isfinite(cfg.baseline_timeout_sec) or cfg.baseline_timeout_sec <= 0
    ):
        return MutationResult(
            total_mutants=0,
            killed_mutants=0,
            exit_code=2,
            scope="working_tree",
            error_message="--timeout must be greater than 0",
        )
    repo_root = (cfg.repo_root or Path.cwd()).resolve()
    allowed_ops = tuple(cfg.operators) if cfg.operators else CANONICAL_OPERATORS
    normalized_files = _normalize_scoped_files(repo_root, files)

    # 1. Diff Extraction
    if target_diff is not None:
        if cfg.staged and cfg.branch:
            return MutationResult(
                total_mutants=0,
                killed_mutants=0,
                exit_code=2,
                scope="staged",
                error_message="--staged and --branch cannot be combined",
            )
        scope = "staged" if cfg.staged else ("branch" if cfg.branch else "working_tree")
        diff_text = target_diff
    else:
        scope, diff_text, scope_err = _resolve_scope_and_diff(repo_root, cfg, normalized_files)
        if scope_err is not None:
            return MutationResult(
                total_mutants=0,
                killed_mutants=0,
                exit_code=2,
                scope=scope,
                error_message=scope_err,
            )

    # 2. Fast Path: Clean working tree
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

    # 3. Candidate Discovery
    candidates = extract_diff_mutation_candidates(diff_text)
    if files:
        file_set = (
            {str(Path(f).resolve()) for f in files}
            | {str(f) for f in files}
            | set(normalized_files)
        )
        candidates = [
            c for c in candidates
            if str((repo_root / c.file_path).resolve()) in file_set
            or c.file_path in file_set
            or c.file_path.replace("\\", "/") in file_set
        ]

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

    co_modified_py_tests: List[Path] = []
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            cand_rel = raw_line[6:].strip()
            if cand_rel.endswith(".py") and is_test_file_path(cand_rel):  # agyis: no-mutant equivalent filter; find_python_tests_importing_modules only scans test_*.py
                cand_abs = repo_root / cand_rel
                if cand_abs.is_file() and cand_abs not in co_modified_py_tests:  # agyis: no-mutant equivalent dedup guard; find_python_tests_importing_modules deduplicates paths
                    co_modified_py_tests.append(cand_abs)

    # 4. Group by file
    by_file: Dict[str, List[MutationCandidate]] = {}
    for c in candidates:
        by_file.setdefault(c.file_path, []).append(c)

    total_mutants = 0
    killed_mutants = 0
    survived_mutants: List[SurvivingMutant] = []
    suppressed_by_pragma = 0

    # 5. Plan mutants across repo-contained candidate files
    all_planned: List[Tuple[str, Path, str, FunctionMutant]] = []

    for rel_path, file_candidates in by_file.items():
        file_path = resolve_repo_target(repo_root, rel_path)
        if file_path is None:
            if cfg.verbose:
                sys.stderr.write(f"[!] Skipping out-of-repo or symlinked target: {rel_path}\n")
            continue

        try:
            original_content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            if cfg.verbose:
                sys.stderr.write(f"[!] Could not read {file_path}: {exc}\n")
            continue

        lines = original_content.splitlines()

        # Check line-level escape pragmas (same line or preceding line) & partial-staging drift
        active_candidates: List[MutationCandidate] = []
        for raw_cand in file_candidates:
            cand = _reconcile_staged_candidate(raw_cand, lines, staged_mode=(scope == "staged"))
            if cand is None:
                continue
            line_idx = cand.line_number - 1
            line_text = lines[line_idx]

            if has_no_mutant_pragma(line_text):
                suppressed_by_pragma += 1
                continue
            if line_idx > 0 and has_no_mutant_pragma(lines[line_idx - 1]):
                suppressed_by_pragma += 1
                continue
            active_candidates.append(cand)

        if not active_candidates:
            continue

        is_python = rel_path.endswith(".py")
        if is_python:
            target_lines = {c.line_number for c in active_candidates}
            try:
                tree = ast.parse(original_content)
                func_map: Dict[int, str] = {}
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        start_l = node.lineno
                        end_l = getattr(node, "end_lineno", start_l + len(node.body))
                        for ln in range(start_l, end_l + 1):
                            if ln in target_lines:
                                func_map[ln] = node.name

                cands_by_func: Dict[str, List[Tuple[int, str]]] = {}
                for cand in active_candidates:
                    ln = cand.line_number
                    fname = func_map.get(ln, "<module>")
                    for op in allowed_ops:
                        cands_by_func.setdefault(fname, []).append((ln, op))

                for fname, op_cands in cands_by_func.items():
                    count = 0
                    seen_ops: Set[str] = set()
                    for ln, op in op_cands:
                        if count >= cfg.max_mutants_per_function:
                            break
                        if op in seen_ops:
                            continue
                        file_mut_src, diff_snip = mutate_python_source(
                            original_content,
                            target_line=ln,
                            operator=op,
                        )
                        if file_mut_src and file_mut_src != original_content:
                            all_planned.append((
                                rel_path,
                                file_path,
                                original_content,
                                FunctionMutant(
                                    mutated_code=file_mut_src,
                                    operator=op,
                                    line_number=ln,
                                    diff_snippet=diff_snip,
                                    function_name=fname,
                                ),
                            ))
                            seen_ops.add(op)
                            count += 1
            except (SyntaxError, ValueError, TypeError) as exc:
                if cfg.verbose:
                    sys.stderr.write(f"[!] AST mutation planning failed for {rel_path}: {exc}\n")
        else:
            lang = Path(rel_path).suffix.lstrip(".")
            polyglot_diverse: List[Tuple[MutationCandidate, str, str]] = []
            polyglot_repeats: List[Tuple[MutationCandidate, str, str]] = []
            seen_poly_ops: Set[str] = set()
            for cand in active_candidates:
                line_src = lines[cand.line_number - 1]
                mut_line, op = mutate_token_source(line_src, lang=lang)
                if mut_line != line_src and (not cfg.operators or op in allowed_ops):
                    entry = (cand, mut_line, op)
                    if op not in seen_poly_ops:
                        seen_poly_ops.add(op)
                        polyglot_diverse.append(entry)
                    else:
                        polyglot_repeats.append(entry)
            for cand, mut_line, op in (polyglot_diverse + polyglot_repeats)[: cfg.max_mutants_per_function]:
                line_src = lines[cand.line_number - 1]
                file_lines = list(lines)
                file_lines[cand.line_number - 1] = mut_line
                file_mut_src = "\n".join(file_lines) + ("\n" if original_content.endswith("\n") else "")
                diff_snip = f"- {line_src}\n+ {mut_line}"
                all_planned.append((
                    rel_path,
                    file_path,
                    original_content,
                    FunctionMutant(
                        mutated_code=file_mut_src,
                        operator=op,
                        line_number=cand.line_number,
                        diff_snippet=diff_snip,
                        function_name="<external>",
                    ),
                ))

    # 6. Sampling vs Hard Cap enforcement
    candidates_generated = len(all_planned)
    max_mutants = max(1, cfg.max_mutants_total)
    if candidates_generated > max_mutants:
        if cfg.strict_cap or cfg.sample_strategy == "none":
            mutants_by_file, _ = summarize_mutants_by_file(all_planned, [])
            return MutationResult(
                total_mutants=candidates_generated,
                killed_mutants=0,
                survived_mutants=[],
                exit_code=1,
                suppressed_by_pragma=suppressed_by_pragma,
                error_message=(
                    f"Exceeded hard mutant cap of {max_mutants} mutants per inner-loop run "
                    f"(generated {candidates_generated} mutants). Scope your diff or apply inline "
                    f"'# agyis: no-mutant' pragmas to prevent runaway mutation loops."
                ),
                candidates_generated=candidates_generated,
                sampled=False,
                scope=scope,
                diff_hash=diff_hash,
                file_hashes=file_hashes,
                mutants_by_file=mutants_by_file,
                selected_by_file={},
                scoped_files=scoped_files,
                dry_run=cfg.dry_run,
            )
        selected_planned = stratified_sample_mutants(all_planned, max_mutants)
        sampled = True
    else:
        selected_planned = all_planned
        sampled = False

    mutants_by_file, selected_by_file = summarize_mutants_by_file(all_planned, selected_planned)

    if cfg.dry_run:
        planned_mutants = [
            {
                "file_path": rel_path,
                "function_name": pm.function_name,
                "line_number": pm.line_number,
                "operator": pm.operator,
                "diff_snippet": pm.diff_snippet,
            }
            for rel_path, _, _, pm in selected_planned
        ]
        return MutationResult(
            total_mutants=len(selected_planned),
            killed_mutants=0,
            survived_mutants=[],
            exit_code=0,
            suppressed_by_pragma=suppressed_by_pragma,
            candidates_generated=candidates_generated,
            sampled=sampled,
            scope=scope,
            diff_hash=diff_hash,
            file_hashes=file_hashes,
            mutants_by_file=mutants_by_file,
            selected_by_file=selected_by_file,
            planned_mutants=planned_mutants,
            scoped_files=scoped_files,
            dry_run=True,
        )

    # 7. Run planned mutants with baseline verification and locked backups
    baseline_cache: Dict[str, Tuple[bool, str, float]] = {}
    errors: List[str] = []

    for rel_path, file_path, original_content, pm in selected_planned:
        total_mutants += 1
        resolved = resolve_affected_tests(
            repo_root=repo_root,
            modified_files=[rel_path],
            mode="diff",
        )
        if (resolved.is_empty or getattr(resolved, "tier_name", None) == "fallback") and co_modified_py_tests and rel_path.endswith((".py", ".pyi")):  # agyis: no-mutant optimization guard; co_matched is empty when co_modified_py_tests is empty or non-py
            co_matched = find_python_tests_importing_modules(
                repo_root, [rel_path], test_paths=co_modified_py_tests
            )
            if co_matched:
                quoted = " ".join(shlex.quote(t) for t in co_matched)
                resolved = ResolvedTests(
                    runner_cmd=resolve_python_test_cmd(repo_root, quoted),
                    test_files=co_matched,
                    source_files=[rel_path],
                    tier=2,
                    tier_name="structural",
                    scope="diff",
                )
        if resolved.is_empty:
            survived_mutants.append(SurvivingMutant(
                file_path=rel_path,
                function_name=pm.function_name,
                line_number=pm.line_number,
                operator=pm.operator,
                diff_snippet=pm.diff_snippet,
                test_target="<none>",
            ))
            if cfg.fail_fast:
                break
            continue

        exec_cwd = resolve_exec_cwd(repo_root, getattr(resolved, "cwd", None))
        clean_cmd, guarded_env = inject_non_interactive_guards(resolved.runner_cmd, cwd=exec_cwd)
        if "PYTHONPATH" not in guarded_env or str(repo_root) not in guarded_env.get("PYTHONPATH", ""):
            guarded_env["PYTHONPATH"] = f"{repo_root}:{guarded_env.get('PYTHONPATH', '')}".rstrip(":")

        base_timeout, _ = resolve_mutation_timeouts(cfg.timeout_sec, cfg.baseline_timeout_sec)
        # Baseline test check on unmutated code once per unique command
        base_ok, base_err, base_elapsed = check_baseline_timed(
            baseline_cache, clean_cmd, guarded_env, exec_cwd, base_timeout
        )
        if not base_ok:
            errors.append(base_err)
            if cfg.verbose:
                sys.stderr.write(f"[!] {base_err}\n")
            if cfg.fail_fast:
                break
            continue

        _, mutant_timeout = resolve_mutation_timeouts(
            cfg.timeout_sec, cfg.baseline_timeout_sec, baseline_elapsed=base_elapsed
        )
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
                    killed_mutants += 1
                else:
                    survived_mutants.append(SurvivingMutant(
                        file_path=rel_path,
                        function_name=pm.function_name,
                        line_number=pm.line_number,
                        operator=pm.operator,
                        diff_snippet=pm.diff_snippet,
                        test_target=resolved.runner_cmd,
                    ))
                    if cfg.fail_fast:
                        break
            except subprocess.TimeoutExpired:
                killed_mutants += 1
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(f"Mutation test execution error for {rel_path}:{pm.line_number}: {exc}")
        finally:
            try:
                file_path.write_text(original_content, encoding="utf-8")
            finally:
                clear_backup(file_path)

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
    )
