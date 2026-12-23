# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Python Import-Graph Test Resolution Helpers.

Leaf module (stdlib only, DAG-safe) that resolves affected Python test files
by scanning `tests/**/test_*.py` for imports of modified Python modules.
"""

from __future__ import annotations

import keyword
import os
from pathlib import Path
import re
import shlex
from typing import List, Optional, Sequence, Set, Tuple

_IGNORED_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
})


def _is_python_test_filename(fname: str) -> bool:
    """Return True if a filename follows Python test module naming (`test_*.py` or `*_test.py`)."""
    return (fname.startswith("test_") or fname.endswith("_test.py")) and fname.endswith(".py")


def _is_python_test_path(rel_path: str) -> bool:
    """Return True if a relative path is a Python test file."""
    p = Path(rel_path)
    name = p.name
    if name.startswith("test_") and p.suffix == ".py":
        return True
    if name.endswith("_test.py"):
        return True
    if p.parts and any(part in ("tests", "test") for part in p.parts[:-1]):
        return p.suffix in (".py", ".pyi")
    return False


def _expand_module_part_lists(mod_parts: Sequence[str]) -> List[List[str]]:
    """Expand module path segments to full, `src/`-stripped, and nested-package suffixes."""
    parts = list(mod_parts)
    candidate_lists: List[List[str]] = [parts]
    for idx, seg in enumerate(parts[:-1]):
        if seg == "src":
            candidate_lists.append(parts[idx + 1:])
    for idx in range(1, len(parts)):
        tail = parts[idx:]
        if all(part.isidentifier() for part in tail):
            if len(tail) >= 2 or not parts[idx - 1].isidentifier():
                candidate_lists.append(tail)
    return candidate_lists


def _derive_module_targets(modified_py_files: Sequence[str]) -> List[Tuple[str, str, str]]:
    """Derive `(full_mod, parent_mod, leaf)` tuples for modified non-test Python files."""
    targets: List[Tuple[str, str, str]] = []
    seen: Set[Tuple[str, str, str]] = set()

    def _add_mod_parts(mp: Sequence[str]) -> None:
        key = (".".join(mp), ".".join(mp[:-1]), mp[-1])
        if key not in seen:
            seen.add(key)
            targets.append(key)

    for raw in modified_py_files:
        norm = str(raw or "").replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        p = Path(norm)
        if p.suffix.lower() not in (".py", ".pyi"):
            continue
        if _is_python_test_path(norm):
            continue

        parts = list(p.parts)
        if parts[-1] in ("__init__.py", "__init__.pyi"):
            mod_parts = parts[:-1]
        else:
            mod_parts = parts[:-1] + [p.stem]

        if not mod_parts:
            continue

        for mp in _expand_module_part_lists(mod_parts):
            _add_mod_parts(mp)

    return targets


def _compile_import_regex(targets: Sequence[Tuple[str, str, str]]) -> Optional[re.Pattern[str]]:
    """Compile a single multiline regex matching Python imports of any target module."""
    if not targets:
        return None
    clauses: List[str] = []
    for full_mod, parent_mod, leaf in targets:
        esc_full = re.escape(full_mod)
        clauses.append(rf"^\s*(?:from|import)\s+{esc_full}(?:\s|\.|$|,)")
        clauses.append(rf"^\s*import\s+[^\n]*\b{esc_full}\b")
        if parent_mod:
            esc_parent = re.escape(parent_mod)
            esc_leaf = re.escape(leaf)
            clauses.append(
                rf"^\s*from\s+{esc_parent}\s+import\s+(?:\([^)]*\b{esc_leaf}\b|[^\n]*\b{esc_leaf}\b)"
            )
    return re.compile("|".join(clauses), re.MULTILINE)


def _resolve_test_subroot(root_resolved: Path, scan_path: Path) -> Path:
    """Resolve the enclosing subproject root above a `tests/` or `test/` directory."""
    if scan_path.is_dir() and scan_path.name in ("tests", "test"):
        return scan_path.parent
    for anc in scan_path.parents:
        if anc == root_resolved or not anc.is_relative_to(root_resolved):
            break
        if anc.name in ("tests", "test"):
            return anc.parent
    return root_resolved


def _subroot_relative_py_files(
    root_resolved: Path,
    subroot: Path,
    modified_py_files: Sequence[str],
) -> List[str]:
    """Return repo-relative and subroot-relative Python paths for files inside `subroot`."""
    scoped: List[str] = list(modified_py_files)
    if subroot == root_resolved:
        return scoped
    for raw in modified_py_files:
        norm = str(raw or "").replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        p = Path(norm)
        cand_abs = p.resolve() if p.is_absolute() else (root_resolved / p).resolve()
        if cand_abs.is_relative_to(subroot):
            rel_sub = cand_abs.relative_to(subroot).as_posix()
            if rel_sub not in scoped:
                scoped.append(rel_sub)
    return scoped


def find_python_tests_importing_modules(
    repo_root: Path,
    modified_py_files: Sequence[str],
    test_paths: Optional[Sequence[Path]] = None,
) -> List[str]:
    """
    Scan `tests/**/test_*.py` (or explicit `test_paths`) for imports of `modified_py_files`.

    Returns sorted repo-relative POSIX paths of matching Python test files.
    """
    base_targets = _derive_module_targets(modified_py_files)
    if not base_targets:
        return []

    root_resolved = Path(repo_root).resolve()
    if test_paths is not None:
        scan_roots = [
            tp if Path(tp).is_absolute() else (root_resolved / tp)
            for tp in test_paths
        ]
    else:
        default_tests = root_resolved / "tests"
        scan_roots = [default_tests] if default_tests.is_dir() else []

    by_subroot: dict[Path, List[Path]] = {}
    seen_paths: Set[Path] = set()

    for scan_root in scan_roots:
        resolved_scan = scan_root.resolve()
        subroot = _resolve_test_subroot(root_resolved, resolved_scan)
        bucket = by_subroot.setdefault(subroot, [])
        if resolved_scan.is_file():
            if _is_python_test_filename(resolved_scan.name):
                if resolved_scan not in seen_paths:
                    seen_paths.add(resolved_scan)
                    bucket.append(resolved_scan)
            continue
        if not resolved_scan.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(resolved_scan):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
            for fname in filenames:
                if _is_python_test_filename(fname):
                    fpath = (Path(dirpath) / fname).resolve()
                    if fpath not in seen_paths:
                        seen_paths.add(fpath)
                        bucket.append(fpath)

    matched: List[str] = []
    for subroot, candidate_files in by_subroot.items():
        scoped_files = _subroot_relative_py_files(root_resolved, subroot, modified_py_files)
        pattern = _compile_import_regex(_derive_module_targets(scoped_files))
        if pattern is None:
            continue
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
                matched.append(rel)

    matched.sort()
    return matched


def _is_unittest_importable_path(rel_path: str) -> bool:
    """Return True if `rel_path` has importable directory segments and dot-free stem for `python3 -m unittest`."""
    norm = rel_path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return False
    p = Path(norm)
    if p.is_absolute():
        return False
    dir_parts = [part for part in p.parent.parts if part not in ("", ".")]
    if any(part.startswith(".") or "." in part or not part.isidentifier() or keyword.iskeyword(part) for part in dir_parts):
        return False
    stem = p.stem
    return bool(stem) and not stem.startswith(".") and "." not in stem and not keyword.iskeyword(stem)


def build_unittest_cmd(quoted_tests: str) -> str:
    """Build a `python3 -m unittest` command, using `discover -s <dir> -p <file>` for non-importable paths."""
    try:
        paths = shlex.split(quoted_tests)
    except ValueError:
        paths = quoted_tests.split()
    if not paths:
        return "python3 -m unittest"

    if all(_is_unittest_importable_path(tp) for tp in paths):
        return f"python3 -m unittest {quoted_tests}"

    segments: List[str] = []
    normal_batch: List[str] = []

    def _flush_normal() -> None:
        if normal_batch:
            segments.append("python3 -m unittest " + " ".join(shlex.quote(p) for p in normal_batch))
            normal_batch.clear()

    for raw in paths:
        if _is_unittest_importable_path(raw):
            normal_batch.append(raw)
            continue
        _flush_normal()
        norm = raw.replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        p = Path(norm)
        start_dir = p.parent.as_posix() if p.parent != Path(".") else "."
        segments.append(
            f"python3 -m unittest discover -s {shlex.quote(start_dir)} -p {shlex.quote(p.name)}"
        )
    _flush_normal()
    return " && ".join(segments)
