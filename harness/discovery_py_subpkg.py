# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Python Sub-Package, `testpaths`, and Nested Runner Discovery Helpers.

Leaf module (`harness.discovery_manifest` + `harness.discovery_py_imports` only)
providing Python `src/`, nested subproject `tests/`, `pyproject.toml` `testpaths`,
and pytest/unittest command resolution.
"""

from __future__ import annotations

from pathlib import Path
import re
import shlex
import tomllib
from typing import List, Optional, Set, Tuple

from harness.discovery_manifest import has_python_unittest_files, read_test_manifest
from harness.discovery_py_imports import build_unittest_cmd

_PYTEST_IMPORT_RE = re.compile(r"^\s*(?:import\s+pytest\b|from\s+pytest\b)", re.MULTILINE)
_GENERIC_CONTAINER_NAMES = frozenset({"src", "lib", "pkg", "packages", "apps", "tests", "test"})
_PYTEST_CONFIG_FILES = ("pyproject.toml", "pytest.ini", "setup.cfg")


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


def collect_python_test_roots(
    root: Path,
    py_files: List[str],
    py_testpaths: List[str],
) -> List[Path]:
    """Collect root and nested subproject Python test directories for `py_files`."""
    roots: List[Path] = []
    seen: Set[Path] = set()

    def _add_dir(cand: Path) -> None:
        if not cand.is_dir():
            return
        try:
            res = cand.resolve()
        except OSError:
            return
        if res not in seen:
            seen.add(res)
            roots.append(cand)

    if py_testpaths:
        for tp in py_testpaths:
            _add_dir(root / tp)
    else:
        _add_dir(root / "tests")

    for f in py_files:
        p = Path(f)
        for anc in [p.parent, *p.parents]:
            if anc == Path("."):
                continue
            _add_dir(root / anc / "tests")
            _add_dir(root / anc / "test")
            if (root / anc / "pyproject.toml").is_file():
                for sub_tp in read_pyproject_pytest_testpaths(root / anc):
                    _add_dir(root / anc / sub_tp)
    return roots


def find_python_src_subpkg_tests(root: Path, rel_file: str) -> Tuple[List[Path], List[Path]]:
    """Return `(exact_stem_candidates, subpkg_fallback_candidates)` for Python `src/` and sibling layouts."""
    p = Path(rel_file)
    if p.suffix.lower() not in (".py", ".pyi"):
        return ([], [])

    stem = p.stem
    exact_cands: List[Path] = []
    subpkg_cands: List[Path] = []
    _ = root  # Reserved for future root-relative layout checks.

    src_idx = next((i for i, part in enumerate(p.parts[:-2]) if part == "src"), None)
    if src_idx is not None:
        proj_root = Path(*p.parts[:src_idx]) if src_idx > 0 else Path(".")
        tests_root = proj_root / "tests"
        pkg_name = p.parts[src_idx + 1]
        if len(p.parts) - src_idx >= 4:
            sub_rel = Path(*p.parts[src_idx + 2 : -1])
            exact_cands.extend([
                tests_root / sub_rel / f"test_{stem}.py",
                tests_root / sub_rel / f"{stem}_test.py",
                tests_root / f"{stem}_test.py",
                p.parent / f"{stem}_test.py",
            ])
            for seg in reversed(p.parts[src_idx + 2 : -1]):
                subpkg_cands.extend([
                    tests_root / f"test_{seg}.py",
                    tests_root / f"{seg}_test.py",
                    tests_root / f"test_{pkg_name}_{seg}.py",
                    tests_root / seg / f"test_{seg}.py",
                ])
        else:
            exact_cands.extend([
                tests_root / f"{stem}_test.py",
                p.parent / f"{stem}_test.py",
            ])
            subpkg_cands.extend([
                tests_root / f"test_{pkg_name}.py",
                tests_root / f"{pkg_name}_test.py",
            ])
    elif len(p.parts) >= 2 and p.parent.name not in _GENERIC_CONTAINER_NAMES:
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
                sub_rel = p.parent.relative_to(anc)
                exact_cands.extend([
                    anc / "tests" / sub_rel / f"test_{stem}.py",
                    anc / "tests" / sub_rel / f"{stem}_test.py",
                    anc / "tests" / f"test_{stem}.py",
                    anc / "tests" / f"{stem}_test.py",
                ])
                for seg in reversed(sub_rel.parts):
                    if seg not in _GENERIC_CONTAINER_NAMES:
                        subpkg_cands.extend([
                            anc / "tests" / f"test_{seg}.py",
                            anc / "tests" / f"{seg}_test.py",
                            anc / "tests" / seg / f"test_{seg}.py",
                        ])

    return (exact_cands, subpkg_cands)


def _has_pytest_config_in_tree(root: Path, quoted_tests: str) -> bool:
    """Return True if repo root, test ancestors, or test imports indicate pytest."""
    if any((root / cfg).exists() for cfg in (*_PYTEST_CONFIG_FILES, "conftest.py")):
        return True
    try:
        test_tokens = shlex.split(quoted_tests)
    except ValueError:
        test_tokens = quoted_tests.split()
    for raw in test_tokens:
        p = Path(raw)
        if p.is_absolute():
            continue
        for anc in [p.parent, *p.parents]:
            if anc == Path("."):
                continue
            if any((root / anc / cfg).exists() for cfg in (*_PYTEST_CONFIG_FILES, "conftest.py")):
                return True
        fpath = root / p
        if fpath.is_file():
            try:
                if _PYTEST_IMPORT_RE.search(fpath.read_text(encoding="utf-8", errors="replace")):
                    return True
            except OSError:
                pass
    return False


def resolve_python_test_cmd(root: Path, quoted_tests: str) -> str:
    """Resolve `pytest` or `python3 -m unittest` command for Python test files."""
    if _has_pytest_config_in_tree(root, quoted_tests):
        return f"pytest {quoted_tests}"
    return build_unittest_cmd(quoted_tests)


def resolve_python_fallback_cmd(
    root: Path,
    py_testpaths: Optional[List[str]] = None,
    files: Optional[List[str]] = None,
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

    if any((root / cfg).is_file() for cfg in _PYTEST_CONFIG_FILES):
        tps = py_testpaths if py_testpaths is not None else read_pyproject_pytest_testpaths(root)
        existing_tps = [tp for tp in tps if (root / tp).is_dir()]
        if existing_tps:
            return f"pytest {' '.join(shlex.quote(tp) for tp in existing_tps)}"
        return "pytest"

    if files:
        for f in files:
            for anc in [Path(f).parent, *Path(f).parents]:
                if anc == Path("."):
                    continue
                anc_dir = root / anc
                if any((anc_dir / cfg).is_file() for cfg in _PYTEST_CONFIG_FILES):
                    sub_tps = read_pyproject_pytest_testpaths(anc_dir)
                    existing_sub = [(anc / tp).as_posix() for tp in sub_tps if (anc_dir / tp).is_dir()]
                    if existing_sub:
                        return f"pytest {' '.join(shlex.quote(tp) for tp in existing_sub)}"
                    if (anc_dir / "tests").is_dir():
                        return f"pytest {shlex.quote((anc / 'tests').as_posix())}"
                    return f"pytest {shlex.quote(anc.as_posix())}"
                for tname in ("tests", "test"):
                    if has_python_unittest_files(anc_dir / tname):
                        return f"python3 -m unittest discover -s {shlex.quote((anc / tname).as_posix())}"

    if has_python_unittest_files(root / "tests"):
        return "python3 -m unittest discover -s tests"

    return None
