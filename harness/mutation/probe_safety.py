# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Crash-safety backup registry, repo containment, canonical diff parser, and shell=False runner."""

from __future__ import annotations

import atexit
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from harness.discovery_py_imports import resolve_runnable_pytest_fallback_cmd
from harness.discovery_subpkg import is_ambient_declaration_file
from harness.utils.git import find_git_root

# Active file backups for crash safety: maps absolute Path -> original file text
MAX_ACTIVE_BACKUPS = 128
MAX_SIGNAL_HANDLERS = 32
ACTIVE_BACKUPS: Dict[Path, str] = {}
_SAFETY_HANDLERS_INSTALLED = False
_SAFETY_LOCK = threading.Lock()
_PREV_SIGNAL_HANDLERS: Dict[int, Any] = {}

MUTATABLE_EXTENSIONS: Set[str] = {".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go"}
_SHELL_FORBIDDEN_TOKENS = frozenset({";", "|", "||", "&", ">", ">>", "<", "<<", "`"})
_MAX_BASELINE_CACHE = 64
DEFAULT_BASELINE_TIMEOUT_SEC: float = 60.0
DEFAULT_WALLCLOCK_BUDGET_SEC: float = 90.0
MIN_AUTO_MUTANT_TIMEOUT_SEC: float = 10.0
AUTO_MUTANT_TIMEOUT_MULTIPLIER: float = 3.0

PRAGMA_PATTERN = re.compile(r"(?:#|//)\s*(?:agyis:\s*no-mutant|no-mutant:)", re.IGNORECASE)
TYPE_ANNOTATION_ONLY = re.compile(
    r"^\s*[a-zA-Z_][a-zA-Z0-9_]*\s*:\s*[A-Za-z_][A-Za-z0-9_.\[\]\s,|]*\s*;?\s*(?:#.*|//.*)?$"
)
_JS_REQUIRE_RE = re.compile(r"^(?:(?:const|let|var)\s+[^=]+=\s*)?require\s*\(")
_DIFF_FILE_PAT = re.compile(r"^diff --git a/(.+?) b/(.+?)$")
_HUNK_PAT = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass
class MutationCandidate:
    """A target code line identified from a diff hunk."""
    file_path: str
    line_number: int
    content: str


_TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__", "spec", "specs"})
_SOURCE_ROOT_NAMES = frozenset({"harness", "pipeline", "server", "src", "lib", "app", "pkg"})
_GENERATED_BUILD_DIRS: frozenset[str] = frozenset({
    "dist",
    "build",
    "out",
    ".next",
    ".nuxt",
    ".output",
    ".svelte-kit",
    "coverage",
    "node_modules",
    "target",
})
_GENERATED_BUNDLE_SUFFIXES: Tuple[str, ...] = (
    ".min.js",
    ".min.mjs",
    ".min.cjs",
    ".bundle.js",
    ".bundle.mjs",
    ".bundle.cjs",
    ".chunk.js",
    ".chunk.mjs",
    ".cjs",
)
MAX_MUTABLE_LINE_LENGTH: int = 2000


def is_generated_build_artifact(path_str: str) -> bool:
    """Returns True when path_str resides under a generated build directory or is a minified/bundled file."""
    norm = str(path_str or "").replace("\\", "/").strip()
    if not norm:
        return False
    parts = [part for part in norm.split("/") if part and part != "."]
    if not parts:
        return False
    parent_parts = parts[:-1]
    if any(part.lower() in _GENERATED_BUILD_DIRS for part in parent_parts):
        return True
    filename = parts[-1].lower()
    return filename.endswith(_GENERATED_BUNDLE_SUFFIXES)


def resolve_primary_git_worktree_root(git_root: Path) -> Optional[Path]:
    """Resolve the primary checkout root when `git_root/.git` is a linked-worktree pointer file."""
    try:
        ws = Path(git_root).resolve()
        git_entry = ws / ".git"
        if not git_entry.is_file():
            return None
        content = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        m = re.match(r"^gitdir:\s*(.+)$", content, re.MULTILINE)
        if not m:
            return None
        raw_gitdir = m.group(1).strip()
        gitdir_path = Path(raw_gitdir)
        gitdir_path = gitdir_path.resolve() if gitdir_path.is_absolute() else (ws / gitdir_path).resolve()

        commondir_file = gitdir_path / "commondir"
        if commondir_file.is_file():
            cd_content = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
            cd_path = Path(cd_content)
            common_gitdir = cd_path.resolve() if cd_path.is_absolute() else (gitdir_path / cd_path).resolve()
        elif "worktrees" in gitdir_path.parts:
            common_gitdir = gitdir_path.parent.parent
        else:
            common_gitdir = gitdir_path

        if common_gitdir.name == ".git":
            primary_root = common_gitdir.parent
            if primary_root != ws and primary_root.is_dir():
                return primary_root
    except OSError:
        return None
    return None


def iter_repo_onboarding_roots(repo_root: Path) -> List[Path]:
    """Return deduplicated candidate roots from `repo_root` up to `git_root` plus linked-worktree primary root."""
    try:
        root_res = Path(repo_root).resolve()
    except OSError:
        root_res = Path(repo_root)
    if root_res.is_file():
        root_res = root_res.parent

    git_root = find_git_root(root_res)
    roots: List[Path] = []
    seen: Set[Path] = set()

    def _add(p: Path) -> None:
        if p not in seen:
            seen.add(p)
            roots.append(p)

    if git_root is not None:
        curr = root_res
        while True:
            _add(curr)
            if curr == git_root or curr.parent == curr:
                break
            curr = curr.parent
        _add(git_root)
        primary_root = resolve_primary_git_worktree_root(git_root)
        if primary_root is not None:
            _add(primary_root)
    else:
        _add(root_res)

    return roots


def is_test_file(path_str: str) -> bool:
    """Checks whether a relative or absolute path represents a test file."""
    p = Path(path_str)
    parent_parts = p.parts[:-1]
    if any(part in _TEST_DIR_NAMES for part in parent_parts):
        return True
    name = p.name
    if name.startswith("test_"):
        return not any(part in _SOURCE_ROOT_NAMES for part in parent_parts)
    return name.endswith(
        ("_test.py", "_test.rs", "_test.go", ".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx", ".test.js", ".spec.js")
    )


def is_merge_in_progress(repo_root: Path) -> bool:
    """Return True if a git merge commit is currently in progress (`MERGE_HEAD` exists)."""
    root = Path(repo_root)
    git_dir = root / ".git"
    if git_dir.is_dir() and (git_dir / "MERGE_HEAD").is_file():
        return True
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--git-path", "MERGE_HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            raw = proc.stdout.strip()
            if raw:
                cand = Path(raw)
                merge_head = cand if cand.is_absolute() else (root / cand)
                return merge_head.is_file()
    except (subprocess.SubprocessError, OSError):
        pass
    return False


def has_no_mutant_pragma(line: str) -> bool:
    """Checks whether a line contains '# agyis: no-mutant' or '# no-mutant:'."""
    return bool(PRAGMA_PATTERN.search(line))


def is_arid_line(line: str) -> bool:
    """Checks whether a line is non-logic arid code (imports, types, comments, docstrings, logs)."""
    s = line.strip()
    if not s:
        return True
    if s.startswith(("#", "//", "/*", "*/", "* ")) or s == "*":
        return True
    if s.startswith('"""') or s.startswith("'''"):
        return True
    if s.startswith(("import ", "from ", "use ")) or _JS_REQUIRE_RE.match(s):
        return True
    if s.startswith(("type ", "interface ", "typedef ")) or TYPE_ANNOTATION_ONLY.match(s):
        return True
    if s.startswith(("print(", "console.log(", "console.error(", "console.warn(")):
        return True
    if re.match(r"^(?:logger|logging|log|console)\.(?:debug|info|warning|warn|error|critical|exception|log|trace)\b", s):
        return True
    return bool(re.match(r"^sys\.(?:stdout|stderr)\.write\(", s))


def register_backup(path: Path, original_content: str) -> None:
    """Thread-safely registers an original file backup prior to mutation."""
    with _SAFETY_LOCK:
        if path not in ACTIVE_BACKUPS and len(ACTIVE_BACKUPS) >= MAX_ACTIVE_BACKUPS:
            ACTIVE_BACKUPS.pop(next(iter(ACTIVE_BACKUPS)))
        ACTIVE_BACKUPS[path] = original_content


def clear_backup(path: Path) -> None:
    """Thread-safely removes an original file backup after restoration."""
    with _SAFETY_LOCK:
        ACTIVE_BACKUPS.pop(path, None)


def _restore_all_backups_unlocked() -> None:
    """Restores active backups without acquiring _SAFETY_LOCK (signal-handler safe)."""
    items = list(ACTIVE_BACKUPS.items())
    ACTIVE_BACKUPS.clear()
    for path, original_content in items:
        try:
            if not path.is_symlink() and path.exists():
                path.write_text(original_content, encoding="utf-8")
        except OSError as exc:
            try:
                sys.stderr.write(f"[!] Warning: Failed to restore backup for {path}: {exc}\n")
            except OSError:
                pass


def _restore_all_backups() -> None:
    """Restores all active in-memory backups to disk on normal shutdown."""
    with _SAFETY_LOCK:
        _restore_all_backups_unlocked()


def _sig_handler(signum: int, frame: Any) -> None:
    """Signal trap for SIGINT and SIGTERM: restores backups lock-free and chains prior handler."""
    _restore_all_backups_unlocked()
    prev = _PREV_SIGNAL_HANDLERS.get(signum)
    if callable(prev):
        prev(signum, frame)
        return
    if prev == signal.SIG_IGN:
        return
    sys.exit(128 + signum)


def _install_safety_handlers() -> None:
    """Installs atexit and signal traps for hermetic crash recovery while preserving prior handlers."""
    global _SAFETY_HANDLERS_INSTALLED
    with _SAFETY_LOCK:
        if _SAFETY_HANDLERS_INSTALLED:
            return
        atexit.register(_restore_all_backups)
        try:
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGINT, signal.SIGTERM):
                    if sig not in _PREV_SIGNAL_HANDLERS and len(_PREV_SIGNAL_HANDLERS) >= MAX_SIGNAL_HANDLERS:
                        _PREV_SIGNAL_HANDLERS.pop(next(iter(_PREV_SIGNAL_HANDLERS)))
                    _PREV_SIGNAL_HANDLERS[sig] = signal.getsignal(sig)
                    signal.signal(sig, _sig_handler)
        except (ValueError, AttributeError):
            pass
        _SAFETY_HANDLERS_INSTALLED = True


def resolve_repo_target(repo_root: Path, rel_or_abs: str | Path) -> Optional[Path]:
    """Resolves a target file strictly inside repo_root, rejecting symlinks and path traversal."""
    root_res = Path(repo_root).resolve()
    raw = Path(rel_or_abs)
    candidate = raw if raw.is_absolute() else (root_res / raw)
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(root_res) or not resolved.is_file():
        return None
    return resolved


def _parse_targeted_test_segments(cmd: str) -> List[List[str]]:
    """Lex and validate a targeted test command into shell=False argv segments."""
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    tokens = list(lexer)
    if not tokens:
        raise ValueError("Empty test command")

    segments: List[List[str]] = []
    curr: List[str] = []
    for tok in tokens:
        if tok == "&&":
            if not curr:
                raise ValueError(f"Malformed && chain in test command: {cmd}")
            segments.append(curr)
            curr = []
        elif tok in _SHELL_FORBIDDEN_TOKENS or "$(" in tok:
            raise ValueError(f"Unsupported shell metacharacter '{tok}' in command: {cmd}")
        else:
            curr.append(tok)
    if curr:
        segments.append(curr)
    return segments


def run_targeted_test_cmd(
    cmd: str,
    env: Dict[str, str],
    cwd: Path,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    """Executes a targeted test command with shell=False, supporting unquoted && chains safely."""
    segments = _parse_targeted_test_segments(cmd)
    resolved_cmd = resolve_runnable_pytest_fallback_cmd(
        cmd,
        cwd=cwd,
        env=env,
        python_executable=sys.executable,
    )
    if resolved_cmd != cmd:
        segments = _parse_targeted_test_segments(resolved_cmd)

    deadline = time.monotonic() + timeout
    last_proc: Optional[subprocess.CompletedProcess[str]] = None
    for argv in segments:
        if sys.platform == "win32" and argv and argv[0] in ("python3", "python"):
            argv = [sys.executable, *argv[1:]]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(cmd=argv, timeout=timeout)
        last_proc = subprocess.run(
            argv,
            shell=False,
            env=env,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=remaining,
        )
        if last_proc.returncode != 0:
            return last_proc

    assert last_proc is not None
    return last_proc


def resolve_mutation_timeouts(
    timeout_sec: Optional[float],
    baseline_timeout_sec: Optional[float] = None,
    baseline_elapsed: Optional[float] = None,
) -> Tuple[float, float]:
    """Resolve `(baseline_timeout_sec, mutant_timeout_sec)` with env override and auto-scaling."""
    resolved_timeout = timeout_sec
    if resolved_timeout is None:
        raw_env = os.environ.get("AGYIS_MUTATION_TIMEOUT", "").strip()
        if raw_env:
            try:
                parsed = float(raw_env)
                if math.isfinite(parsed) and parsed > 0:
                    resolved_timeout = parsed
            except ValueError:
                pass

    if resolved_timeout is not None:
        base_t = baseline_timeout_sec if baseline_timeout_sec is not None else resolved_timeout
        return (base_t, resolved_timeout)

    base_t = baseline_timeout_sec if baseline_timeout_sec is not None else DEFAULT_BASELINE_TIMEOUT_SEC
    mut_t = max(MIN_AUTO_MUTANT_TIMEOUT_SEC, (baseline_elapsed or 0.0) * AUTO_MUTANT_TIMEOUT_MULTIPLIER)
    return (base_t, mut_t)


def resolve_exec_cwd(repo_root: Path, rel_cwd: Optional[str]) -> Path:
    """Resolve optional sub-package `rel_cwd` strictly inside `repo_root`."""
    root_res = Path(repo_root).resolve()
    if not rel_cwd:
        return root_res
    try:
        cand = (root_res / rel_cwd).resolve()
    except OSError:
        return root_res
    if cand.is_relative_to(root_res) and cand.is_dir():
        return cand
    return root_res


def check_baseline_timed(
    cache: Dict[str, Tuple[bool, str, float]],
    clean_cmd: str,
    guarded_env: Dict[str, str],
    exec_cwd: Path,
    timeout_sec: float,
) -> Tuple[bool, str, float]:
    """Run and cache (bounded to 64 entries) a timed pre-mutation baseline verification."""
    key = f"{exec_cwd.resolve()}\0{clean_cmd}"
    if key in cache:
        return cache[key]
    t0 = time.monotonic()
    try:
        base_proc = run_targeted_test_cmd(clean_cmd, guarded_env, exec_cwd, timeout=timeout_sec)
        elapsed = time.monotonic() - t0
        outcome = (
            (True, "", elapsed)
            if base_proc.returncode == 0
            else (False, f"Baseline test failed (exit {base_proc.returncode}) before mutation: {clean_cmd}", elapsed)
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        outcome = (
            False,
            f"Baseline test timed out after {timeout_sec:g}s before mutation: {exc} (Tip: pass --timeout SECONDS or set AGYIS_MUTATION_TIMEOUT)",
            elapsed,
        )
    except (OSError, ValueError) as exc:
        elapsed = time.monotonic() - t0
        outcome = (False, f"Baseline test error before mutation: {exc}", elapsed)
    if len(cache) >= _MAX_BASELINE_CACHE:
        cache.pop(next(iter(cache)))
    cache[key] = outcome
    return outcome


def check_baseline_cached(
    cache: Dict[str, Tuple[bool, str]],
    clean_cmd: str,
    guarded_env: Dict[str, str],
    repo_root: Path,
    timeout_sec: float,
) -> Tuple[bool, str]:
    """Runs and caches (bounded to 64 entries) a pre-mutation baseline test verification."""
    if clean_cmd in cache:
        return cache[clean_cmd]
    try:
        base_proc = run_targeted_test_cmd(clean_cmd, guarded_env, repo_root, timeout=timeout_sec)
        outcome = (
            (True, "")
            if base_proc.returncode == 0
            else (False, f"Baseline test failed (exit {base_proc.returncode}) before mutation: {clean_cmd}")
        )
    except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
        outcome = (False, f"Baseline test error before mutation: {exc}")
    if len(cache) >= _MAX_BASELINE_CACHE:
        cache.pop(next(iter(cache)))
    cache[clean_cmd] = outcome
    return outcome


def _iter_diff_added_lines(
    diff_text: str,
    skip_file_fn: Optional[Callable[[str], bool]] = None,
) -> Iterator[Tuple[str, Optional[int], str]]:
    """Yields (file_path, line_number_or_None_for_file_header, content) across unified diffs."""
    current_file: Optional[str] = None
    current_line = 0
    in_hunk = False
    skip_current_file = False  # agyis: no-mutant equivalent init; overwritten on every file header before in_hunk becomes True

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            m_file = _DIFF_FILE_PAT.match(raw_line)
            if m_file:
                current_file = m_file.group(2)
                in_hunk = False
                skip_current_file = bool(skip_file_fn(current_file)) if skip_file_fn is not None else False
                if not skip_current_file:
                    yield (current_file, None, "")
                continue
        if raw_line.startswith("+++ "):
            path_part = raw_line[4:].strip()
            if path_part.startswith("b/"):
                path_part = path_part[2:]
            in_hunk = False
            if path_part and path_part != "/dev/null":
                current_file = path_part
                skip_current_file = bool(skip_file_fn(current_file)) if skip_file_fn is not None else False
                if not skip_current_file:
                    yield (current_file, None, "")
            else:
                current_file = None
                skip_current_file = True
            continue
        if skip_current_file:
            continue
        if raw_line.startswith("@@ "):
            m_hunk = _HUNK_PAT.match(raw_line)
            if m_hunk:
                current_line = int(m_hunk.group(1))
                in_hunk = True
                continue
        if in_hunk and current_file:
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                yield (current_file, current_line, raw_line[1:])
                current_line += 1
            elif raw_line.startswith(" "):
                current_line += 1


def parse_diff_lines(diff_text: str) -> Dict[str, Set[int]]:
    """Parses unified diff text into {relative_file_path: {1-indexed added line numbers}}."""
    modified: Dict[str, Set[int]] = {}
    for file_path, line_no, _ in _iter_diff_added_lines(diff_text):
        bucket = modified.setdefault(file_path, set())
        if line_no is not None:
            bucket.add(line_no)
    return modified


def extract_diff_mutation_candidates(diff_text: str) -> List[MutationCandidate]:
    """Extracts candidate modified lines from a unified git diff, filtering build/arid/test/declaration/pragma lines."""
    def _should_skip_file(file_path: str) -> bool:
        return (
            is_generated_build_artifact(file_path)
            or Path(file_path).suffix not in MUTATABLE_EXTENSIONS
            or is_test_file(file_path)
            or is_ambient_declaration_file(file_path)
        )

    candidates: List[MutationCandidate] = []
    for file_path, line_no, content in _iter_diff_added_lines(diff_text, skip_file_fn=_should_skip_file):
        if line_no is None or len(content) > MAX_MUTABLE_LINE_LENGTH:
            continue
        if not is_arid_line(content) and not has_no_mutant_pragma(content):
            candidates.append(MutationCandidate(file_path=file_path, line_number=line_no, content=content))
    return candidates


def filter_risk_path_files(files: Sequence[str], risk_paths: Sequence[str]) -> List[str]:
    """Filter candidate files matching normalized POSIX risk path segments or substrings."""
    tokens = [
        tok
        for raw in risk_paths
        if (tok := str(raw).replace("\\", "/").strip("/").lower())
    ]
    if not tokens:
        return []
    matched: List[str] = []
    seen: Set[str] = set()
    for raw_file in files:
        norm = str(raw_file).replace("\\", "/").strip()
        if not norm or norm in seen:
            continue
        lower_norm = norm.lower()
        parts = {part for part in lower_norm.split("/") if part and part != "."}
        if any(tok in parts or tok in lower_norm for tok in tokens):
            seen.add(norm)
            matched.append(raw_file)
    return matched


def should_trigger_mutation(
    repo_root: Path,
    candidate_files: Sequence[str],
    *,
    force: bool = False,
) -> Tuple[bool, str, List[str]]:
    """Decide whether micro-mutation should run for candidate_files under Policy v3.

    Returns ``(should_run, reason, matched_files)``.
    """
    if force:
        return True, "explicit", list(candidate_files)
    from harness.policy import load_policy_safe, resolve_effective_profile

    policy = load_policy_safe(workspace_root=repo_root)
    profile = resolve_effective_profile(repo_root, policy=policy)
    if profile not in policy.verification.mutation_enabled_profiles:
        return False, f"profile={profile}", []
    matched = filter_risk_path_files(candidate_files, policy.verification.mutation_risk_paths)
    if not matched:
        return False, "no_risk_paths", []
    return True, "risk_paths", matched
