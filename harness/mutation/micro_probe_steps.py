# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Diff resolution, candidate filtering, mutant planning, and sampling helpers
for the diff-aware micro-mutator engine (ADR-014, ADR-015).
"""

from __future__ import annotations

import ast
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from harness.discovery import is_test_file_path
from harness.discovery_py_imports import _is_python_test_filename
from harness.discovery_subpkg import (
    collect_python_test_roots,
    is_excluded_from_mutation,
    read_pyproject_pytest_testpaths,
)
from harness.mutation.probe_operators import (
    FunctionMutant,
    MutationCandidate,
    MutationConfig,
    MutationResult,
    has_no_mutant_pragma,
    is_ambient_declaration_file,
    mutate_python_source,
    mutate_token_source,
    resolve_repo_target,
)
from harness.mutation.sampling import stratified_sample_mutants, summarize_mutants_by_file


def validate_mutation_config(cfg: MutationConfig) -> Optional[MutationResult]:
    """Validates timeout fields on MutationConfig, returning an error MutationResult if invalid."""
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
    return None


def extract_diff_and_scope(
    target_diff: Optional[str],
    repo_root: Path,
    cfg: MutationConfig,
    normalized_files: List[str],
    resolve_scope_fn: Callable[[Path, MutationConfig, List[str]], Tuple[str, str, Optional[str]]],
) -> Tuple[str, str, Optional[MutationResult]]:
    """Extracts unified diff text and scope, or returns an early error MutationResult."""
    if target_diff is not None:
        if cfg.staged and cfg.branch:
            return "staged", "", MutationResult(
                total_mutants=0,
                killed_mutants=0,
                exit_code=2,
                scope="staged",
                error_message="--staged and --branch cannot be combined",
            )
        scope = "staged" if cfg.staged else ("branch" if cfg.branch else "working_tree")
        return scope, target_diff, None

    scope, diff_text, scope_err = resolve_scope_fn(repo_root, cfg, normalized_files)
    if scope_err is not None:
        return scope, "", MutationResult(
            total_mutants=0,
            killed_mutants=0,
            exit_code=2,
            scope=scope,
            error_message=scope_err,
        )
    return scope, diff_text, None


def filter_candidates_by_files(
    candidates: List[MutationCandidate],
    repo_root: Path,
    files: Optional[List[str]],
    normalized_files: List[str],
) -> List[MutationCandidate]:
    """Filters extracted mutation candidates to explicitly scoped files."""
    if not files:
        return candidates
    file_set = (
        {str(Path(f).resolve()) for f in files}
        | {str(f) for f in files}
        | set(normalized_files)
    )
    return [
        c for c in candidates
        if str((repo_root / c.file_path).resolve()) in file_set
        or c.file_path in file_set
        or c.file_path.replace("\\", "/") in file_set
    ]


def collect_co_modified_py_tests(diff_text: str, repo_root: Path) -> List[Path]:
    """Collects existing Python test files touched in the unified diff."""
    co_modified_py_tests: List[Path] = []
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            cand_rel = raw_line[6:].strip()
            if cand_rel.endswith(".py") and is_test_file_path(cand_rel):  # agyis: no-mutant equivalent filter; find_python_tests_importing_modules only scans test_*.py
                cand_abs = repo_root / cand_rel
                if cand_abs.is_file() and cand_abs not in co_modified_py_tests:  # agyis: no-mutant equivalent dedup guard; find_python_tests_importing_modules deduplicates paths
                    co_modified_py_tests.append(cand_abs)
    return co_modified_py_tests


JS_ASSET_EXTENSIONS: Tuple[str, ...] = (".js", ".mjs", ".cjs")
JS_TS_TEST_EXTENSIONS: Tuple[str, ...] = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
_ASSET_SCAN_IGNORED_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    "dist",
    "build",
})


def find_python_tests_referencing_asset(
    repo_root: Path,
    rel_path: str,
    test_paths: Optional[Sequence[Path]] = None,
) -> List[str]:
    """Scan Python test files for basename references to a `.js`/`.mjs`/`.cjs` asset."""
    asset_path = Path(rel_path.replace("\\", "/"))
    if asset_path.suffix.lower() not in JS_ASSET_EXTENSIONS:
        return []
    basename = asset_path.name

    root_resolved = Path(repo_root).resolve()
    if test_paths is not None:
        scan_roots = [
            tp if Path(tp).is_absolute() else (root_resolved / tp)
            for tp in test_paths
        ]
    else:
        py_testpaths = read_pyproject_pytest_testpaths(root_resolved)
        scan_roots = collect_python_test_roots(root_resolved, [rel_path], py_testpaths)
        default_test = root_resolved / "test"
        if not py_testpaths and default_test.is_dir():
            scan_roots.append(default_test)

    candidate_files: List[Path] = []
    seen_paths: Set[Path] = set()
    for scan_root in scan_roots:
        resolved_scan = scan_root.resolve()
        if resolved_scan.is_file():
            if _is_python_test_filename(resolved_scan.name) and resolved_scan not in seen_paths:
                seen_paths.add(resolved_scan)
                candidate_files.append(resolved_scan)
            continue
        if not resolved_scan.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(resolved_scan):
            dirnames[:] = [d for d in dirnames if d not in _ASSET_SCAN_IGNORED_DIRS]
            for fname in filenames:
                if _is_python_test_filename(fname):
                    fpath = (Path(dirpath) / fname).resolve()
                    if fpath not in seen_paths:
                        seen_paths.add(fpath)
                        candidate_files.append(fpath)

    pattern = re.compile(
        rf"(?<![A-Za-z0-9_.-]){re.escape(basename)}(?![A-Za-z0-9_-]|\.[A-Za-z0-9_])"
    )
    stem_names = {f"test_{asset_path.stem}.py", f"{asset_path.stem}_test.py"}
    primary: List[str] = []
    secondary: List[str] = []
    for fpath in candidate_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if pattern.search(content):
            try:
                rel = fpath.relative_to(root_resolved).as_posix()
            except ValueError:
                rel = fpath.as_posix()
            if fpath.name in stem_names:
                primary.append(rel)
            else:
                secondary.append(rel)

    primary.sort()
    secondary.sort()
    return primary + secondary


def _filter_pragma_candidates(
    file_candidates: List[MutationCandidate],
    lines: List[str],
    staged_mode: bool,
    reconcile_fn: Callable[[MutationCandidate, List[str], bool], Optional[MutationCandidate]],
) -> Tuple[List[MutationCandidate], int]:
    """Reconciles staged line drift and suppresses candidates marked with '# agyis: no-mutant'."""
    active: List[MutationCandidate] = []
    suppressed = 0
    for raw_cand in file_candidates:
        cand = reconcile_fn(raw_cand, lines, staged_mode)
        if cand is None:
            continue
        line_idx = cand.line_number - 1
        if has_no_mutant_pragma(lines[line_idx]):
            suppressed += 1
            continue
        if line_idx > 0 and has_no_mutant_pragma(lines[line_idx - 1]):
            suppressed += 1
            continue
        active.append(cand)
    return active, suppressed


def _plan_python_file_mutants(
    rel_path: str,
    file_path: Path,
    original_content: str,
    active_candidates: List[MutationCandidate],
    allowed_ops: Tuple[str, ...],
    max_mutants_per_function: int,
    verbose: bool,
) -> List[Tuple[str, Path, str, FunctionMutant]]:
    """Plans diverse AST mutants per modified Python function."""
    planned: List[Tuple[str, Path, str, FunctionMutant]] = []
    target_lines = {c.line_number for c in active_candidates}
    try:
        tree = ast.parse(original_content)
    except (SyntaxError, ValueError, TypeError) as exc:
        if verbose:
            sys.stderr.write(f"[!] AST mutation planning failed for {rel_path}: {exc}\n")
        return planned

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
            if count >= max_mutants_per_function:
                break
            if op in seen_ops:
                continue
            file_mut_src, diff_snip = mutate_python_source(
                original_content,
                target_line=ln,
                operator=op,
            )
            if file_mut_src and file_mut_src != original_content:
                planned.append((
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
    return planned


def _plan_polyglot_file_mutants(
    rel_path: str,
    file_path: Path,
    original_content: str,
    lines: List[str],
    active_candidates: List[MutationCandidate],
    allowed_ops: Tuple[str, ...],
    cfg: MutationConfig,
) -> List[Tuple[str, Path, str, FunctionMutant]]:
    """Plans token-level mutants for non-Python files."""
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

    planned: List[Tuple[str, Path, str, FunctionMutant]] = []
    for cand, mut_line, op in (polyglot_diverse + polyglot_repeats)[: cfg.max_mutants_per_function]:
        line_src = lines[cand.line_number - 1]
        file_lines = list(lines)
        file_lines[cand.line_number - 1] = mut_line
        file_mut_src = "\n".join(file_lines) + ("\n" if original_content.endswith("\n") else "")
        diff_snip = f"- {line_src}\n+ {mut_line}"
        planned.append((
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
    return planned


def plan_all_mutants(
    by_file: Dict[str, List[MutationCandidate]],
    repo_root: Path,
    scope: str,
    allowed_ops: Tuple[str, ...],
    cfg: MutationConfig,
    reconcile_fn: Callable[[MutationCandidate, List[str], bool], Optional[MutationCandidate]],
) -> Tuple[List[Tuple[str, Path, str, FunctionMutant]], int]:
    """Plans mutants across all repo-contained candidate files and counts pragma suppressions."""
    all_planned: List[Tuple[str, Path, str, FunctionMutant]] = []
    suppressed_by_pragma = 0

    for rel_path, file_candidates in by_file.items():
        if is_ambient_declaration_file(rel_path) or is_excluded_from_mutation(repo_root, rel_path):
            if cfg.verbose:
                sys.stderr.write(f"[*] Skipping excluded or ambient declaration file: {rel_path}\n")
            continue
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
        active_candidates, suppressed = _filter_pragma_candidates(
            file_candidates, lines, staged_mode=(scope == "staged"), reconcile_fn=reconcile_fn
        )
        suppressed_by_pragma += suppressed
        if not active_candidates:
            continue

        if rel_path.endswith(".py"):
            all_planned.extend(
                _plan_python_file_mutants(
                    rel_path, file_path, original_content, active_candidates,
                    allowed_ops, cfg.max_mutants_per_function, cfg.verbose,
                )
            )
        else:
            all_planned.extend(
                _plan_polyglot_file_mutants(
                    rel_path, file_path, original_content, lines, active_candidates,
                    allowed_ops, cfg,
                )
            )

    return all_planned, suppressed_by_pragma


def apply_sampling_and_dry_run(
    all_planned: List[Tuple[str, Path, str, FunctionMutant]],
    cfg: MutationConfig,
    scope: str,
    diff_hash: str,
    file_hashes: Dict[str, str],
    scoped_files: List[str],
    suppressed_by_pragma: int,
) -> Tuple[
    List[Tuple[str, Path, str, FunctionMutant]],
    Dict[str, int],
    Dict[str, int],
    int,
    bool,
    Optional[MutationResult],
]:
    """Enforces mutant caps/sampling and returns an early MutationResult on cap violation or dry-run."""
    candidates_generated = len(all_planned)
    max_mutants = max(1, cfg.max_mutants_total)
    if candidates_generated > max_mutants:
        if cfg.strict_cap or cfg.sample_strategy == "none":
            mutants_by_file, _ = summarize_mutants_by_file(all_planned, [])
            return [], mutants_by_file, {}, candidates_generated, False, MutationResult(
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
        return selected_planned, mutants_by_file, selected_by_file, candidates_generated, sampled, MutationResult(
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

    return selected_planned, mutants_by_file, selected_by_file, candidates_generated, sampled, None
