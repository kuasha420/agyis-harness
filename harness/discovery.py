# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Polyglot Project Test Runner Discovery (RFC-051 / Issue #81).

Inspects workspace directory trees to detect native project test runners across:
- JavaScript/TypeScript: pnpm, npm, yarn, bun, vitest, playwright, jest
- Rust: Cargo, Nextest
- Python: pytest, unittest
- Go: go test
- C/C++: ctest, make test
- JVM: Gradle, Maven
- .NET: dotnet test
- Shell: bash tests/*.sh
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from harness.discovery_git import (  # noqa: F401
    EXEMPT_EXTENSIONS,
    get_git_modified_files,
    is_ephemeral_scratch_path,
    is_git_repo,
)
from harness.discovery_manifest import (
    detect_node_runner_command,
    detect_non_node_runner,
    guard_package_manager_cmd,
    has_non_python_test_surface,
    pm_exec_prefix,
    read_test_manifest,
    resolve_manifest_full_command,
    resolve_node_package_manager,
)
from harness.discovery_py_imports import (
    _compile_import_regex,
    _expand_module_part_lists,
    _is_python_test_filename,
    build_unittest_cmd,
    find_python_tests_importing_modules,
)
from harness.discovery_subpkg import (
    _PM_DIR_FLAGS,
    build_js_file_runner_cmd,
    collect_python_test_roots,
    detect_dir_vitest_jest,
    find_owning_node_package,
    find_python_src_subpkg_tests,
    is_excluded_from_mutation,
    read_pyproject_pytest_testpaths,
    resolve_nested_js_test_command,
    resolve_nested_node_fallback,
    resolve_nested_node_package_manager,
    resolve_python_fallback_cmd,
    resolve_python_test_cmd,
    resolve_python_testpaths_candidates,
)


def detect_project_test_runner(cwd: Union[Path, str, None] = None) -> Optional[str]:
    """
    Inspects cwd for client project test runners:
      * .agyis/test_manifest.json (tier_3_full / tier_2b_full / test:full)
      * package.json / packageManager / lockfiles -> 'pnpm test', 'yarn test', 'bun test', 'npm test', Playwright/Vitest/Jest
      * Cargo.toml, pyproject.toml, go.mod, Gradle, Maven, .NET, CMake, Makefile, Elixir, tests/*.sh
    Returns None if no recognized runner is identified.
    """
    root = Path.cwd() if cwd is None else Path(cwd)
    try:
        if not root.is_dir():
            return None
        manifest_cmd = resolve_manifest_full_command(root)
        if manifest_cmd:
            return manifest_cmd
        node_cmd = detect_node_runner_command(root)
        if node_cmd:
            return node_cmd
        return detect_non_node_runner(root)
    except OSError:
        return None


@dataclass
class ResolvedTests:
    """Outcome of tiered affected test dependency resolution."""
    runner_cmd: str
    test_files: List[str]
    source_files: List[str]
    tier: int  # 1: Native, 2: Structural, 3: Directory/Package Fallback, 0: Empty
    tier_name: str  # "native", "structural", "fallback", "empty", "full"
    scope: str  # "diff", "affected", "pkg", "full"
    package: Optional[str] = None
    is_empty: bool = False
    cwd: Optional[str] = None


_TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__", "spec", "specs"})
_SOURCE_ROOT_NAMES = frozenset({"harness", "pipeline", "server", "src", "lib", "app", "pkg"})


def is_test_file_path(p_str: str) -> bool:
    """Returns True if a relative path appears to be a test file."""
    p = Path(p_str)
    name = p.name
    parent_parts = p.parts[:-1]
    has_test_parent = any(part in _TEST_DIR_NAMES for part in parent_parts)
    has_source_parent = any(part in _SOURCE_ROOT_NAMES for part in parent_parts)
    if name.startswith("test_") and p.suffix == ".py":
        return has_test_parent or not has_source_parent
    if name.endswith("_test.py"):
        return True
    if re.search(r"\.(test|spec)\.(ts|js|tsx|jsx|mts|mjs)$", name):
        return True
    if has_test_parent and name not in ("__init__.py", "conftest.py"):
        if p.suffix == ".py" and name.startswith("_"):
            return False
        if p.suffix in (".py", ".ts", ".js", ".tsx", ".jsx", ".rs", ".go"):
            return True
    return False


def _build_native_js_cmd(
    pm_exec: str,
    target_files: List[str],
    use_vitest: bool,
) -> str:
    files_arg = " ".join(shlex.quote(f) for f in target_files)
    if use_vitest:
        return f"{pm_exec}vitest related {files_arg} --run"
    return f"{pm_exec}jest --findRelatedTests {files_arg} --passWithNoTests"


def _resolve_native_js_rust_tests(
    root: Path,
    files: List[str],
    js_ts_files: List[str],
    rust_files: List[str],
    pm_exec: str,
    cargo_cmd: str,
    has_vitest: bool,
    has_jest: bool,
    has_cargo: bool,
    mode: str,
    pkg: Optional[str],
) -> Optional[ResolvedTests]:
    """Resolve Level 1 native runner commands for Vitest, Jest, and Cargo workspaces."""
    if has_vitest or has_jest:
        if rust_files and not js_ts_files:
            return ResolvedTests(
                runner_cmd=cargo_cmd, test_files=[], source_files=files,
                tier=1, tier_name="native", scope=mode, package=pkg,
            )
        if not js_ts_files and not rust_files and all(Path(f).suffix.lower() in (".py", ".pyi") for f in files):
            return None
        target_files = js_ts_files or files
        groups: Dict[Path, Tuple[Optional[Dict[str, Any]], List[str]]] = {}
        for f in target_files:
            owner = find_owning_node_package(root, f)
            key = owner[0] if owner is not None else Path(".")
            data = owner[1] if owner is not None else None
            groups.setdefault(key, (data, []))[1].append(f)

        if len(groups) == 1 and Path(".") not in groups:
            owner_rel, (owner_data, grp_files) = next(iter(groups.items()))
            sub_vitest, sub_jest = detect_dir_vitest_jest(root / owner_rel, owner_data)
            if not (sub_vitest or sub_jest):
                return None
            sub_pm = resolve_nested_node_package_manager(root, root / owner_rel, owner_data)
            rel_files = [Path(f).relative_to(owner_rel).as_posix() for f in grp_files]
            js_cmd = _build_native_js_cmd(pm_exec_prefix(sub_pm), rel_files, sub_vitest)
            cmd = f"{js_cmd} && {cargo_cmd}" if rust_files else js_cmd
            sub_pkg = (owner_data.get("name") if isinstance(owner_data, dict) else None) or owner_rel.name
            return ResolvedTests(
                runner_cmd=cmd, test_files=[], source_files=files,
                tier=1, tier_name="native", scope=mode, package=pkg or sub_pkg,
                cwd=None if rust_files else owner_rel.as_posix(),
            )

        if any(k != Path(".") for k in groups):
            segments: List[str] = []
            for owner_rel, (owner_data, grp_files) in groups.items():
                if owner_rel == Path("."):
                    segments.append(_build_native_js_cmd(pm_exec, grp_files, has_vitest))
                    continue
                sub_vitest, sub_jest = detect_dir_vitest_jest(root / owner_rel, owner_data)
                if not (sub_vitest or sub_jest):
                    return None
                sub_pm = resolve_nested_node_package_manager(root, root / owner_rel, owner_data)
                rel_files = [Path(f).relative_to(owner_rel).as_posix() for f in grp_files]
                sub_cmd = _build_native_js_cmd(pm_exec_prefix(sub_pm), rel_files, sub_vitest)
                if sub_cmd.startswith(f"{sub_pm} "):
                    flag = _PM_DIR_FLAGS.get(sub_pm, "--prefix")
                    segments.append(f"{sub_pm} {flag} {shlex.quote(owner_rel.as_posix())} {sub_cmd[len(sub_pm) + 1:]}")
                else:
                    segments.append(_build_native_js_cmd(pm_exec, grp_files, sub_vitest))
            js_cmd = " && ".join(segments)
            cmd = f"{js_cmd} && {cargo_cmd}" if (rust_files and js_ts_files) else js_cmd
            return ResolvedTests(
                runner_cmd=cmd, test_files=[], source_files=files,
                tier=1, tier_name="native", scope=mode, package=pkg,
            )

        js_cmd = _build_native_js_cmd(pm_exec, target_files, has_vitest)
        cmd = f"{js_cmd} && {cargo_cmd}" if (rust_files and js_ts_files) else js_cmd
        return ResolvedTests(
            runner_cmd=cmd, test_files=[], source_files=files,
            tier=1, tier_name="native", scope=mode, package=pkg,
        )
    if has_cargo and rust_files and not js_ts_files:
        return ResolvedTests(
            runner_cmd=cargo_cmd, test_files=[], source_files=files,
            tier=1, tier_name="native", scope=mode, package=pkg,
        )
    return None


def _resolve_js_file_runner_cmd(root: Path, quoted_tests: str, pkg_data: Optional[Dict[str, Any]]) -> str:
    """Resolve targeted JS/TS test file execution without injecting broken npm --no-watch flags."""
    return build_js_file_runner_cmd(root, quoted_tests, pkg_data)


def _discover_cargo_workspace(root: Path) -> Tuple[Optional[str], bool, Dict[str, str]]:
    """Inspect primary Cargo.toml (root or src-tauri/native) and resolve [workspace].members globs."""
    for rel in ("src-tauri/Cargo.toml", "native/Cargo.toml", "Cargo.toml"):
        cand = root / rel
        if not cand.is_file():
            continue
        members: Dict[str, str] = {}
        is_ws = False
        try:
            data = tomllib.loads(cand.read_text(encoding="utf-8", errors="replace"))
            ws_tbl = data.get("workspace") if isinstance(data, dict) else None
            if isinstance(ws_tbl, dict):
                is_ws = True
                raw_members = ws_tbl.get("members") if isinstance(ws_tbl.get("members"), list) else []
                for pat in raw_members:
                    if not isinstance(pat, str):
                        continue
                    pat_clean = pat.strip().rstrip("/")
                    if not pat_clean or pat_clean.startswith("!"):
                        continue
                    for mdir in sorted(cand.parent.glob(pat_clean)):
                        if not mdir.is_dir() or mdir.name.startswith("."):
                            continue
                        mcargo = mdir / "Cargo.toml"
                        crate_name = mdir.name
                        if mcargo.is_file():
                            try:
                                mdata = tomllib.loads(mcargo.read_text(encoding="utf-8", errors="replace"))
                                pkg_tbl = mdata.get("package") if isinstance(mdata, dict) else None
                                if isinstance(pkg_tbl, dict) and isinstance(pkg_tbl.get("name"), str) and pkg_tbl["name"].strip():
                                    crate_name = pkg_tbl["name"].strip()
                            except (OSError, ValueError, TypeError):
                                pass
                        members[mdir.relative_to(root).as_posix()] = crate_name
        except (OSError, ValueError, TypeError):
            pass
        return rel, is_ws, members
    return None, False, {}


def _find_tests_importing_test_named_py_sources(
    root: Path,
    py_source_files: List[str],
    tp_dirs: Optional[List[Path]],
) -> List[str]:
    """Scan test roots for imports of source modules whose filenames start with `test_`."""
    targets: List[Tuple[str, str, str]] = []
    for f in py_source_files:
        p = Path(f.replace("\\", "/").lstrip("./"))
        if not (p.name.startswith("test_") and p.suffix.lower() in (".py", ".pyi")):
            continue
        mod_parts = list(p.parts[:-1]) + [p.stem]
        for mp in _expand_module_part_lists(mod_parts):
            targets.append((".".join(mp), ".".join(mp[:-1]), mp[-1]))
    pattern = _compile_import_regex(targets)
    if pattern is None:
        return []
    root_res = root.resolve()
    scan_roots = tp_dirs if tp_dirs is not None else ([root_res / "tests"] if (root_res / "tests").is_dir() else [])
    matched: List[str] = []
    for sroot in scan_roots:
        for dirpath, dirnames, filenames in os.walk(sroot):
            dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", ".venv", "__pycache__")]
            for fname in filenames:
                if _is_python_test_filename(fname):
                    fpath = Path(dirpath) / fname
                    try:
                        if pattern.search(fpath.read_text(encoding="utf-8", errors="replace")):
                            matched.append(fpath.resolve().relative_to(root_res).as_posix())
                    except (OSError, ValueError):
                        pass
    return sorted(set(matched))


def _resolve_level2_structural(
    root: Path,
    files: List[str],
    py_testpaths: List[str],
    pkg_data: Optional[Dict[str, Any]],
    cargo_cmd: str,
    mode: str,
    pkg: Optional[str],
) -> Optional[ResolvedTests]:
    """Resolve Level 2 structural heuristic test mappings for modified files."""
    matched_test_files: Set[str] = set()
    for f in files:
        p = Path(f)
        if is_test_file_path(f):
            if (root / f).is_file():
                matched_test_files.add(f)
            continue

        stem, suffix = p.stem, p.suffix
        candidates: List[Path] = [
            p.parent / f"{stem}.test{suffix}",
            p.parent / f"{stem}.spec{suffix}",
            p.parent / f"test_{stem}{suffix}",
            p.parent / "__tests__" / f"{stem}.test{suffix}",
        ]
        if p.parts and p.parts[0] == "src":
            rel_dir = Path(*p.parts[1:-1]) if len(p.parts) > 2 else Path(".")
            candidates.extend([
                Path("tests") / rel_dir / f"test_{stem}{suffix}",
                Path("tests") / rel_dir / f"{stem}.test{suffix}",
                Path("tests") / rel_dir / f"{stem}.spec{suffix}",
                Path("tests") / f"test_{stem}{suffix}",
            ])
        elif p.parts and p.parts[0] == "harness":
            rel_dir = Path(*p.parts[1:-1])
            candidates.extend([Path("tests") / rel_dir / f"test_{stem}.py", Path("tests") / f"test_{stem}.py"])
        else:
            candidates.extend([
                Path("tests") / p.parent / f"test_{stem}{suffix}",
                Path("tests") / f"test_{stem}{suffix}",
                Path("tests") / f"{stem}.test{suffix}",
            ])

        extra_exact, subpkg_cands = find_python_src_subpkg_tests(root, f)
        candidates.extend(extra_exact)
        candidates.extend(resolve_python_testpaths_candidates(root, f, py_testpaths))

        file_matched = False
        for cand in candidates:
            if (root / cand).is_file():
                matched_test_files.add(cand.as_posix())
                file_matched = True

        if not file_matched:
            for cand in subpkg_cands:
                if (root / cand).is_file():
                    matched_test_files.add(cand.as_posix())

    if not any(t.endswith(".py") for t in matched_test_files):
        py_source_files = [
            f for f in files
            if Path(f).suffix.lower() in (".py", ".pyi") and not is_test_file_path(f)  # agyis: no-mutant equivalent filter; find_python_tests_importing_modules skips non-py and test files
        ]
        if py_source_files:
            tp_dirs = collect_python_test_roots(root, py_source_files, py_testpaths)
            matched_test_files.update(
                find_python_tests_importing_modules(root, py_source_files, test_paths=tp_dirs or None)
            )
            matched_test_files.update(
                _find_tests_importing_test_named_py_sources(root, py_source_files, tp_dirs or None)
            )

    if not matched_test_files:
        return None

    sorted_tests = sorted(matched_test_files)
    quoted_tests = " ".join(shlex.quote(t) for t in sorted_tests)
    resolved_cwd: Optional[str] = None
    resolved_pkg: Optional[str] = pkg
    if any(t.endswith(".py") for t in sorted_tests):
        cmd = resolve_python_test_cmd(root, quoted_tests)
    elif any(t.endswith((".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", ".cts", ".cjs")) for t in sorted_tests):
        cmd, resolved_cwd, nested_pkg = resolve_nested_js_test_command(root, sorted_tests, pkg_data)
        resolved_pkg = pkg or nested_pkg
    elif any(t.endswith(".rs") for t in sorted_tests):
        cmd = f"{cargo_cmd} {quoted_tests}"
    elif any(t.endswith(".go") for t in sorted_tests):
        cmd = f"go test {quoted_tests}"
    else:
        cmd = build_unittest_cmd(quoted_tests)

    return ResolvedTests(
        runner_cmd=cmd, test_files=sorted_tests, source_files=files,
        tier=2, tier_name="structural", scope=mode, package=resolved_pkg,
        cwd=resolved_cwd,
    )


def _collect_shallow_tests(root: Path, directory: Path) -> List[str]:
    """Collect immediate test files inside `directory` as repo-relative POSIX paths."""
    found: List[str] = []
    if not directory.is_dir():
        return found
    try:
        for item in directory.iterdir():
            if not item.is_file():
                continue
            if item.suffix.lower() == ".py":
                if _is_python_test_filename(item.name):
                    found.append(item.relative_to(root).as_posix())
            elif is_test_file_path(item.as_posix()):
                found.append(item.relative_to(root).as_posix())
    except OSError:
        pass
    return found


def _collect_recursive_py_tests(root: Path, directory: Path) -> List[str]:
    """Recursively collect Python test files inside a nested subproject test directory."""
    found: List[str] = []
    if not directory.is_dir():
        return found
    try:
        for dirpath, dirnames, filenames in os.walk(directory):
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in (".git", "node_modules", ".venv", "__pycache__", "dist", "build")
            )
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() == ".py" and _is_python_test_filename(fname):
                    found.append(fpath.relative_to(root).as_posix())
    except OSError:
        pass
    return found


def _resolve_level3_fallback(
    root: Path,
    files: List[str],
    rust_files: List[str],
    py_testpaths: List[str],
    pkg_data: Optional[Dict[str, Any]],
    mode: str,
    pkg: Optional[str],
) -> ResolvedTests:
    """Resolve Level 3 enclosing directory, language-aware Python, or project-level fallback."""
    is_py_only = not rust_files and all(Path(f).suffix.lower() in (".py", ".pyi") for f in files)
    if not is_py_only:
        nested_fb = resolve_nested_node_fallback(root, files)
        if nested_fb is not None:
            fb_cmd, fb_cwd, fb_pkg = nested_fb
            return ResolvedTests(
                runner_cmd=fb_cmd, test_files=[], source_files=files,
                tier=3, tier_name="fallback", scope=mode, package=fb_pkg, cwd=fb_cwd,
            )

    fallback_tests: Set[str] = set()
    ancestor_test_dirs: Set[str] = set()
    seen_dirs: Set[Path] = set()
    seen_rec_dirs: Set[Path] = set()
    for f in files:
        p = Path(f)
        dirs_to_check: List[Path] = []
        if p.parts and p.parts[0] == "src":
            rel_dir = Path(*p.parts[1:-1]) if len(p.parts) > 2 else Path(".")
            dirs_to_check.append(root / "tests" / rel_dir)
            if len(p.parts) >= 4:
                dirs_to_check.append(root / "tests" / Path(*p.parts[2:-1]))
        elif p.parts and p.parts[0] == "harness":
            dirs_to_check.append(root / "tests" / Path(*p.parts[1:-1]))
        dirs_to_check.extend([root / p.parent, root / p.parent / "__tests__"])
        for d in dirs_to_check:
            if d in seen_dirs or not d.is_dir():
                continue
            seen_dirs.add(d)
            fallback_tests.update(_collect_shallow_tests(root, d))

        if p.suffix.lower() in (".py", ".pyi"):
            found_nested = False
            for anc in [p.parent, *p.parents]:
                if anc == Path("."):
                    continue
                anc_dir = root / anc
                sub_cands: List[Path] = [anc_dir / "tests", anc_dir / "test"]
                if (anc_dir / "pyproject.toml").is_file():
                    sub_cands.extend(anc_dir / tp for tp in read_pyproject_pytest_testpaths(anc_dir))
                found_in_anc = False
                for sd in sub_cands:
                    if sd in seen_rec_dirs or not sd.is_dir():
                        continue
                    seen_rec_dirs.add(sd)
                    rec_found = _collect_recursive_py_tests(root, sd)
                    if rec_found:
                        fallback_tests.update(rec_found)
                        ancestor_test_dirs.add(sd.relative_to(root).as_posix())
                        found_in_anc = True
                if found_in_anc:
                    found_nested = True
                    break
            if not found_nested:
                for tp in py_testpaths:
                    d = root / tp
                    if d in seen_dirs or not d.is_dir():
                        continue
                    seen_dirs.add(d)
                    fallback_tests.update(_collect_shallow_tests(root, d))

    if fallback_tests:
        sorted_fallback = sorted(fallback_tests)
        quoted_fallback = " ".join(shlex.quote(t) for t in sorted_fallback)
        resolved_cwd = None
        resolved_pkg = pkg
        if any(t.endswith(".py") for t in sorted_fallback):
            cmd = resolve_python_test_cmd(root, quoted_fallback)
            if (
                len(sorted_fallback) > 1
                and len(ancestor_test_dirs) == 1
                and cmd.startswith("python3 -m unittest discover -s ")
            ):
                anc_rel = next(iter(ancestor_test_dirs))
                if all(t.startswith(f"{anc_rel}/") for t in sorted_fallback):
                    cmd = f"python3 -m unittest discover -s {shlex.quote(anc_rel)}"
        else:
            cmd, resolved_cwd, nested_pkg = resolve_nested_js_test_command(root, sorted_fallback, pkg_data)
            resolved_pkg = pkg or nested_pkg
        return ResolvedTests(
            runner_cmd=cmd, test_files=sorted_fallback, source_files=files,
            tier=3, tier_name="fallback", scope=mode, package=resolved_pkg,
            cwd=resolved_cwd,
        )

    if is_py_only:
        py_cmd = resolve_python_fallback_cmd(root, py_testpaths, files=files)
        if py_cmd:
            return ResolvedTests(
                runner_cmd=py_cmd, test_files=[], source_files=files,
                tier=3, tier_name="fallback", scope=mode, package=pkg,
            )

    runner = detect_project_test_runner(root)
    if not runner:
        runner = "" if has_non_python_test_surface(root) else "python3 -m unittest discover -s tests"
    return ResolvedTests(
        runner_cmd=runner, test_files=[], source_files=files,
        tier=3, tier_name="fallback", scope=mode, package=pkg,
    )


def _build_cargo_test_cmd(
    cargo_rel: Optional[str],
    is_cargo_ws: bool,
    matched_cargo_pkg: Optional[str],
    rust_files: List[str],
    cargo_members: Dict[str, str],
) -> str:
    """Construct targeted or workspace-wide `cargo test` command for Cargo manifests."""
    cargo_manifest_arg = f" --manifest-path {cargo_rel}" if (cargo_rel and cargo_rel != "Cargo.toml") else ""
    if cargo_rel is None or not is_cargo_ws:
        return f"cargo test{cargo_manifest_arg}"
    if matched_cargo_pkg:
        return f"cargo test{cargo_manifest_arg} -p {shlex.quote(matched_cargo_pkg)}"
    touched_crates: Set[str] = set()
    has_workspace_wide_rust = False
    for rf in rust_files:
        matched_member = next(
            (cname for mrel, cname in cargo_members.items() if rf.startswith(f"{mrel}/")),
            None,
        )
        if matched_member:
            touched_crates.add(matched_member)
        else:
            has_workspace_wide_rust = True
    if touched_crates and not has_workspace_wide_rust:
        pkg_flags = " ".join(f"-p {shlex.quote(c)}" for c in sorted(touched_crates))
        return f"cargo test{cargo_manifest_arg} {pkg_flags}"
    return f"cargo test{cargo_manifest_arg} --workspace"


def resolve_affected_tests(
    repo_root: Union[Path, str, None] = None,
    modified_files: Optional[List[str]] = None,
    mode: str = "diff",
    branch: Optional[str] = None,
    pkg: Optional[str] = None,
) -> ResolvedTests:
    """
    Tiered dependency resolver (RFC-051 Phase 2 R2):
    Level 1: Native runner capabilities (vitest related, jest --findRelatedTests)
    Level 2: Structural heuristic mapping (direct test files, co-located tests, mapped tests/ dir)
    Level 3: Enclosing directory / package scope fallback
    """
    root = Path(repo_root or Path.cwd()).resolve()
    files = get_git_modified_files(cwd=root, branch=branch) if modified_files is None else list(modified_files)
    cargo_rel, is_cargo_ws, cargo_members = _discover_cargo_workspace(root)
    matched_cargo_pkg: Optional[str] = None

    if pkg:
        prefix_list = [f"packages/{pkg}/", f"apps/{pkg}/", f"{pkg}/"]
        for mrel, crate_name in cargo_members.items():
            if crate_name == pkg or Path(mrel).name == pkg or mrel == pkg:
                prefix_list.append(f"{mrel}/")
                matched_cargo_pkg = crate_name
        files = [f for f in files if any(f.startswith(p) for p in prefix_list)]

    files = [f for f in files if not is_excluded_from_mutation(root, f)]

    if not files:
        return ResolvedTests(
            runner_cmd="", test_files=[], source_files=[],
            tier=0, tier_name="empty", scope=mode, package=pkg, is_empty=True,
        )

    js_ts_exts = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".svelte", ".vue", ".html", ".css"}
    js_ts_files = [f for f in files if Path(f).suffix.lower() in js_ts_exts]
    rust_files = [
        f for f in files
        if Path(f).suffix.lower() == ".rs"
        or (Path(f).parts and Path(f).parts[0] in ("src-tauri", "native"))
        or (
            is_cargo_ws
            and Path(f).suffix.lower() not in js_ts_exts
            and (f == cargo_rel or any(f.startswith(f"{mrel}/") for mrel in cargo_members))
        )
    ]

    package_json = root / "package.json"
    pkg_data: Optional[Dict[str, Any]] = None
    has_vitest = bool(list(root.glob("vitest.config.*")))
    has_jest = bool(list(root.glob("jest.config.*")))
    try:
        if package_json.is_file():
            loaded = json.loads(package_json.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pkg_data = loaded
                deps = {**(loaded.get("dependencies") or {}), **(loaded.get("devDependencies") or {})}
                scripts = loaded.get("scripts") or {}
                if not has_vitest and ("vitest" in deps or "vitest" in str(scripts.get("test", ""))):
                    has_vitest = True
                if not has_jest and ("jest" in deps or "jest" in str(scripts.get("test", ""))):
                    has_jest = True
    except Exception:
        pass

    has_node_lock = any(
        (root / lf).is_file()
        for lf in ("pnpm-lock.yaml", ".pnpm-lock.yaml", "bun.lockb", "bun.lock", "bunfig.toml", "yarn.lock")
    )
    pm_exec = pm_exec_prefix(resolve_node_package_manager(root, pkg_data)) if (package_json.is_file() or has_node_lock) else ""

    has_cargo = cargo_rel is not None
    cargo_cmd = _build_cargo_test_cmd(cargo_rel, is_cargo_ws, matched_cargo_pkg, rust_files, cargo_members)

    level1 = _resolve_native_js_rust_tests(
        root, files, js_ts_files, rust_files, pm_exec, cargo_cmd,
        has_vitest, has_jest, has_cargo, mode, pkg,
    )
    if level1 is not None:
        return level1

    py_testpaths = read_pyproject_pytest_testpaths(root)
    level2 = _resolve_level2_structural(root, files, py_testpaths, pkg_data, cargo_cmd, mode, pkg)
    if level2 is not None:
        return level2

    return _resolve_level3_fallback(root, files, rust_files, py_testpaths, pkg_data, mode, pkg)


def is_non_interactive_context() -> bool:
    """Returns True if running in an agent, CI, or non-TTY context."""
    for env_key in (
        "CI",
        "CONTINUOUS_INTEGRATION",
        "ANTIGRAVITY",
        "ANTIGRAVITY_AGENT",
        "GEMINI_CLI",
        "AGYIS_AGENT",
    ):
        if os.environ.get(env_key, "").lower() in ("true", "1", "yes"):
            return True
    if os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip():
        return True
    if os.environ.get("DEBIAN_FRONTEND", "").lower() == "noninteractive":
        return True
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return True
    except (AttributeError, ValueError, OSError):
        return True
    return False


def inject_non_interactive_guards(
    cmd: str,
    env: Optional[Dict[str, str]] = None,
    cwd: Union[Path, str, None] = None,
) -> Tuple[str, Dict[str, str]]:
    """Guards test subshells by injecting CI=true and safe non-watch flags."""
    new_env = dict(env if env is not None else os.environ)
    new_env["CI"] = "true"
    new_env["NONINTERACTIVE"] = "true"
    return guard_package_manager_cmd(cmd.strip(), cwd=cwd), new_env
