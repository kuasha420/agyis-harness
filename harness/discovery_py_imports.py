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
import shutil
import sys
from typing import List, Mapping, Optional, Sequence, Set, Tuple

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
        if p.suffix in (".py", ".pyi"):
            if name.startswith("_") or name == "conftest.py":
                return False
            if "helpers" in p.parts[:-1]:
                return False
            return True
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


_WIN_SAFE_UNQUOTED_RE = re.compile(r"[A-Za-z0-9_./:-]+")
_WIN_FORBIDDEN_QUOTE_CHARS = ("\r", "\n", "\x00", '"', "%", "!")


def _quote_shell_arg(arg: str) -> str:
    """Quote a single shell argument for the active platform (`cmd.exe` vs POSIX)."""
    if sys.platform != "win32":
        return shlex.quote(arg)
    if arg == "":
        return '""'
    if any(ch in arg for ch in _WIN_FORBIDDEN_QUOTE_CHARS):
        raise ValueError(f"Unsafe cmd.exe character in shell argument: {arg!r}")
    if _WIN_SAFE_UNQUOTED_RE.fullmatch(arg):
        return arg
    escaped = re.sub(r"(\\+)$", r"\1\1", arg)
    return f'"{escaped}"'


def build_unittest_cmd(quoted_tests: str) -> str:
    """Build a `python3 -m unittest` command, using `discover -s <dir> -p <file>` for non-importable paths."""
    try:
        paths = shlex.split(quoted_tests)
    except ValueError:
        paths = quoted_tests.split()
    if not paths:
        return "python3 -m unittest"

    if all(_is_unittest_importable_path(tp) for tp in paths):
        if sys.platform == "win32":
            return "python3 -m unittest " + " ".join(_quote_shell_arg(p) for p in paths)
        return f"python3 -m unittest {quoted_tests}"

    segments: List[str] = []
    normal_batch: List[str] = []

    def _flush_normal() -> None:
        if normal_batch:
            segments.append("python3 -m unittest " + " ".join(_quote_shell_arg(p) for p in normal_batch))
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
            f"python3 -m unittest discover -s {_quote_shell_arg(start_dir)} -p {_quote_shell_arg(p.name)}"
        )
    _flush_normal()
    return " && ".join(segments)


_PYTEST_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+pytest\b|import\s+(?:[^\n#]*,\s*)?pytest\b)",
    re.MULTILINE,
)
_PYTEST_SKIP_VALUE_FLAGS = frozenset({"-k", "-m", "-c", "-o", "--maxfail", "--tb", "--rootdir", "--override-ini"})
_PYTEST_SHELL_META_TOKENS = frozenset({";", "|", "||", "&", "&&", ">", ">>", "<", "<<", "`"})
_PYTEST_DIR_SCAN_CAP = 2000


def _pytest_file_imports_pytest(cwd: Path, rel_or_abs: str) -> bool:
    p = Path(rel_or_abs)
    fpath = p if p.is_absolute() else (cwd / p)
    if not fpath.is_file():
        return False
    try:
        return bool(_PYTEST_IMPORT_RE.search(fpath.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def _pytest_dir_requires_pytest(start_path: Path) -> bool:
    """Return True if `start_path` contains conftest.py, pytest-importing tests, or exceeds scan cap."""
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(start_path):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS]
        for fname in filenames:
            if fname == "conftest.py":
                return True
            if not _is_python_test_filename(fname):
                continue
            scanned += 1
            if scanned > _PYTEST_DIR_SCAN_CAP:
                return True
            fpath = Path(dirpath) / fname
            try:
                if _PYTEST_IMPORT_RE.search(fpath.read_text(encoding="utf-8", errors="replace")):
                    return True
            except OSError:
                return True
    return False


def _has_shell_metacharacters(segment: str) -> bool:
    """Return True if a command segment contains forbidden shell metacharacters."""
    try:
        lexer = shlex.shlex(segment, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return True
    return any(tok in _PYTEST_SHELL_META_TOKENS or "$(" in tok or "`" in tok for tok in tokens)


def _translate_single_pytest_segment(
    segment: str,
    cwd: Path,
    eff_path: Optional[str],
    python_executable: Optional[str],
) -> str:
    if _has_shell_metacharacters(segment):
        return segment
    try:
        tokens = shlex.split(segment)
    except ValueError:
        return segment
    if not tokens:
        return segment
    head = tokens[0]
    if Path(head).name.lower() not in ("pytest", "pytest.exe"):
        return segment
    if shutil.which(head, path=eff_path):
        return segment

    venv_candidates: List[Path] = []
    if sys.platform == "win32":
        venv_candidates.extend(
            [
                Path(cwd) / ".venv" / "Scripts" / "pytest.exe",
                Path(cwd) / ".venv" / "Scripts" / "pytest.cmd",
            ]
        )
        if python_executable:
            py_parent = Path(python_executable).parent
            venv_candidates.extend(
                [
                    py_parent / "pytest.exe",
                    py_parent / "Scripts" / "pytest.exe",
                    py_parent / "pytest.cmd",
                ]
            )
        for cand in venv_candidates:
            if cand.is_file():
                try:
                    return " ".join([_quote_shell_arg(str(cand))] + [_quote_shell_arg(t) for t in tokens[1:]])
                except ValueError:
                    return segment
    else:
        venv_candidates.append(Path(cwd) / ".venv" / "bin" / "pytest")
        if python_executable:
            venv_candidates.append(Path(python_executable).parent / "pytest")
        for cand in venv_candidates:
            if cand.is_file() and os.access(str(cand), os.X_OK):
                return " ".join([_quote_shell_arg(str(cand))] + [_quote_shell_arg(t) for t in tokens[1:]])

    py_targets: List[str] = []
    dir_targets: List[str] = []
    fail_fast = False
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-x", "--exitfirst", "--maxfail=1"):
            fail_fast = True
        elif tok == "--maxfail" and i + 1 < len(tokens):
            if tokens[i + 1] == "1":
                fail_fast = True
            i += 1
        elif tok.startswith(("--tb=", "--maxfail=")) or tok in ("-q", "-v", "-vv"):
            pass
        elif tok in _PYTEST_SKIP_VALUE_FLAGS or tok.startswith("-"):
            return segment
        elif tok.endswith(".py"):
            py_targets.append(tok)
        else:
            cand_dir = Path(tok) if Path(tok).is_absolute() else (Path(cwd) / tok)
            if cand_dir.is_dir():
                dir_targets.append(tok)
            else:
                return segment
        i += 1

    try:
        py_q = _quote_shell_arg(python_executable) if python_executable else "python3"
        if py_targets and not dir_targets:
            if any(_pytest_file_imports_pytest(cwd, tp) for tp in py_targets):
                return segment
            raw_ut = build_unittest_cmd(" ".join(shlex.quote(tp) for tp in py_targets))
            out_segs: List[str] = []
            prefix = "python3 -m unittest"
            for ut_seg in raw_ut.split(" && "):
                if ut_seg.startswith(prefix):
                    rest = ut_seg[len(prefix):]
                    if fail_fast:
                        if rest.startswith(" discover "):
                            ut_seg = f"{py_q} -m unittest{rest} -f"
                        else:
                            ut_seg = f"{py_q} -m unittest -f{rest}"
                    else:
                        ut_seg = f"{py_q} -m unittest{rest}"
                out_segs.append(ut_seg)
            return " && ".join(out_segs)

        if not py_targets and len(dir_targets) <= 1:
            start_dir = dir_targets[0] if dir_targets else "tests"
            start_path = Path(start_dir) if Path(start_dir).is_absolute() else (Path(cwd) / start_dir)
            if not start_path.is_dir() or _pytest_dir_requires_pytest(start_path):
                return segment
            ff = " -f" if fail_fast else ""
            return f"{py_q} -m unittest discover -s {_quote_shell_arg(start_dir)}{ff}"
    except ValueError:
        return segment

    return segment


def resolve_runnable_pytest_fallback_cmd(
    cmd: str,
    cwd: Path,
    env: Optional[Mapping[str, str]] = None,
    python_executable: Optional[str] = None,
) -> str:
    """Translate unavailable `pytest` command segments to venv pytest or stdlib `unittest`."""
    raw = str(cmd or "").strip()
    if not raw or "pytest" not in raw:
        return cmd
    eff_path = env.get("PATH", "") if env is not None else os.environ.get("PATH", "")
    return " && ".join(
        _translate_single_pytest_segment(seg.strip(), Path(cwd), eff_path, python_executable)
        for seg in raw.split(" && ")
    )
