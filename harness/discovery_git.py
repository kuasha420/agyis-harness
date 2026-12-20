# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Git working-tree probing and ephemeral scratch filtering for discovery."""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import List, Optional, Set, Union

EXEMPT_EXTENSIONS: Set[str] = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp",
    ".mp4", ".mp3", ".wav", ".bin", ".exe", ".tar", ".gz", ".zip", ".pdf",
    ".lock", ".sum", ".pyc", ".pyo", ".pyd", ".DS_Store",
    ".md", ".markdown", ".txt", ".rst",
}


def is_git_repo(cwd: Union[Path, str, None] = None) -> bool:
    """Verifies that cwd is inside a valid git working tree."""
    from harness.utils.git import run_git_stdout

    target_dir = Path(cwd or Path.cwd()).resolve()
    return run_git_stdout(["rev-parse", "--is-inside-work-tree"], cwd=target_dir) == "true"


def is_ephemeral_scratch_path(file_path: str, cwd: Path | str | None = None) -> bool:
    """
    Determines if a file path represents an ephemeral scratch file or is outside
    the target workspace root. Scratch files do not trigger code dirty state.

    Rules:
    1. Paths containing .gemini/antigravity/brain/ and /scratch/ return True.
    2. When cwd is provided: files outside cwd (not target_path.is_relative_to(workspace_root)) return True.
    3. When cwd is not provided: paths in system temp directories (/tmp/, /var/tmp/) return True.
    """
    if not file_path or not isinstance(file_path, str):
        return False

    norm = file_path.replace("\\", "/").strip()
    if norm.startswith("./"):
        norm = norm[2:]

    # Rule 0: REA ephemeral scratch paths
    if norm.startswith(".rea/") or "/.rea/" in norm:
        return True
    if norm.startswith("decompiled/") or "/decompiled/" in norm:
        return True
    if norm.startswith("artifacts/rea/") or "/artifacts/rea/" in norm:
        return True

    # Rule 1: Antigravity brain and workspace ephemeral scratch paths
    if ".gemini/antigravity/brain" in norm and "/scratch/" in norm:
        return True
    if norm.startswith("scratch/") or "/scratch/" in norm:
        return True
    if norm.startswith(".agents/scratch/") or "/.agents/scratch/" in norm:
        return True

    # Rule 2: When cwd is provided, check if path resolves outside cwd
    if cwd is not None:
        try:
            workspace_root = Path(cwd).resolve()
            p = Path(file_path)
            target_path = p.resolve() if p.is_absolute() else (workspace_root / p).resolve()
            if not target_path.is_relative_to(workspace_root):
                return True
        except (ValueError, OSError):
            pass
    else:
        # Rule 3: When cwd is not provided, paths in system temp directories return True
        if norm.startswith("/tmp/") or norm == "/tmp" or norm.startswith("/var/tmp/") or norm == "/var/tmp":
            return True
        try:
            p = Path(file_path)
            if p.is_absolute():
                resolved = p.resolve()
                for temp_base in (Path("/tmp"), Path("/var/tmp"), Path(tempfile.gettempdir())):
                    if resolved.is_relative_to(temp_base.resolve()):
                        return True
        except (ValueError, OSError):
            pass

    return False


def get_git_modified_files(
    cwd: Union[Path, str, None] = None,
    branch: Optional[str] = None,
) -> List[str]:
    """
    Extracts modified, added, staged, unstaged, and untracked code files.
    - Default (branch=None): strict working tree anchor:
      `git diff --name-only HEAD` + untracked files from `git status --porcelain -uall`.
    - branch=<ref>: finds merge-base via `git merge-base HEAD <ref>` and diffs from base.
    - Filters binary, exempt, and internal files.
    - Returns clean, sorted, deduplicated relative POSIX path list.
    """
    target_dir = Path(cwd or Path.cwd()).resolve()
    if not is_git_repo(target_dir):
        return []

    from harness.utils.git import run_git, run_git_stdout

    modified_files: Set[str] = set()

    # Check if HEAD exists
    head_check = run_git(["rev-parse", "--verify", "HEAD"], cwd=target_dir)
    has_head = head_check is not None and head_check.returncode == 0

    if has_head:
        if branch:
            # Find merge-base with target branch
            base_ref = run_git_stdout(["merge-base", "HEAD", branch], cwd=target_dir) or branch
            diff_out = run_git_stdout(["diff", "--name-only", base_ref], cwd=target_dir, strip=False)
            if diff_out is not None:
                for line in diff_out.splitlines():
                    f = line.strip()
                    if f:
                        modified_files.add(Path(f).as_posix())
        else:
            # Strict working tree anchor: diff HEAD captures staged & unstaged modifications
            diff_out = run_git_stdout(["diff", "--name-only", "HEAD"], cwd=target_dir, strip=False)
            if diff_out is not None:
                for line in diff_out.splitlines():
                    f = line.strip()
                    if f:
                        modified_files.add(Path(f).as_posix())

    # Untracked and staged/unstaged files via git status --porcelain -uall
    status_out = run_git_stdout(["status", "--porcelain", "-uall"], cwd=target_dir, strip=False)
    if status_out is not None:
        for line in status_out.splitlines():
            line_str = line.strip()
            if not line_str:
                continue
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                status_code, path_part = parts[0], parts[1]
                if "->" in path_part:
                    path_part = path_part.split("->")[-1].strip()
                path_part = path_part.strip().strip('"')
                if status_code == "??" or not has_head:
                    modified_files.add(Path(path_part).as_posix())
                elif has_head and not branch:
                    modified_files.add(Path(path_part).as_posix())

    # Discover git submodules
    submodules: Set[str] = set()
    gm_path = target_dir / ".gitmodules"
    if gm_path.is_file():
        try:
            for line in gm_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("path") and "=" in line:
                    parts = line.split("=", 1)
                    if parts[0].strip() == "path":
                        sub_p = parts[1].strip().replace("\\", "/").rstrip("/")
                        if sub_p:
                            submodules.add(sub_p)
        except Exception:
            pass

    # Filter out exempt extensions, directory prefixes, submodules, and ephemeral scratch paths
    filtered_files: List[str] = []
    for f in modified_files:
        p = Path(f)
        if p.suffix.lower() in EXEMPT_EXTENSIONS:
            continue
        posix_str = p.as_posix()
        if posix_str.startswith(".git/") or posix_str.startswith(".system_generated/"):
            continue
        if any(posix_str == sm or posix_str.startswith(sm + "/") for sm in submodules):
            continue
        target_path = target_dir / posix_str
        if target_path.is_dir() and ((target_path / ".git").is_file() or (target_path / ".git").is_dir()):
            continue
        if is_ephemeral_scratch_path(posix_str, cwd=target_dir):
            continue
        filtered_files.append(posix_str)

    filtered_files.sort()
    return filtered_files


__all__ = [
    "EXEMPT_EXTENSIONS",
    "get_git_modified_files",
    "is_ephemeral_scratch_path",
    "is_git_repo",
]
