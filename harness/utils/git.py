# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib Git subprocess and repository root discovery helpers for Agyis Harness.

Leaf module with zero internal harness imports.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Mapping, Optional, Sequence, Union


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


__all__ = [
    "find_git_root",
    "run_git",
    "run_git_stdout",
]
