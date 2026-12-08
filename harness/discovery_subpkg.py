# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Nested Sub-Package & Python `src/` Sub-Package Test Discovery Helpers (v1.2.11 / #159).

Leaf module (stdlib + `harness.discovery_manifest` only) providing:
- Nested Node sub-package ownership and capability detection
- Ancestor-aware Node package-manager resolution
- Subdir-relative and multi-package JS/TS runner command construction
- Python `src/<pkg>/<subpkg>/<mod>.py` -> `tests/` candidate resolution
"""

from __future__ import annotations

from pathlib import Path
import shlex
import tomllib
from typing import Any, Dict, List, Optional, Tuple

from harness.discovery_manifest import (
    NODE_LOCKFILES,
    _load_package_json,
    detect_node_runner_command,
    has_python_unittest_files,
    pm_exec_prefix,
    read_test_manifest,
    resolve_node_package_manager,
)

_ROOT_NON_PNPM_LOCKFILES = (
    "yarn.lock",
    "package-lock.json",
    "bun.lockb",
    "bun.lock",
    "bunfig.toml",
    "npm-shrinkwrap.json",
)
_PM_DIR_FLAGS = {
    "pnpm": "--dir",
    "npm": "--prefix",
    "yarn": "--cwd",
    "bun": "--cwd",
}


def has_node_test_capability(pkg_dir: Path, pkg_data: Optional[Dict[str, Any]]) -> bool:
    """Return True if `pkg_dir`/`pkg_data` declares Node test scripts, deps, or configs."""
    if isinstance(pkg_data, dict):
        scripts = pkg_data.get("scripts")
        if isinstance(scripts, dict):
            for key, val in scripts.items():
                if (key == "e2e" or str(key).startswith("test")) and str(val or "").strip():
                    return True
        raw_deps = pkg_data.get("dependencies") if isinstance(pkg_data.get("dependencies"), dict) else {}
        raw_dev = pkg_data.get("devDependencies") if isinstance(pkg_data.get("devDependencies"), dict) else {}
        deps = {**raw_deps, **raw_dev}
        if any(dep in deps for dep in ("vitest", "jest", "playwright", "@playwright/test", "mocha")):
            return True
    return any(next(pkg_dir.glob(pat), None) is not None for pat in ("vitest.config.*", "jest.config.*", "playwright.config.*"))


def find_owning_node_package(
    root: Path,
    rel_path: str,
) -> Optional[Tuple[Path, Optional[Dict[str, Any]]]]:
    """Find the innermost nested `package.json` owning `rel_path`, if it has test capability."""
    for parent in Path(rel_path).parents:
        if parent == Path("."):
            continue
        if (root / parent / "package.json").is_file():
            sub_pkg_data = _load_package_json(root / parent)
            if not (root / "package.json").is_file() or has_node_test_capability(root / parent, sub_pkg_data):
                return (parent, sub_pkg_data)
            return None
    return None


def resolve_nested_node_package_manager(
    root: Path,
    pkg_dir: Path,
    sub_pkg_data: Optional[Dict[str, Any]],
) -> str:
    """Resolve Node package manager for a nested package, walking ancestors up to `root`."""
    if isinstance(sub_pkg_data, dict):
        raw_pm = sub_pkg_data.get("packageManager")
        if isinstance(raw_pm, str) and raw_pm.strip():
            return resolve_node_package_manager(pkg_dir, sub_pkg_data)

    if any((pkg_dir / lf).is_file() for lf in NODE_LOCKFILES):
        return resolve_node_package_manager(pkg_dir, sub_pkg_data)

    root_resolved = root.resolve()
    cur = pkg_dir.parent
    while True:
        try:
            cur_resolved = cur.resolve()
        except OSError:
            break
        if not (cur_resolved == root_resolved or cur_resolved.is_relative_to(root_resolved)):
            break
        if (cur / "pnpm-workspace.yaml").is_file():
            return "pnpm"
        anc_data = _load_package_json(cur)
        if isinstance(anc_data, dict):
            raw_pm = anc_data.get("packageManager")
            if isinstance(raw_pm, str) and raw_pm.strip():
                return resolve_node_package_manager(cur, anc_data)
        if any((cur / lf).is_file() for lf in NODE_LOCKFILES):
            return resolve_node_package_manager(cur, {})
        if cur_resolved == root_resolved or cur == cur.parent:
            break
        cur = cur.parent

    return "npm"


def build_js_file_runner_cmd(
    pkg_dir: Path,
    quoted_tests: str,
    pkg_data: Optional[Dict[str, Any]],
    pm: Optional[str] = None,
) -> str:
    """Build targeted JS/TS test runner command for `pkg_dir`."""
    resolved_pm = pm or resolve_node_package_manager(pkg_dir, pkg_data)
    has_node_markers = (pkg_dir / "package.json").is_file() or any(
        (pkg_dir / lf).is_file()
        for lf in ("pnpm-lock.yaml", ".pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock", "bunfig.toml")
    )
    pm_exec = pm_exec_prefix(resolved_pm) if has_node_markers else ""

    scripts = pkg_data.get("scripts", {}) if isinstance(pkg_data, dict) and isinstance(pkg_data.get("scripts"), dict) else {}
    raw_deps = pkg_data.get("dependencies") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("dependencies"), dict) else {}
    raw_dev = pkg_data.get("devDependencies") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("devDependencies"), dict) else {}
    deps = {**raw_deps, **raw_dev}
    test_script = str(scripts.get("test", ""))

    if "@playwright/test" in deps or "playwright" in deps or any(pkg_dir.glob("playwright.config.*")):
        return f"{pm_exec}playwright test {quoted_tests}"
    if "node --test" in test_script or "node --test" in str(scripts):
        return f"node --test {quoted_tests}"
    if "tsx" in test_script:
        return f"{pm_exec}tsx --test {quoted_tests}"
    if not test_script:
        if "vitest" in deps or any(pkg_dir.glob("vitest.config.*")):
            return f"{pm_exec}vitest run {quoted_tests}"
        if "jest" in deps or any(pkg_dir.glob("jest.config.*")):
            return f"{pm_exec}jest --runInBand {quoted_tests}"
    if resolved_pm == "yarn":
        return f"yarn test {quoted_tests}"
    if resolved_pm == "bun":
        return f"bun run test -- {quoted_tests}" if (test_script and "bun test" not in test_script) else f"bun test {quoted_tests}"
    return f"{resolved_pm} test -- {quoted_tests}"


def resolve_nested_js_test_command(
    root: Path,
    sorted_tests: List[str],
    root_pkg_data: Optional[Dict[str, Any]],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Resolve JS/TS test command, optional cwd, and package name across nested packages."""
    owners: List[Tuple[str, Optional[Tuple[Path, Optional[Dict[str, Any]]]]]] = [
        (t, find_owning_node_package(root, t)) for t in sorted_tests
    ]
    if all(owner is None for _, owner in owners):
        quoted_all = " ".join(shlex.quote(t) for t in sorted_tests)
        return (build_js_file_runner_cmd(root, quoted_all, root_pkg_data), None, None)

    distinct_owners = {owner[0] if owner is not None else Path(".") for _, owner in owners}
    if len(distinct_owners) == 1:
        owner_rel, sub_pkg_data = next(owner for _, owner in owners if owner is not None)
        quoted_rel = " ".join(shlex.quote(Path(t).relative_to(owner_rel).as_posix()) for t in sorted_tests)
        pkg_dir = root / owner_rel
        pm = resolve_nested_node_package_manager(root, pkg_dir, sub_pkg_data)
        cmd = build_js_file_runner_cmd(pkg_dir, quoted_rel, sub_pkg_data, pm=pm)
        detected_pkg = (sub_pkg_data.get("name") if isinstance(sub_pkg_data, dict) else None) or owner_rel.name
        return (cmd, owner_rel.as_posix(), detected_pkg)

    groups: Dict[Path, Tuple[Optional[Dict[str, Any]], List[str]]] = {}
    for t, owner in owners:
        key = owner[0] if owner is not None else Path(".")
        data = owner[1] if owner is not None else root_pkg_data
        if key not in groups:
            groups[key] = (data, [])
        groups[key][1].append(t)

    segments: List[str] = []
    for owner_rel, (grp_data, grp_tests) in groups.items():
        if owner_rel == Path("."):
            quoted = " ".join(shlex.quote(t) for t in grp_tests)
            segments.append(build_js_file_runner_cmd(root, quoted, root_pkg_data))
            continue
        pkg_dir = root / owner_rel
        pm = resolve_nested_node_package_manager(root, pkg_dir, grp_data)
        rel_quoted = " ".join(shlex.quote(Path(t).relative_to(owner_rel).as_posix()) for t in grp_tests)
        sub_cmd = build_js_file_runner_cmd(pkg_dir, rel_quoted, grp_data, pm=pm)
        if sub_cmd.startswith(f"{pm} "):
            flag = _PM_DIR_FLAGS.get(pm, "--prefix")
            rest = sub_cmd[len(pm) + 1:]
            segments.append(f"{pm} {flag} {shlex.quote(owner_rel.as_posix())} {rest}")
        else:
            repo_quoted = " ".join(shlex.quote(t) for t in grp_tests)
            segments.append(build_js_file_runner_cmd(pkg_dir, repo_quoted, grp_data, pm=pm))

    return (" && ".join(segments), None, None)


def resolve_nested_node_fallback(
    root: Path,
    files: List[str],
) -> Optional[Tuple[str, Optional[str], str]]:
    """Resolve Level 3 nested `package.json` fallback command, cwd, and package name."""
    for f in files:
        p = Path(f)
        for parent in [p] + list(p.parents):
            if parent == Path("."):
                continue
            pkg_manifest = root / parent / "package.json"
            if not pkg_manifest.is_file():
                continue
            data = _load_package_json(root / parent)
            detected_pkg = (data.get("name") if isinstance(data, dict) else None) or parent.name
            pkg_dir = root / parent
            has_local_pm_or_lock = bool(
                isinstance(data, dict)
                and isinstance(data.get("packageManager"), str)
                and data["packageManager"].strip()
            ) or any((pkg_dir / lf).is_file() for lf in NODE_LOCKFILES)
            has_root_non_pnpm_lock = any((root / lf).is_file() for lf in _ROOT_NON_PNPM_LOCKFILES)
            if (root / "pnpm-workspace.yaml").is_file() or (not has_local_pm_or_lock and not has_root_non_pnpm_lock):
                return (f"pnpm --filter {detected_pkg} test", None, detected_pkg)
            pm = resolve_nested_node_package_manager(root, pkg_dir, data)
            cmd = detect_node_runner_command(pkg_dir) or f"{pm} test"
            return (cmd, parent.as_posix(), detected_pkg)
    return None


def read_pyproject_pytest_testpaths(root: Path) -> List[str]:
    """Read normalized relative `[tool.pytest(.ini_options)].testpaths` entries from `pyproject.toml`."""
    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.is_file():
        return []
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    tool_tbl = data.get("tool")
    if not isinstance(tool_tbl, dict):
        return []
    pytest_tbl = tool_tbl.get("pytest")
    if not isinstance(pytest_tbl, dict):
        return []
    ini_opts = pytest_tbl.get("ini_options")
    raw_tp = ini_opts.get("testpaths") if isinstance(ini_opts, dict) and "testpaths" in ini_opts else pytest_tbl.get("testpaths")
    if isinstance(raw_tp, str):
        raw_items = [raw_tp]
    elif isinstance(raw_tp, list):
        raw_items = [item for item in raw_tp if isinstance(item, str)]
    else:
        return []

    out: List[str] = []
    seen: set[str] = set()
    for item in raw_items:
        norm = item.replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.rstrip("/")
        if not norm or norm == ".":
            continue
        p = Path(norm)
        if p.is_absolute() or ".." in p.parts:
            continue
        posix = p.as_posix()
        if posix not in seen:
            seen.add(posix)
            out.append(posix)
    return out


def resolve_python_testpaths_candidates(root: Path, rel_file: str, testpaths: List[str]) -> List[Path]:
    """Return candidate test paths under configured pytest `testpaths` for a Python source file."""
    _ = root
    p = Path(rel_file)
    if p.suffix.lower() not in (".py", ".pyi"):
        return []
    stem = p.stem
    cands: List[Path] = []
    seen: set[str] = set()

    def _add(cand: Path) -> None:
        key = cand.as_posix()
        if key not in seen:
            seen.add(key)
            cands.append(cand)

    for raw_tp in testpaths:
        norm = str(raw_tp or "").replace("\\", "/").strip().rstrip("/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        tp_path = Path(norm)
        if tp_path.is_absolute() or ".." in tp_path.parts:
            continue
        _add(tp_path / f"test_{stem}.py")
        _add(tp_path / f"{stem}_test.py")
        if p.parent != Path("."):
            _add(tp_path / p.parent.name / f"test_{stem}.py")
    return cands


def find_python_src_subpkg_tests(root: Path, rel_file: str) -> Tuple[List[Path], List[Path]]:
    """Return `(exact_stem_candidates, subpkg_fallback_candidates)` for Python `src/` and sibling layouts."""
    p = Path(rel_file)
    if p.suffix.lower() not in (".py", ".pyi"):
        return ([], [])

    stem = p.stem
    exact_cands: List[Path] = []
    subpkg_cands: List[Path] = []
    _ = root  # Reserved for future root-relative layout checks.

    if p.parts and p.parts[0] == "src" and len(p.parts) >= 4:
        pkg_name = p.parts[1]
        sub_rel = Path(*p.parts[2:-1])
        exact_cands.extend([
            Path("tests") / sub_rel / f"test_{stem}.py",
            Path("tests") / sub_rel / f"{stem}_test.py",
            Path("tests") / f"{stem}_test.py",
            p.parent / f"{stem}_test.py",
        ])
        for seg in reversed(p.parts[2:-1]):
            subpkg_cands.extend([
                Path("tests") / f"test_{seg}.py",
                Path("tests") / f"{seg}_test.py",
                Path("tests") / f"test_{pkg_name}_{seg}.py",
                Path("tests") / seg / f"test_{seg}.py",
            ])
    elif p.parts and p.parts[0] == "src" and len(p.parts) == 3:
        pkg_name = p.parts[1]
        exact_cands.extend([
            Path("tests") / f"{stem}_test.py",
            p.parent / f"{stem}_test.py",
        ])
        subpkg_cands.extend([
            Path("tests") / f"test_{pkg_name}.py",
            Path("tests") / f"{pkg_name}_test.py",
        ])
    elif len(p.parts) >= 2 and p.parent.name not in {"src", "lib", "pkg", "packages", "apps", "tests", "test"}:
        subpkg_cands.extend([
            Path("tests") / f"test_{p.parent.name}.py",
            Path("tests") / f"{p.parent.name}_test.py",
        ])

    if p.parent != Path("."):
        exact_cands.extend([
            p.parent / "tests" / f"test_{stem}.py",
            p.parent / "tests" / f"{stem}_test.py",
        ])
        for anc in p.parents:
            if anc != Path(".") and anc != p.parent:
                exact_cands.extend([
                    anc / "tests" / f"test_{stem}.py",
                    anc / "tests" / f"{stem}_test.py",
                ])

    return (exact_cands, subpkg_cands)


def resolve_python_test_cmd(root: Path, quoted_tests: str) -> str:
    """Resolve `pytest` or `python3 -m unittest` command for Python test files."""
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists() or (root / "setup.cfg").exists():
        return f"pytest {quoted_tests}"
    return f"python3 -m unittest {quoted_tests}"


def resolve_python_fallback_cmd(
    root: Path,
    py_testpaths: Optional[List[str]] = None,
) -> Optional[str]:
    """Resolve Python-specific Level 3 fallback runner for Python-only diffs in polyglot repos (#163)."""
    manifest = read_test_manifest(root)
    if isinstance(manifest, dict):
        runners = manifest.get("runners")
        if isinstance(runners, dict):
            for key in ("pytest", "unittest"):
                entry = runners.get(key)
                if isinstance(entry, dict):
                    cmd = str(entry.get("diff") or "").strip() or str(entry.get("full") or "").strip()
                    if cmd:
                        return cmd

        secondary_runners = manifest.get("secondary_runners")
        if isinstance(secondary_runners, list):
            for sec in secondary_runners:
                if not isinstance(sec, dict):
                    continue
                tf = str(sec.get("test_framework") or "").strip().lower()
                mt = str(sec.get("manifest_type") or "").strip()
                if tf in ("pytest", "unittest") or mt in ("pyproject.toml", "pytest.ini", "setup.cfg", "setup.py"):
                    cmd = (
                        str(sec.get("diff") or "").strip()
                        or str(sec.get("full") or "").strip()
                        or str(sec.get("command") or "").strip()
                    )
                    if cmd:
                        return cmd

    if (root / "pyproject.toml").is_file() or (root / "pytest.ini").is_file() or (root / "setup.cfg").is_file():
        tps = py_testpaths if py_testpaths is not None else read_pyproject_pytest_testpaths(root)
        existing_tps = [tp for tp in tps if (root / tp).is_dir()]
        if existing_tps:
            return f"pytest {' '.join(shlex.quote(tp) for tp in existing_tps)}"
        return "pytest"

    if has_python_unittest_files(root / "tests"):
        return "python3 -m unittest discover -s tests"

    return None
