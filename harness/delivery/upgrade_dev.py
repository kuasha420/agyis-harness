# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Dev-symlink checkout detection, branch health inspection, and upgrade flow.

Extracted from ``harness.delivery.upgrade`` to keep both modules concise and
well under the 800-line structural cap.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from harness import __version__
from harness.delivery.constants import DEFAULT_PLUGIN_DIR, DeliveryMode
from harness.delivery.copy_install import build_frozen_wheel
from harness.delivery.installer import PluginInstaller
from harness.delivery.upgrade_history import (
    git_current_branch as _git_current_branch,
    git_rev_parse_head as _git_rev_parse_head,
)
from harness.runtime.tool_checks_common import find_uv_binary
from harness.utils.context import get_config_dir

_DEFAULT_BRANCHES: frozenset[str] = frozenset({"main", "master", "develop"})


def detect_dev_symlink_checkout(plugin_dir: Optional[Path] = None) -> Optional[Path]:
    """Return resolved git checkout path if active agyis-harness plugin is a dev symlink."""
    candidates: List[Path] = []
    if plugin_dir is not None:
        candidates.append(Path(plugin_dir))
    else:
        env_plugins = (os.environ.get("AGYIS_PLUGINS_DIR") or "").strip()
        if env_plugins:
            candidates.append(Path(env_plugins))
        else:
            candidates.append(get_config_dir() / "plugins" / "agyis-harness")
            candidates.append(DEFAULT_PLUGIN_DIR)

    for cand in candidates:
        if cand.is_symlink():
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if (resolved / ".git").exists() and (resolved / "pyproject.toml").is_file():
                return resolved
    return None


def _run_git(checkout_dir: Path, *args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(checkout_dir), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def inspect_branch_health(checkout_dir: Path, branch: Optional[str]) -> Dict[str, Any]:
    """Inspect whether a dev checkout sits on a non-default / merged / upstream-gone branch."""
    if not branch or branch in _DEFAULT_BRANCHES:
        return {}

    upstream_track = ""
    track_proc = _run_git(checkout_dir, "for-each-ref", "--format=%(upstream:track)", f"refs/heads/{branch}")
    if track_proc.returncode == 0:
        upstream_track = track_proc.stdout.strip()
    upstream_gone = "[gone]" in upstream_track

    up_proc = _run_git(checkout_dir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    has_upstream = up_proc.returncode == 0 and bool(up_proc.stdout.strip())

    # Pick preferred base branch present on origin
    base_branch: Optional[str] = None
    for cand in ("develop", "main", "master"):
        ref_proc = _run_git(checkout_dir, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{cand}")
        if ref_proc.returncode == 0:
            base_branch = cand
            break

    merged_into_base = False
    base_ahead = 0
    if base_branch:
        anc_proc = _run_git(checkout_dir, "merge-base", "--is-ancestor", "HEAD", f"origin/{base_branch}")
        merged_into_base = anc_proc.returncode == 0
        cnt_proc = _run_git(checkout_dir, "rev-list", "--count", f"HEAD..origin/{base_branch}")
        if cnt_proc.returncode == 0 and cnt_proc.stdout.strip().isdigit():
            base_ahead = int(cnt_proc.stdout.strip())

    should_warn = upstream_gone or merged_into_base or base_ahead > 0 or not has_upstream
    if not should_warn:
        return {}

    target_base = base_branch or "develop"
    remediation = f"git checkout {target_base} && git pull"
    reasons: List[str] = []
    if upstream_gone:
        reasons.append("its upstream branch is gone")
    elif not has_upstream:
        reasons.append("it has no upstream tracking branch")
    if merged_into_base:
        reasons.append(f"HEAD is already merged into origin/{target_base}")
    elif base_ahead > 0:
        reasons.append(f"origin/{target_base} is {base_ahead} commit(s) ahead")

    reason_text = "; ".join(reasons) if reasons else "non-default branch"
    return {
        "branch_warning": (
            f"Checkout is on feature branch '{branch}' ({reason_text}). "
            f"Run '{remediation}' to return to the active branch."
        ),
        "recommended_command": remediation,
        "upstream_gone": upstream_gone,
        "merged_into_base": merged_into_base,
        "default_branch": target_base,
    }


def sync_dev_checkout_and_restart(
    checkout_dir: Path,
    *,
    no_restart: bool = False,
    doctor_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    build_wheel_fn: Optional[Callable[[Path, Path], Path]] = None,
    installer_cls: Optional[Callable[..., Any]] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Build frozen wheel if uv available, install via symlink mode, and optionally restart sync daemon."""
    wheel_builder = build_wheel_fn or build_frozen_wheel
    with tempfile.TemporaryDirectory() as tmpdir:
        wheel_path = wheel_builder(checkout_dir, Path(tmpdir))
        uv_bin = find_uv_binary()
        if uv_bin:
            inst_proc = subprocess.run(
                [uv_bin, "tool", "install", "--force", str(wheel_path)],
                capture_output=True,
                text=True,
                timeout=120.0,
                check=False,
            )
            if inst_proc.returncode != 0:
                err = (inst_proc.stderr or inst_proc.stdout or "").strip()
                raise RuntimeError(f"Local wheel install failed: {err}")

    eff_installer_cls = installer_cls or PluginInstaller
    installer = eff_installer_cls(source_dir=checkout_dir)
    deliv = installer.install(mode=DeliveryMode.SYMLINK, all_surfaces=True)
    if not no_restart and (sys.platform.startswith("linux") or sys.platform == "darwin"):
        from harness.telemetry.sync.systemd import try_restart_service

        try_restart_service()

    doctor_summary = doctor_fn() if doctor_fn is not None else {}
    return deliv, doctor_summary


def upgrade_dev_checkout(
    checkout_dir: Path,
    *,
    check: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
    auto: bool = False,
    sync_fn: Optional[Callable[..., Tuple[Any, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Guard dirty dev symlink checkouts and perform clean ff-only pull + rebuild + sync."""
    branch = _git_current_branch(checkout_dir)
    st_proc = _run_git(checkout_dir, "status", "--porcelain", timeout=10.0)
    if st_proc.returncode != 0:
        err = (st_proc.stderr or st_proc.stdout or "git status --porcelain failed").strip()
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": True,
            "message": f"Failed to inspect git working tree at {checkout_dir}: {err}",
        }
    is_dirty = bool(st_proc.stdout.strip())

    if check:
        behind = 0
        upstream: Optional[str] = None
        up_proc = _run_git(checkout_dir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if up_proc.returncode == 0 and up_proc.stdout.strip():
            upstream = up_proc.stdout.strip()
            _run_git(checkout_dir, "fetch", "--quiet", timeout=15.0)
            cnt_proc = _run_git(checkout_dir, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
            parts = cnt_proc.stdout.strip().split()
            if cnt_proc.returncode == 0 and len(parts) == 2 and parts[1].isdigit():
                behind = int(parts[1])
        res: Dict[str, Any] = {
            "success": True,
            "mode": "dev_symlink",
            "status": "update_available" if behind > 0 else "up_to_date",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": is_dirty,
            "upstream": upstream,
            "behind": behind,
            "update_available": behind > 0,
        }
        res.update(inspect_branch_health(checkout_dir, branch))
        return res

    if is_dirty:
        if auto:
            return {
                "success": True,
                "mode": "dev_symlink",
                "status": "skipped_dirty",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
                "branch": branch,
                "dirty": True,
                "message": (
                    f"Skipped auto-upgrade: dev symlink checkout at {checkout_dir} has uncommitted changes."
                ),
            }
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "blocked_dirty",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": True,
            "message": (
                f"Refusing to mutate dirty dev symlink checkout at {checkout_dir}. "
                "Commit or stash local changes first."
            ),
        }

    if dry_run:
        res_dry: Dict[str, Any] = {
            "success": True,
            "mode": "dev_symlink",
            "status": "dry_run",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": False,
            "planned_actions": [
                f"git -C {checkout_dir} pull --ff-only",
                "rebuild local wheel & install via uv tool install --force",
                "sync Antigravity surfaces",
            ],
        }
        res_dry.update(inspect_branch_health(checkout_dir, branch))
        return res_dry

    from_ref = _git_rev_parse_head(checkout_dir)
    pull_proc = _run_git(checkout_dir, "pull", "--ff-only", timeout=60.0)
    if pull_proc.returncode != 0:
        err = (pull_proc.stderr or pull_proc.stdout or "git pull --ff-only failed").strip()
        res_err: Dict[str, Any] = {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": is_dirty,
            "message": f"Clean checkout pull failed: {err}",
        }
        res_err.update(inspect_branch_health(checkout_dir, branch))
        return res_err

    to_ref = _git_rev_parse_head(checkout_dir)
    if from_ref and to_ref and from_ref == to_ref:
        branch_info = inspect_branch_health(checkout_dir, branch)
        if branch_info:
            msg = branch_info["branch_warning"]
            status = "branch_diverged"
        else:
            msg = f"Dev symlink checkout at {checkout_dir} is already up to date ({to_ref[:12]})."
            status = "up_to_date"
        res_same: Dict[str, Any] = {
            "success": True,
            "mode": "dev_symlink",
            "status": status,
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "from_ref": from_ref,
            "to_ref": to_ref,
            "branch": branch,
            "dirty": is_dirty,
            "update_available": False,
            "message": msg,
        }
        res_same.update(branch_info)
        return res_same

    try:
        effective_sync = sync_fn or sync_dev_checkout_and_restart
        deliv, doctor_summary = effective_sync(checkout_dir, no_restart=no_restart)
    except RuntimeError as exc:
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "branch": branch,
            "dirty": is_dirty,
            "message": str(exc),
        }

    res_ok: Dict[str, Any] = {
        "success": deliv.success,
        "mode": "dev_symlink",
        "status": "upgraded" if deliv.success else "error",
        "installed_version": __version__,
        "checkout_dir": str(checkout_dir),
        "from_ref": from_ref,
        "to_ref": to_ref,
        "branch": branch,
        "dirty": is_dirty,
        "surfaces_synced": len(deliv.surfaces_synced),
        "doctor": doctor_summary,
        "message": f"Updated dev symlink checkout at {checkout_dir} and synced surfaces.",
    }
    res_ok.update(inspect_branch_health(checkout_dir, branch))
    return res_ok


__all__ = [
    "detect_dev_symlink_checkout",
    "inspect_branch_health",
    "sync_dev_checkout_and_restart",
    "upgrade_dev_checkout",
]
