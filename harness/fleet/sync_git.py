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
from harness.fleet.win_git_probes import (
    build_win_git_cleanup_worktree_command,
    build_win_git_fetch_command,
    build_win_git_provision_worktree_command,
    build_win_git_pull_command,
    build_win_git_root_commits_command,
    build_win_git_status_command,
    build_win_git_worktree_sync_command,
    derive_sibling_repo_path as _derive_sibling_repo_path,
    join_remote_child as _join_remote_child,
    parent_remote_path as _parent_remote_path,
    repo_basename as _repo_basename,
    resolve_worktree_target as _resolve_worktree_target,
)
from harness.fleet.win_probes import is_windows_node, is_windows_style_path, run_local_shell
from harness.remote.runner import RemoteRunner

_SAFE_WT_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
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
        return run_local_shell(shell_cmd, is_windows=is_windows_node(node), timeout=float(timeout))
    eff_runner = runner or RemoteRunner(default_timeout=timeout)
    return eff_runner.run(
        target=node.ssh_host,
        remote_cmd=shell_cmd,
        port=node.ssh_port,
        timeout=timeout,
        capture_output=True,
        text=True,
    )


def _resolve_target_repo_root(
    fleet_node: FleetNode,
    anchor_repo: Optional[Union[str, Path]],
    remote_repo: Optional[str] = None,
) -> str:
    """Resolve the target repository root on `fleet_node` without cross-repo contamination.

    Precedence:
    1. Explicit non-empty `remote_repo`.
    2. Local node (`fleet_node.is_local`): ALWAYS `str(anchor_repo)` (never `repo_roots[0]`).
    3. Remote node: entry in `fleet_node.repo_roots` whose basename matches `anchor_repo.name`.
    4. Remote node fallback: sibling `<parent_of_first_repo_root>/<anchor_repo.name>` (preserving `~/`).
    5. Final fallback when `repo_roots` is empty: `str(anchor_repo)` (or `"."` if omitted).
    """
    explicit = (remote_repo or "").strip()
    if explicit:
        return explicit

    anchor_path: Optional[Path] = None
    if anchor_repo is not None and str(anchor_repo).strip():
        anchor_path = Path(anchor_repo).expanduser().resolve()

    if fleet_node.is_local:
        if anchor_path is not None:
            return str(anchor_path)
        return fleet_node.repo_roots[0].strip() if fleet_node.repo_roots else "."

    if anchor_path is None:
        return fleet_node.repo_roots[0].strip() if fleet_node.repo_roots else "."

    anchor_name = anchor_path.name
    non_empty_roots = [r.strip() for r in fleet_node.repo_roots if (r or "").strip()]
    for candidate in non_empty_roots:
        if _repo_basename(candidate) == anchor_name:
            return candidate
    if non_empty_roots:
        return _derive_sibling_repo_path(non_empty_roots[0], anchor_name)
    return str(anchor_path)


def _parse_root_commits(stdout: str) -> List[str]:
    """Extract valid full Git commit SHAs (SHA-1 or SHA-256) from `git rev-list` output."""
    roots: List[str] = []
    for line in (stdout or "").splitlines():
        tok = line.strip().lower()
        if _GIT_SHA_RE.match(tok):
            roots.append(tok)
    return roots


def _is_local_git_repo(path: Path) -> bool:
    """Return True if `path` is an existing local git working tree, worktree, or bare repo."""
    if not path.is_dir():
        return False
    if (path / ".git").exists():
        return True
    return (path / "HEAD").is_file() and (path / "objects").is_dir()


def _read_local_root_commits(repo_path: Path, *, timeout: int) -> List[str]:
    """Read root commit SHAs from a real local git repository without walking parent dirs."""
    if not _is_local_git_repo(repo_path):
        return []
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "rev-list", "--max-parents=0", "HEAD"],
        capture_output=True,
        text=True,
        timeout=min(max(timeout, 5), 15),
        check=False,
    )
    if proc.returncode != 0:
        return []
    return _parse_root_commits(proc.stdout)


def _check_cross_repo_identity(
    fleet_node: FleetNode,
    anchor_repo: Path,
    eff_remote_repo: str,
    *,
    f_slug: str,
    w_slug: str,
    ssh_runner: Optional[RemoteRunner],
    local_runner: Optional[LocalShellRunner],
    timeout: int,
) -> Optional[Dict[str, Any]]:
    """Fail closed if anchor and target are real git repos sharing zero root commits."""
    anchor_roots = _read_local_root_commits(anchor_repo, timeout=timeout)
    if not anchor_roots:
        return None

    probe_timeout = min(max(timeout, 5), 15)
    win_node = is_windows_node(fleet_node)
    root_commits_cmd = (
        build_win_git_root_commits_command(eff_remote_repo)
        if win_node
        else f"git -C {_shell_path(eff_remote_repo)} rev-list --max-parents=0 HEAD"
    )
    if fleet_node.is_local:
        target_path = Path(eff_remote_repo).expanduser().resolve()
        if target_path == anchor_repo:
            return None
        if local_runner is None:
            target_roots = _read_local_root_commits(target_path, timeout=probe_timeout)
        else:
            proc = _run_node_shell(
                fleet_node,
                root_commits_cmd,
                runner=ssh_runner,
                local_runner=local_runner,
                timeout=probe_timeout,
            )
            target_roots = _parse_root_commits(proc.stdout) if proc.returncode == 0 else []
    else:
        proc = _run_node_shell(
            fleet_node,
            root_commits_cmd,
            runner=ssh_runner,
            local_runner=local_runner,
            timeout=probe_timeout,
        )
        target_roots = _parse_root_commits(proc.stdout) if proc.returncode == 0 else []

    if target_roots and set(anchor_roots).isdisjoint(target_roots):
        return {
            "ok": False,
            "stage": "repo_guard",
            "node": fleet_node.alias,
            "fleet_id": f_slug,
            "worker_name": w_slug,
            "anchor_repo": str(anchor_repo),
            "remote_repo": eff_remote_repo,
            "anchor_root_commits": anchor_roots,
            "target_root_commits": target_roots,
            "error": (
                f"Cross-repo mismatch: anchor {str(anchor_repo)!r} "
                f"(root {anchor_roots[0][:12]}) shares zero root commits with target "
                f"{eff_remote_repo!r} on node {fleet_node.alias!r} (root {target_roots[0][:12]}). "
                "Refusing to push refs or create worktree."
            ),
        }
    return None


def sync_node_git(
    node_alias: str,
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    repo_root: Optional[str] = None,
    anchor_repo: Optional[Union[str, Path]] = None,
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

    eff_repo = _resolve_target_repo_root(node, anchor_repo, repo_root)
    win_node = is_windows_node(node)
    q_repo = _shell_path(eff_repo)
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
            f"git -C {q_repo} worktree add {_shell_path(wt_path)} -B {shlex.quote(wt_branch)}"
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
    status_cmd = build_win_git_status_command(eff_repo) if win_node else f"git -C {q_repo} status --porcelain"
    status_proc = _run_node_shell(node, status_cmd, runner=runner, local_runner=local_runner, timeout=timeout)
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
    fetch_cmd = build_win_git_fetch_command(eff_repo, remote="--all", prune=True) if win_node else f"git -C {q_repo} fetch --all --prune"
    fetch_proc = _run_node_shell(node, fetch_cmd, runner=runner, local_runner=local_runner, timeout=timeout)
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
        if win_node:
            wt_cmd = build_win_git_worktree_sync_command(eff_repo, wt_path, _parent_remote_path(wt_path), wt_branch)
        else:
            q_wt, q_br = _shell_path(wt_path), shlex.quote(wt_branch)
            wt_cmd = (
                f"if [ -d {q_wt} ]; then echo WORKTREE_EXISTS; "
                f"else mkdir -p {_shell_path(str(Path(wt_path).parent))} && git -C {q_repo} worktree add {q_wt} -B {q_br}; fi"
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

    if win_node:
        pull_cmd = build_win_git_pull_command(eff_repo, branch=branch)
    else:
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
    """Build LAN SSH URL ``ssh://<ssh_host>/<remote_repo>`` (handling Windows drive paths)."""
    cleaned = remote_repo.strip()
    if node.is_local:
        return cleaned
    if is_windows_style_path(cleaned):
        posix_path = cleaned.replace("\\", "/")
        path_part = posix_path if posix_path.startswith("/") else f"/{posix_path}"
    else:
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
    eff_remote_repo = _resolve_target_repo_root(fleet_node, anchor_repo, remote_repo)
    f_slug = _safe_fleet_slug(fleet_id, "fleet")
    w_slug = _safe_fleet_slug(worker_name, "worker")
    guard_err = _check_cross_repo_identity(
        fleet_node,
        anchor_repo,
        eff_remote_repo,
        f_slug=f_slug,
        w_slug=w_slug,
        ssh_runner=ssh_runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    if guard_err is not None:
        return guard_err
    win_node = is_windows_node(fleet_node)
    wt_parent = _join_remote_child(eff_remote_repo, ".worktrees", force_windows=win_node)
    wt_path = _join_remote_child(wt_parent, f"fleet-{f_slug}-{w_slug}", force_windows=win_node)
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
        fetch_cmd = (
            build_win_git_fetch_command(eff_remote_repo, remote="origin", prune=True)
            if win_node
            else f"git -C {q_remote} fetch origin --prune"
        )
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

    if win_node:
        wt_cmd = build_win_git_provision_worktree_command(
            eff_remote_repo,
            wt_parent,
            wt_path,
            branch_name,
            start_ref=start_ref_label,
            from_origin=bool(from_origin),
            is_default_head=(eff_base == "HEAD"),
        )
    else:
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
    eff_remote_repo = _resolve_target_repo_root(fleet_node, anchor_repo, remote_repo)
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
    eff_remote_repo = _resolve_target_repo_root(fleet_node, anchor_repo, remote_repo)
    f_slug = _safe_fleet_slug(fleet_id, "fleet")
    w_slug = _safe_fleet_slug(worker_name, "worker")
    win_node = is_windows_node(fleet_node)
    wt_parent = _join_remote_child(eff_remote_repo, ".worktrees", force_windows=win_node)
    wt_path = _join_remote_child(wt_parent, f"fleet-{f_slug}-{w_slug}", force_windows=win_node)
    branch_name = f"fleet/{f_slug}/{w_slug}"
    base_ref_name = f"refs/fleet/{f_slug}/base"
    if win_node:
        cleanup_cmd = build_win_git_cleanup_worktree_command(
            eff_remote_repo, wt_parent, wt_path, branch_name, base_ref_name, f_slug,
            delete_branch=bool(delete_branch), prune_base_ref=bool(prune_base_ref),
        )
    else:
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
