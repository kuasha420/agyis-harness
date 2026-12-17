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

import os
from pathlib import Path
import re
from typing import List, Optional, Sequence, Set, Tuple

_IGNORED_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
})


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


def _derive_module_targets(modified_py_files: Sequence[str]) -> List[Tuple[str, str, str]]:
    """Derive `(full_mod, parent_mod, leaf)` tuples for modified non-test Python files."""
    targets: List[Tuple[str, str, str]] = []
    seen: Set[Tuple[str, str, str]] = set()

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

        candidate_lists = [mod_parts]
        if mod_parts[0] == "src" and len(mod_parts) >= 2:
            candidate_lists.append(mod_parts[1:])

        for mp in candidate_lists:
            full_mod = ".".join(mp)
            parent_mod = ".".join(mp[:-1])
            leaf = mp[-1]
            key = (full_mod, parent_mod, leaf)
            if key not in seen:
                seen.add(key)
                targets.append(key)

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


def find_python_tests_importing_modules(
    repo_root: Path,
    modified_py_files: Sequence[str],
    test_paths: Optional[Sequence[Path]] = None,
) -> List[str]:
    """
    Scan `tests/**/test_*.py` (or explicit `test_paths`) for imports of `modified_py_files`.

    Returns sorted repo-relative POSIX paths of matching Python test files.
    """
    targets = _derive_module_targets(modified_py_files)
    pattern = _compile_import_regex(targets)
    if pattern is None:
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

    candidate_files: List[Path] = []
    seen_paths: Set[Path] = set()

    for scan_root in scan_roots:
        resolved_scan = scan_root.resolve()
        if resolved_scan.is_file():
            if resolved_scan.name.startswith("test_") and resolved_scan.suffix == ".py":
                if resolved_scan not in seen_paths:
                    seen_paths.add(resolved_scan)
                    candidate_files.append(resolved_scan)
            continue
        if not resolved_scan.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(resolved_scan):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
            for fname in filenames:
                if fname.startswith("test_") and fname.endswith(".py"):
                    fpath = (Path(dirpath) / fname).resolve()
                    if fpath not in seen_paths:
                        seen_paths.add(fpath)
                        candidate_files.append(fpath)

    matched: List[str] = []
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
