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

import os
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from harness.fleet.manifest import LOCAL_NODE_ALIASES, FleetManifest, FleetNode, load_manifest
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


def _safe_fleet_slug(raw: str, fallback: str) -> str:
    slug = _SAFE_WT_RE.sub("-", (raw or "").strip()).strip("-")
    return slug or fallback


def _shell_path(raw: str) -> str:
    """Quote a remote shell path while allowing leading `~` / `~/` to expand via `$HOME`."""
    if raw == "~":
        return '"$HOME"'
    if raw.startswith("~/"):
        rest = raw[2:]
        return f'"$HOME"/{shlex.quote(rest)}' if rest else '"$HOME"'
    return shlex.quote(raw)


def _resolve_fleet_node(
    node: Union[FleetNode, str],
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
) -> FleetNode:
    if isinstance(node, FleetNode):
        return node
    eff_manifest = manifest or load_manifest(manifest_path)
    raw = str(node).strip()
    found = eff_manifest.get_node(raw)
    if found is None and raw.lower() in LOCAL_NODE_ALIASES:
        found = next((n for n in eff_manifest.nodes if n.is_local), None)
        if found is None and eff_manifest.anchor:
            found = next((n for n in eff_manifest.nodes if n.alias == eff_manifest.anchor), None)
        if found is None:
            found = next((n for n in eff_manifest.nodes if n.role == "anchor"), None)
    if found is None:
        raise ValueError(f"Unknown fleet node: {node!r}")
    return found


def _build_ssh_repo_url(node: FleetNode, remote_repo: str) -> str:
    """Build LAN SSH URL `ssh://<ssh_host><remote_repo>` (or local path when node.is_local)."""
    cleaned = remote_repo.strip()
    if node.is_local:
        return cleaned
    path_part = cleaned if cleaned.startswith("/") else f"/{cleaned}"
    if node.ssh_port is not None:
        return f"ssh://{node.ssh_host}:{node.ssh_port}{path_part}"
    return f"ssh://{node.ssh_host}{path_part}"


def _run_local_git_cmd(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout: int,
    local_runner: Optional[LocalShellRunner],
    use_ssh_mux: bool = False,
) -> subprocess.CompletedProcess[str]:
    if local_runner is not None:
        return local_runner(shlex.join(argv), float(timeout))
    env: Optional[Dict[str, str]] = None
    if use_ssh_mux and not os.environ.get("GIT_SSH_COMMAND"):
        mux = RemoteRunner(default_timeout=timeout)
        ssh_cmd = shlex.join([mux._ssh_bin(), *mux.get_multiplex_options()])
        env = {**os.environ, "GIT_SSH_COMMAND": ssh_cmd}
    return subprocess.run(
        list(argv),
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def provision_remote_worktree(
    node: Union[FleetNode, str],
    repo_root: Union[str, Path],
    fleet_id: str,
    worker_name: str,
    base_ref: str = "HEAD",
    from_origin: bool = False,
    ssh_runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalShellRunner] = None,
    *,
    remote_repo: Optional[str] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    timeout: int = 60,
) -> Dict[str, Any]:
    """Provision an isolated remote `.worktrees/fleet-<id>-<worker>` on branch `fleet/<id>/<worker>` (F5).

    Default (`from_origin=False`) pushes Anchor `base_ref` (`HEAD`) over LAN SSH to
    `refs/fleet/<fleet_id>/base` and adds the isolated worktree without ever touching
    the remote checked-out main/develop working copy.
    """
    fleet_node = _resolve_fleet_node(node, manifest=manifest, manifest_path=manifest_path)
    if not fleet_node.enabled:
        return {"ok": False, "node": fleet_node.alias, "error": f"Fleet node {fleet_node.alias!r} is disabled."}

    anchor_repo = Path(repo_root).expanduser().resolve()
    eff_remote_repo = (
        (remote_repo or "").strip()
        or (fleet_node.repo_roots[0] if fleet_node.repo_roots else str(anchor_repo))
    )
    f_slug = _safe_fleet_slug(fleet_id, "fleet")
    w_slug = _safe_fleet_slug(worker_name, "worker")
    wt_path = f"{eff_remote_repo.rstrip('/')}/.worktrees/fleet-{f_slug}-{w_slug}"
    wt_parent = f"{eff_remote_repo.rstrip('/')}/.worktrees"
    branch_name = f"fleet/{f_slug}/{w_slug}"
    base_target_ref = f"refs/fleet/{f_slug}/base"
    q_remote = _shell_path(eff_remote_repo)
    q_wt = _shell_path(wt_path)
    q_parent = _shell_path(wt_parent)
    q_branch = shlex.quote(branch_name)
    eff_base = (base_ref or "HEAD").strip() or "HEAD"
    exclude_cmd = (
        f"EXCL=$(git -C {q_remote} rev-parse --git-path info/exclude) && "
        f'case "$EXCL" in /*) ;; *) EXCL={q_remote}/"$EXCL" ;; esac && '
        'mkdir -p "$(dirname "$EXCL")" && '
        "(grep -qxF '.worktrees/' \"$EXCL\" 2>/dev/null || printf '.worktrees/\\n' >> \"$EXCL\")"
    )

    if from_origin:
        fetch_cmd = f"git -C {q_remote} fetch origin --prune"
        fetch_proc = _run_node_shell(
            fleet_node,
            fetch_cmd,
            runner=ssh_runner,
            local_runner=local_runner,
            timeout=timeout,
        )
        if fetch_proc.returncode != 0:
            return {
                "ok": False,
                "stage": "fetch_origin",
                "node": fleet_node.alias,
                "fleet_id": f_slug,
                "worker_name": w_slug,
                "remote_repo": eff_remote_repo,
                "error": (fetch_proc.stderr or fetch_proc.stdout or "git fetch origin failed").strip(),
            }
        if eff_base == "HEAD":
            start_expr = (
                f"$(git -C {q_remote} rev-parse --verify -q origin/HEAD >/dev/null 2>&1 "
                "&& echo origin/HEAD || echo FETCH_HEAD)"
            )
            start_ref_label = "origin/HEAD"
        else:
            origin_ref = eff_base if eff_base.startswith(("origin/", "refs/")) else f"origin/{eff_base}"
            start_expr = shlex.quote(origin_ref)
            start_ref_label = origin_ref
        push_url = "origin"
    else:
        push_url = _build_ssh_repo_url(fleet_node, eff_remote_repo)
        push_argv = [
            "git",
            "-C",
            str(anchor_repo),
            "push",
            push_url,
            f"{eff_base}:{base_target_ref}",
            "--force",
        ]
        push_proc = _run_local_git_cmd(
            push_argv,
            cwd=anchor_repo,
            timeout=timeout,
            local_runner=local_runner,
            use_ssh_mux=not fleet_node.is_local,
        )
        if push_proc.returncode != 0:
            return {
                "ok": False,
                "stage": "push_base",
                "node": fleet_node.alias,
                "fleet_id": f_slug,
                "worker_name": w_slug,
                "remote_repo": eff_remote_repo,
                "push_url": push_url,
                "error": (push_proc.stderr or push_proc.stdout or "git push base ref failed").strip(),
            }
        start_ref_label = base_target_ref
        start_expr = shlex.quote(base_target_ref)

    wt_cmd = (
        f"{exclude_cmd} && "
        f"mkdir -p {q_parent} && "
        f"if [ -d {q_wt} ]; then echo WORKTREE_EXISTS; "
        f"else git -C {q_remote} worktree add {q_wt} -B {q_branch} {start_expr}; fi"
    )

    wt_proc = _run_node_shell(
        fleet_node,
        wt_cmd,
        runner=ssh_runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    if wt_proc.returncode != 0:
        return {
            "ok": False,
            "stage": "worktree_add",
            "node": fleet_node.alias,
            "fleet_id": f_slug,
            "worker_name": w_slug,
            "remote_repo": eff_remote_repo,
            "worktree_path": wt_path,
            "branch_name": branch_name,
            "error": (wt_proc.stderr or wt_proc.stdout or "git worktree add failed").strip(),
        }

    return {
        "ok": True,
        "node": fleet_node.alias,
        "fleet_id": f_slug,
        "worker_name": w_slug,
        "remote_repo": eff_remote_repo,
        "worktree_path": wt_path,
        "branch_name": branch_name,
        "base_ref": start_ref_label,
        "push_url": push_url,
        "from_origin": bool(from_origin),
        "worktree_reused": "WORKTREE_EXISTS" in (wt_proc.stdout or ""),
        "output": (wt_proc.stdout or "").strip(),
    }


def fetch_remote_worker_branch(
    node: Union[FleetNode, str],
    repo_root: Union[str, Path],
    fleet_id: str,
    worker_name: str,
    local_runner: Optional[LocalShellRunner] = None,
    *,
    remote_repo: Optional[str] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    timeout: int = 60,
) -> Dict[str, Any]:
    """Fetch remote worker branch `refs/heads/fleet/<id>/<worker>` onto Anchor `refs/remotes/fleet/<id>/<worker>`."""
    fleet_node = _resolve_fleet_node(node, manifest=manifest, manifest_path=manifest_path)
    if not fleet_node.enabled:
        return {"ok": False, "node": fleet_node.alias, "error": f"Fleet node {fleet_node.alias!r} is disabled."}

    anchor_repo = Path(repo_root).expanduser().resolve()
    eff_remote_repo = (
        (remote_repo or "").strip()
        or (fleet_node.repo_roots[0] if fleet_node.repo_roots else str(anchor_repo))
    )
    f_slug = _safe_fleet_slug(fleet_id, "fleet")
    w_slug = _safe_fleet_slug(worker_name, "worker")
    remote_branch = f"fleet/{f_slug}/{w_slug}"
    local_ref = f"refs/remotes/fleet/{f_slug}/{w_slug}"
    fetch_url = _build_ssh_repo_url(fleet_node, eff_remote_repo)
    refspec = f"+refs/heads/{remote_branch}:{local_ref}"

    fetch_argv = ["git", "-C", str(anchor_repo), "fetch", fetch_url, refspec]
    proc = _run_local_git_cmd(
        fetch_argv,
        cwd=anchor_repo,
        timeout=timeout,
        local_runner=local_runner,
        use_ssh_mux=not fleet_node.is_local,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "stage": "fetch_worker_branch",
            "node": fleet_node.alias,
            "fleet_id": f_slug,
            "worker_name": w_slug,
            "remote_branch": remote_branch,
            "local_ref": local_ref,
            "source_url": fetch_url,
            "error": (proc.stderr or proc.stdout or "git fetch worker branch failed").strip(),
        }
    return {
        "ok": True,
        "node": fleet_node.alias,
        "fleet_id": f_slug,
        "worker_name": w_slug,
        "remote_branch": remote_branch,
        "local_ref": local_ref,
        "source_url": fetch_url,
        "output": (proc.stdout or proc.stderr or "").strip(),
    }


def cleanup_remote_worktree(
    node: Union[FleetNode, str],
    repo_root: Union[str, Path],
    fleet_id: str,
    worker_name: str,
    ssh_runner: Optional[RemoteRunner] = None,
    *,
    local_runner: Optional[LocalShellRunner] = None,
    remote_repo: Optional[str] = None,
    prune_base_ref: bool = False,
    delete_branch: bool = True,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Safely remove `.worktrees/fleet-<id>-<worker>` and prune worktree metadata (never `git reset --hard`)."""
    fleet_node = _resolve_fleet_node(node, manifest=manifest, manifest_path=manifest_path)
    anchor_repo = Path(repo_root).expanduser().resolve()
    eff_remote_repo = (
        (remote_repo or "").strip()
        or (fleet_node.repo_roots[0] if fleet_node.repo_roots else str(anchor_repo))
    )
    f_slug = _safe_fleet_slug(fleet_id, "fleet")
    w_slug = _safe_fleet_slug(worker_name, "worker")
    wt_parent = f"{eff_remote_repo.rstrip('/')}/.worktrees"
    wt_path = f"{wt_parent}/fleet-{f_slug}-{w_slug}"
    branch_name = f"fleet/{f_slug}/{w_slug}"
    base_ref_name = f"refs/fleet/{f_slug}/base"
    q_remote = _shell_path(eff_remote_repo)
    q_parent = _shell_path(wt_parent)
    q_wt = _shell_path(wt_path)
    q_branch = shlex.quote(branch_name)
    q_base = shlex.quote(base_ref_name)

    cmd_parts = [
        f"if [ -d {q_wt} ]; then git -C {q_remote} worktree remove --force {q_wt}; fi",
        f"git -C {q_remote} worktree prune",
    ]
    if delete_branch:
        cmd_parts.append(f"(git -C {q_remote} branch -D {q_branch} >/dev/null 2>&1 || true)")
    if prune_base_ref:
        cmd_parts.append(f"(git -C {q_remote} update-ref -d {q_base} || true)")
    else:
        q_wt_prefix = shlex.quote(f"/.worktrees/fleet-{f_slug}-")
        cmd_parts.append(
            f"WT_LIST=$(git -C {q_remote} worktree list --porcelain) && "
            f'if ! printf \'%s\\n\' "$WT_LIST" | grep -qF -- {q_wt_prefix}; then '
            f"(git -C {q_remote} update-ref -d {q_base} || true) && echo BASE_REF_PRUNED; fi"
        )
    cmd_parts.append(f"(rmdir {q_parent} 2>/dev/null || true)")
    cleanup_cmd = " && ".join(cmd_parts)

    proc = _run_node_shell(
        fleet_node,
        cleanup_cmd,
        runner=ssh_runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "stage": "cleanup_worktree",
            "node": fleet_node.alias,
            "fleet_id": f_slug,
            "worker_name": w_slug,
            "remote_repo": eff_remote_repo,
            "worktree_path": wt_path,
            "error": (proc.stderr or proc.stdout or "git worktree remove failed").strip(),
        }
    out_text = (proc.stdout or "").strip()
    return {
        "ok": True,
        "node": fleet_node.alias,
        "fleet_id": f_slug,
        "worker_name": w_slug,
        "remote_repo": eff_remote_repo,
        "worktree_path": wt_path,
        "pruned": True,
        "branch_deleted": bool(delete_branch),
        "base_ref_pruned": bool(prune_base_ref) or ("BASE_REF_PRUNED" in out_text),
        "output": out_text,
    }


__all__ = [
    "LocalShellRunner",
    "cleanup_remote_worktree",
    "fetch_remote_worker_branch",
    "provision_remote_worktree",
    "sync_node_git",
]
