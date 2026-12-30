# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib Git subprocess and repository root discovery helpers for Agyis Harness.

Leaf module with zero internal harness imports.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
from typing import Callable, List, Mapping, Optional, Sequence, Tuple, Union

_HEX_OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


def run_git(
    args: Sequence[str],
    cwd: Optional[Union[Path, str]] = None,
    *,
    timeout: float = 5.0,
    input_text: Optional[str] = None,
    errors: str = "replace",
    env: Optional[Mapping[str, str]] = None,
) -> Optional[subprocess.CompletedProcess[str]]:
    """Run a git command safely, returning CompletedProcess or None on SubprocessError/OSError."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            errors=errors,
            input=input_text,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (subprocess.SubprocessError, OSError):
        return None


def run_git_stdout(
    args: Sequence[str],
    cwd: Optional[Union[Path, str]] = None,
    *,
    timeout: float = 5.0,
    strip: bool = True,
) -> Optional[str]:
    """Run a git command and return stdout if returncode == 0, else None."""
    proc = run_git(args, cwd=cwd, timeout=timeout)
    if proc is None or getattr(proc, "returncode", 0) != 0:
        return None
    out = proc.stdout or ""
    return out.strip() if strip else out


def find_git_root(
    start_dir: Optional[Union[Path, str]] = None,
    *,
    fallback_subprocess: bool = False,
    timeout: float = 2.0,
) -> Optional[Path]:
    """Walk up from start_dir looking for .git, with optional git rev-parse fallback."""
    start = Path(start_dir).resolve() if start_dir is not None else Path.cwd().resolve()
    if start.is_file():
        start = start.parent
    for parent in [start, *start.parents]:
        if (parent / ".git").exists():
            return parent
    if fallback_subprocess:
        out = run_git_stdout(["rev-parse", "--show-toplevel"], cwd=start, timeout=timeout)
        if out:
            candidate = Path(out)
            if candidate.is_dir():
                return candidate.resolve()
    return None


def resolve_head_oid(repo_root: Path) -> Optional[bytes]:
    """Resolve HEAD commit OID directly from .git metadata without spawning git."""
    dot_git = repo_root / ".git"
    try:
        if dot_git.is_file():
            raw_ptr = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if not raw_ptr.startswith("gitdir:"):
                return None
            gitdir = Path(raw_ptr[len("gitdir:"):].strip())
            if not gitdir.is_absolute():
                gitdir = (repo_root / gitdir).resolve()
        elif dot_git.is_dir():
            gitdir = dot_git
        else:
            return None

        commondir = gitdir
        cd_file = gitdir / "commondir"
        if cd_file.is_file():
            cd_raw = cd_file.read_text(encoding="utf-8", errors="replace").strip()
            cd_path = Path(cd_raw)
            commondir = cd_path if cd_path.is_absolute() else (gitdir / cd_path).resolve()

        head_raw = (gitdir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if head_raw.startswith("ref:"):
            ref_name = head_raw[len("ref:"):].strip()
            if (
                not ref_name
                or ".." in ref_name
                or not ref_name.startswith("refs/")
                or Path(ref_name).is_absolute()
            ):
                return None
            for base in (gitdir, commondir):
                ref_file = base / ref_name
                if ref_file.is_file():
                    oid = ref_file.read_text(encoding="utf-8", errors="replace").strip()
                    return oid.encode("ascii") if _HEX_OID_RE.fullmatch(oid) else None
            packed_refs = commondir / "packed-refs"
            if packed_refs.is_file():
                for line in packed_refs.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line or line.startswith(("#", "^")):
                        continue
                    parts = line.split(" ", 1)
                    if len(parts) == 2 and parts[1].strip() == ref_name:
                        oid = parts[0].strip()
                        return oid.encode("ascii") if _HEX_OID_RE.fullmatch(oid) else None
            return None
        return head_raw.encode("ascii") if _HEX_OID_RE.fullmatch(head_raw) else None
    except OSError:
        return None


def collect_tree_sig_blobs(
    repo_root: Path,
    run_bytes: Callable[[List[str], Path], Optional[bytes]],
) -> Optional[Tuple[bytes, bytes, bytes, bytes]]:
    """Collect (head_oid, status_z, diff_head, diff_cached) bytes with fast HEAD & parallel diffs."""
    head_b = resolve_head_oid(repo_root)
    if head_b is None:
        raw_head = run_bytes(["rev-parse", "HEAD"], repo_root)
        if raw_head is None:
            return None
        head_b = raw_head.strip()
    status_b = run_bytes(["status", "--porcelain=v1", "-uall", "-z"], repo_root)
    if status_b is None:
        return None
    tokens = status_b.split(b"\x00")
    has_head_diff = has_staged = False
    idx = 0
    while idx < len(tokens) and not (has_head_diff and has_staged):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        if xy[:1] in (b"R", b"C") or xy[1:2] in (b"R", b"C"):
            idx += 1
        if xy not in (b"??", b"!!"):
            has_head_diff = True
            has_staged = has_staged or xy[:1] != b" "
    diff_head_b: Optional[bytes] = None if has_head_diff else b""
    diff_cached_b: Optional[bytes] = None if has_staged else b""
    if diff_head_b is None and diff_cached_b is None:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fh = pool.submit(run_bytes, ["diff", "HEAD"], repo_root)
            fc = pool.submit(run_bytes, ["diff", "--cached"], repo_root)
            diff_head_b, diff_cached_b = fh.result(), fc.result()
    elif diff_head_b is None:
        diff_head_b = run_bytes(["diff", "HEAD"], repo_root)
    elif diff_cached_b is None:
        diff_cached_b = run_bytes(["diff", "--cached"], repo_root)
    if diff_head_b is None or diff_cached_b is None:
        return None
    return head_b, status_b, diff_head_b, diff_cached_b


__all__ = [
    "collect_tree_sig_blobs",
    "find_git_root",
    "resolve_head_oid",
    "run_git",
    "run_git_stdout",
]
