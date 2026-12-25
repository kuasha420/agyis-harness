# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Manifest-aware multi-language test file discovery for anti-synthetic audits."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional, Set, Tuple

from harness.test_smells.rust_smell_scanner import has_rust_tests


def _load_manifest_test_roots(root_dir: Path) -> List[Path]:
    """Reads optional test roots declared in `.agyis/test_manifest.json`."""
    manifest_file = root_dir / ".agyis" / "test_manifest.json"
    if not manifest_file.is_file():
        return []
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    if not isinstance(data, dict):
        return []

    raw_entries: List[str] = []
    for key in ("test_roots", "test_dirs", "test_paths", "extra_test_dirs", "test_suites"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            raw_entries.append(val.strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    raw_entries.append(item.strip())
    runners = data.get("runners")
    if isinstance(runners, list):
        for r in runners:
            if isinstance(r, dict):
                for rk in ("test_dir", "test_root", "path"):
                    rv = r.get(rk)
                    if isinstance(rv, str) and rv.strip():
                        raw_entries.append(rv.strip())

    roots: List[Path] = []
    for entry in raw_entries:
        p = Path(entry)
        cand = p.resolve() if p.is_absolute() else (root_dir / p).resolve()
        if cand.exists() and cand not in roots:
            roots.append(cand)
    return roots


def _discover_workspace_test_roots(root_dir: Path) -> Tuple[List[Path], Set[Path]]:
    """Discovers manifest, default, `.agents/commands/tests`, Rust crate, and scripts test roots."""
    manifest_roots = _load_manifest_test_roots(root_dir)
    roots: List[Path] = []
    exempt_dirs: Set[Path] = set()

    def _add_root(cand: Path, *, exempt_agents: bool = False) -> None:
        if not cand.exists():
            return
        resolved = cand.resolve()
        if resolved not in roots:
            roots.append(resolved)
        if exempt_agents:
            exempt_dirs.add(resolved)

    for mr in manifest_roots:
        _add_root(mr, exempt_agents=(".agents" in mr.parts))

    _add_root(root_dir / "tests")
    _add_root(root_dir / ".agents" / "commands" / "tests", exempt_agents=True)
    if (root_dir / "Cargo.toml").is_file():
        _add_root(root_dir / "src")

    for container_name in ("crates", "packages"):
        container = root_dir / container_name
        if container.is_dir():
            for child in sorted(container.iterdir()):
                if not child.is_dir():
                    continue
                _add_root(child / "tests")
                _add_root(child / "src")

    scripts_dir = root_dir / "scripts"
    if scripts_dir.is_dir():
        for dirpath, dirs, _ in os.walk(scripts_dir):
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "target"}]
            if Path(dirpath).name == "tests":
                _add_root(Path(dirpath))
                dirs[:] = []

    return roots, exempt_dirs


def _has_cargo_or_pyproject_project(root_dir: Path) -> bool:
    return (root_dir / "Cargo.toml").is_file() or (root_dir / "pyproject.toml").is_file()


def _maybe_warn_low_coverage(report: object, root_dir: Path, target_path: object) -> None:
    """Appends an SM000 warning when workspace scan finds <=1 file in Cargo/pyproject repos."""
    if target_path is not None or getattr(report, "scanned_files", 0) > 1:
        return
    if not _has_cargo_or_pyproject_project(root_dir):
        return
    from harness.test_smells.smell_models import SmellSeverity, TestSmell

    report.warnings.append(  # type: ignore[attr-defined]
        TestSmell(
            file_path=str(root_dir),
            line_number=1,
            rule_id="SM000",
            severity=SmellSeverity.WARNING.value,
            message=(
                f"Low anti-synthetic discovery coverage: scanned only {report.scanned_files} test file(s) "  # type: ignore[attr-defined]
                "in a repository containing Cargo.toml or pyproject.toml. Declare additional roots in "
                ".agyis/test_manifest.json ('test_roots') if tests live outside default directories."
            ),
            test_name="workspace_discovery",
            remediation="Add 'test_roots' entries to .agyis/test_manifest.json covering all crate/package test dirs.",
        )
    )


def _find_test_files_in_dir(
    directory: Path,
    *,
    extra_exempt_dirs: Optional[Set[Path]] = None,
) -> List[Path]:
    """Finds Python, TS/JS, and Rust test files while skipping vendor/build artifacts."""
    excluded_dirs = {".git", "node_modules", ".agents", ".venv", "__pycache__", ".tox", "dist", "build", "target"}
    resolved_exempt: Set[Path] = {p.resolve() for p in (extra_exempt_dirs or set())}
    default_cmd_tests = directory / ".agents" / "commands" / "tests"
    if default_cmd_tests.is_dir():
        resolved_exempt.add(default_cmd_tests.resolve())
    test_files: List[Path] = []
    seen: Set[Path] = set()

    def _is_ancestor_of_exempt(dir_path: Path) -> bool:
        try:
            res = dir_path.resolve()
        except OSError:
            return False
        return any(res == ex or ex in res.parents or res in ex.parents for ex in resolved_exempt)

    for root, dirs, files in os.walk(directory):
        root_p = Path(root)
        dirs[:] = [
            d for d in dirs
            if d not in excluded_dirs or (d == ".agents" and _is_ancestor_of_exempt(root_p / d))
        ]
        if ".agents" in root_p.parts and resolved_exempt:
            dirs[:] = [d for d in dirs if _is_ancestor_of_exempt(root_p / d)]
        for f in files:
            p = root_p / f
            ext = p.suffix.lower()
            name = p.name.lower()
            matched = False
            if ext == ".py":
                matched = name.startswith("test_") or name.endswith("_test.py")
            elif ext in {".ts", ".tsx", ".js", ".jsx"}:
                matched = ".test." in name or ".spec." in name or name.startswith("test_")
            elif ext == ".rs":
                try:
                    rel_parts = p.resolve().relative_to(directory.resolve()).parts
                except (ValueError, OSError):
                    rel_parts = ()
                if "tests" in rel_parts or directory.name == "tests":
                    matched = True
                else:
                    try:
                        matched = has_rust_tests(p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        matched = False
            if matched:
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    test_files.append(p)

    return sorted(test_files)


__all__ = [
    "_discover_workspace_test_roots",
    "_find_test_files_in_dir",
    "_has_cargo_or_pyproject_project",
    "_load_manifest_test_roots",
    "_maybe_warn_low_coverage",
]
