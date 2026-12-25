# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-Token Cross-Device Git Parity & Worktree Sync (`agyis fleet sync-git`, D7).

Uses OpenSSH ControlMaster (or local git for anchor) to check clean-tree safety,
run `git fetch --all --prune`, fast-forward parity (`--ff-only`), and optionally
provision an isolated git worktree without ever mutating dirty trees.
"""

from __future__ import annotations

from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Union

from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.remote.runner import RemoteRunner

_SAFE_WT_RE = re.compile(r"[^a-zA-Z0-9._-]+")
LocalShellRunner = Callable[[str, float], subprocess.CompletedProcess[str]]


def _run_node_shell(
    node: FleetNode,
    shell_cmd: str,
    *,
    runner: Optional[RemoteRunner],
    local_runner: Optional[LocalShellRunner],
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    if node.is_local:
        if local_runner is not None:
            return local_runner(shell_cmd, float(timeout))
        return subprocess.run(
            ["sh", "-c", shell_cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    eff_runner = runner or RemoteRunner(default_timeout=timeout)
    return eff_runner.run(
        target=node.ssh_host,
        remote_cmd=shell_cmd,
        port=node.ssh_port,
        timeout=timeout,
        capture_output=True,
        text=True,
    )


def _resolve_worktree_target(repo_root: str, worktree: str) -> tuple[str, str]:
    """Return (worktree_path, safe_slug) for a requested worktree name or explicit path."""
    raw = worktree.strip()
    if "/" in raw or raw.startswith("."):
        slug = _SAFE_WT_RE.sub("-", Path(raw).name).strip("-") or "wt"
        return raw, slug
    slug = _SAFE_WT_RE.sub("-", raw).strip("-") or "wt"
    return f"{repo_root.rstrip('/')}/.worktrees/{slug}", slug


def sync_node_git(
    node_alias: str,
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    repo_root: Optional[str] = None,
    branch: Optional[str] = None,
    worktree: Optional[str] = None,
    dry_run: bool = False,
    timeout: int = 30,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalShellRunner] = None,
) -> Dict[str, Any]:
    """Synchronize git state (fetch + ff-only parity + optional worktree) on a fleet node."""
    eff_manifest = manifest or load_manifest(manifest_path)
    node = eff_manifest.get_node(node_alias)
    if node is None:
        return {"ok": False, "node": node_alias, "error": f"Unknown fleet node: {node_alias!r}"}
    if not node.enabled:
        return {"ok": False, "node": node_alias, "error": f"Fleet node {node_alias!r} is disabled."}

    eff_repo = (repo_root or "").strip() or (node.repo_roots[0] if node.repo_roots else ".")
    q_repo = shlex.quote(eff_repo)
    planned: List[str] = [
        f"git -C {q_repo} status --porcelain",
        f"git -C {q_repo} fetch --all --prune",
    ]
    wt_path: Optional[str] = None
    wt_branch: Optional[str] = None
    if worktree and worktree.strip():
        wt_path, wt_slug = _resolve_worktree_target(eff_repo, worktree)
        wt_branch = (branch or "").strip() or f"fleet/{wt_slug}"
        planned.append(
            f"git -C {q_repo} worktree add {shlex.quote(wt_path)} -B {shlex.quote(wt_branch)}"
        )
    else:
        planned.append(f"git -C {q_repo} pull --ff-only")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "node": node.alias,
            "repo_root": eff_repo,
            "worktree_path": wt_path,
            "branch": wt_branch or branch,
            "planned_commands": planned,
        }

    # 1. Inspect dirty state first
    status_proc = _run_node_shell(
        node,
        f"git -C {q_repo} status --porcelain",
        runner=runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    if status_proc.returncode != 0:
        return {
            "ok": False,
            "node": node.alias,
            "repo_root": eff_repo,
            "stage": "status",
            "error": (status_proc.stderr or status_proc.stdout or "git status failed").strip(),
        }

    dirty_files = [ln.strip() for ln in (status_proc.stdout or "").splitlines() if ln.strip()]
    if dirty_files and not worktree:
        return {
            "ok": False,
            "node": node.alias,
            "repo_root": eff_repo,
            "stage": "dirty_guard",
            "dirty": True,
            "dirty_files": dirty_files[:30],
            "error": (
                f"Refusing ff-only sync on dirty working tree ({len(dirty_files)} modified path(s)). "
                "Commit/stash changes or pass --worktree <name> for an isolated worktree."
            ),
        }

    # 2. Fetch all remotes
    fetch_proc = _run_node_shell(
        node,
        f"git -C {q_repo} fetch --all --prune",
        runner=runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    if fetch_proc.returncode != 0:
        return {
            "ok": False,
            "node": node.alias,
            "repo_root": eff_repo,
            "stage": "fetch",
            "error": (fetch_proc.stderr or fetch_proc.stdout or "git fetch failed").strip(),
        }

    # 3. Provision isolated worktree OR fast-forward parity pull
    if worktree and wt_path and wt_branch:
        q_wt = shlex.quote(wt_path)
        q_br = shlex.quote(wt_branch)
        wt_cmd = (
            f"if [ -d {q_wt} ]; then echo WORKTREE_EXISTS; "
            f"else mkdir -p {shlex.quote(str(Path(wt_path).parent))} && "
            f"git -C {q_repo} worktree add {q_wt} -B {q_br}; fi"
        )
        wt_proc = _run_node_shell(node, wt_cmd, runner=runner, local_runner=local_runner, timeout=timeout)
        if wt_proc.returncode != 0:
            return {
                "ok": False,
                "node": node.alias,
                "repo_root": eff_repo,
                "stage": "worktree",
                "worktree_path": wt_path,
                "error": (wt_proc.stderr or wt_proc.stdout or "git worktree add failed").strip(),
            }
        existed = "WORKTREE_EXISTS" in (wt_proc.stdout or "")
        return {
            "ok": True,
            "node": node.alias,
            "repo_root": eff_repo,
            "dirty_main_tree": bool(dirty_files),
            "worktree_path": wt_path,
            "branch": wt_branch,
            "worktree_reused": existed,
            "output": (wt_proc.stdout or "").strip(),
        }

    pull_cmd = f"git -C {q_repo} pull --ff-only"
    if branch and branch.strip():
        q_br = shlex.quote(branch.strip())
        pull_cmd = f"git -C {q_repo} checkout {q_br} && git -C {q_repo} pull --ff-only"
    pull_proc = _run_node_shell(node, pull_cmd, runner=runner, local_runner=local_runner, timeout=timeout)
    if pull_proc.returncode != 0:
        return {
            "ok": False,
            "node": node.alias,
            "repo_root": eff_repo,
            "stage": "pull_ff_only",
            "error": (pull_proc.stderr or pull_proc.stdout or "git pull --ff-only failed").strip(),
        }

    return {
        "ok": True,
        "node": node.alias,
        "repo_root": eff_repo,
        "dirty": False,
        "branch": branch,
        "output": (pull_proc.stdout or "").strip(),
    }


__all__ = [
    "LocalShellRunner",
    "sync_node_git",
]
