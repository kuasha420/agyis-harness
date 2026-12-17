# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Self-upgrade, checksum verification, dev-checkout guard, and cloned-plugin updater (`agyis upgrade`).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from harness import __version__
from harness.delivery.constants import DEFAULT_PLUGIN_DIR, DeliveryMode
from harness.delivery.copy_install import build_frozen_wheel
from harness.delivery.installer import PluginInstaller
from harness.delivery.upgrade_history import (
    get_latest_rollback_target,
    git_current_branch as _git_current_branch,
    git_rev_parse_head as _git_rev_parse_head,
    record_upgrade_event,
)
from harness.delivery.upgrade_notifier import detect_recent_session_activity
from harness.delivery.upgrade_release import (
    GITHUB_REPO,
    GITHUB_RELEASES_API,
    VALID_CHANNELS,
    _find_release_assets,
    download_and_verify_wheel,
    fetch_github_release_by_tag,
    fetch_github_releases,
    parse_semver_version,
    parse_sha256sums,
    resolve_effective_channel,
    select_target_release,
    verify_wheel_sha256,
)
from harness.delivery.upgrade_systemd import resolve_preferred_agyis_binary
from harness.runtime.hygiene_checks import check_cloned_plugins
from harness.utils.context import get_config_dir
from harness.utils.state import get_state_dir

_logger = logging.getLogger(__name__)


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


def _resolve_uv_binary() -> str:
    """Resolve uv executable path or raise RuntimeError."""
    uv_bin = shutil.which("uv")
    if not uv_bin:
        cand = Path.home() / ".local" / "bin" / "uv"
        if cand.is_file() and os.access(cand, os.X_OK):
            uv_bin = str(cand)
    if not uv_bin:
        raise RuntimeError("'uv' executable not found on PATH or ~/.local/bin/uv.")
    return uv_bin


def _resolve_agyis_binary() -> str:
    """Resolve installed agyis executable path, preferring uv tool bin dirs over PATH."""
    return resolve_preferred_agyis_binary() or "agyis"


def _run_post_upgrade_doctor(agyis_bin: Optional[str] = None) -> Dict[str, Any]:
    """Run post-upgrade doctor summary via newly installed CLI or in-process fallback."""
    resolved_bin = agyis_bin or _resolve_agyis_binary()
    if resolved_bin and Path(resolved_bin).is_file():
        proc = subprocess.run(
            [resolved_bin, "doctor", "--json"],
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        if proc.stdout.strip():
            try:
                data = json.loads(proc.stdout)
                if isinstance(data, dict) and "summary" in data:
                    return {
                        "exit_code": proc.returncode,
                        "summary": data["summary"],
                        "telemetry_daemon": (data.get("telemetry_daemon") or {}).get("state"),
                    }
            except json.JSONDecodeError as exc:
                _logger.warning(
                    "Failed to parse JSON output from '%s doctor --json' (exit %s): %s",
                    resolved_bin,
                    proc.returncode,
                    exc,
                )
    from harness.runtime.doctor import DEFAULT_MATRIX, run_doctor

    audit = run_doctor(DEFAULT_MATRIX)
    summ = audit.get("summary", {})
    rc = 1 if summ.get("missing", 0) > 0 or summ.get("outdated", 0) > 0 else 0
    return {
        "exit_code": rc,
        "summary": summ,
        "telemetry_daemon": (audit.get("telemetry_daemon") or {}).get("state"),
    }


def _install_wheel_and_sync(
    wheel_path: Path,
    *,
    no_restart: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    """Install verified wheel via uv tool install --force, sync surfaces, and run doctor."""
    uv_bin = _resolve_uv_binary()
    inst_proc = subprocess.run(
        [uv_bin, "tool", "install", "--force", str(wheel_path)],
        capture_output=True,
        text=True,
        timeout=120.0,
        check=False,
    )
    if inst_proc.returncode != 0:
        detail = (inst_proc.stderr or inst_proc.stdout or "").strip()
        raise RuntimeError(f"uv tool install failed (exit {inst_proc.returncode}): {detail}")

    agyis_bin = _resolve_agyis_binary()
    sync_cmd = [agyis_bin, "install", "--copy", "--all-surfaces"]
    if no_restart:
        sync_cmd.append("--no-restart")
    sync_proc = subprocess.run(
        sync_cmd,
        capture_output=True,
        text=True,
        timeout=60.0,
        check=False,
    )
    if sync_proc.returncode != 0:
        detail = (sync_proc.stderr or sync_proc.stdout or "").strip()
        raise RuntimeError(f"Surface sync failed (exit {sync_proc.returncode}): {detail}")

    return agyis_bin, _run_post_upgrade_doctor(agyis_bin)


def _sync_dev_checkout_and_restart(checkout_dir: Path, *, no_restart: bool = False) -> Tuple[Any, Dict[str, Any]]:
    """Build frozen wheel if uv available, install via symlink mode, and optionally restart sync daemon."""
    with tempfile.TemporaryDirectory() as tmpdir:
        wheel_path = build_frozen_wheel(checkout_dir, Path(tmpdir))
        uv_bin = shutil.which("uv") or (
            str(Path.home() / ".local" / "bin" / "uv")
            if (Path.home() / ".local" / "bin" / "uv").is_file()
            else None
        )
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

    installer = PluginInstaller(source_dir=checkout_dir)
    deliv = installer.install(mode=DeliveryMode.SYMLINK, all_surfaces=True)
    if not no_restart and sys.platform.startswith("linux"):
        from harness.telemetry.sync.systemd import try_restart_service

        try_restart_service()

    return deliv, _run_post_upgrade_doctor()


def upgrade_dev_checkout(
    checkout_dir: Path,
    *,
    check: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
    auto: bool = False,
) -> Dict[str, Any]:
    """Guard dirty dev symlink checkouts and perform clean ff-only pull + rebuild + sync."""
    st_proc = subprocess.run(
        ["git", "-C", str(checkout_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    )
    if st_proc.returncode != 0:
        err = (st_proc.stderr or st_proc.stdout or "git status --porcelain failed").strip()
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": True,
            "message": f"Failed to inspect git working tree at {checkout_dir}: {err}",
        }
    is_dirty = bool(st_proc.stdout.strip())

    if check:
        behind = 0
        upstream: Optional[str] = None
        up_proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            capture_output=True, text=True, timeout=5.0, check=False,
        )
        if up_proc.returncode == 0 and up_proc.stdout.strip():
            upstream = up_proc.stdout.strip()
            subprocess.run(
                ["git", "-C", str(checkout_dir), "fetch", "--quiet"],
                capture_output=True, text=True, timeout=15.0, check=False,
            )
            cnt_proc = subprocess.run(
                ["git", "-C", str(checkout_dir), "rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
                capture_output=True, text=True, timeout=5.0, check=False,
            )
            parts = cnt_proc.stdout.strip().split()
            if cnt_proc.returncode == 0 and len(parts) == 2 and parts[1].isdigit():
                behind = int(parts[1])
        return {
            "success": True,
            "mode": "dev_symlink",
            "status": "update_available" if behind > 0 else "up_to_date",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": is_dirty,
            "upstream": upstream,
            "behind": behind,
            "update_available": behind > 0,
        }

    if is_dirty:
        if auto:
            return {
                "success": True,
                "mode": "dev_symlink",
                "status": "skipped_dirty",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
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
            "dirty": True,
            "message": (
                f"Refusing to mutate dirty dev symlink checkout at {checkout_dir}. "
                "Commit or stash local changes first."
            ),
        }

    if dry_run:
        return {
            "success": True,
            "mode": "dev_symlink",
            "status": "dry_run",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "dirty": False,
            "planned_actions": [
                f"git -C {checkout_dir} pull --ff-only",
                "rebuild local wheel & install via uv tool install --force",
                "sync Antigravity surfaces",
            ],
        }

    from_ref = _git_rev_parse_head(checkout_dir)
    branch = _git_current_branch(checkout_dir)
    pull_proc = subprocess.run(
        ["git", "-C", str(checkout_dir), "pull", "--ff-only"],
        capture_output=True, text=True, timeout=60.0, check=False,
    )
    if pull_proc.returncode != 0:
        err = (pull_proc.stderr or pull_proc.stdout or "git pull --ff-only failed").strip()
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "message": f"Clean checkout pull failed: {err}",
        }

    to_ref = _git_rev_parse_head(checkout_dir)
    if from_ref and to_ref and from_ref == to_ref:
        return {
            "success": True,
            "mode": "dev_symlink",
            "status": "up_to_date",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "from_ref": from_ref,
            "to_ref": to_ref,
            "branch": branch,
            "update_available": False,
            "message": f"Dev symlink checkout at {checkout_dir} is already up to date ({to_ref[:12]}).",
        }
    try:
        deliv, doctor_summary = _sync_dev_checkout_and_restart(checkout_dir, no_restart=no_restart)
    except RuntimeError as exc:
        return {
            "success": False,
            "mode": "dev_symlink",
            "status": "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "message": str(exc),
        }

    return {
        "success": deliv.success,
        "mode": "dev_symlink",
        "status": "upgraded" if deliv.success else "error",
        "installed_version": __version__,
        "checkout_dir": str(checkout_dir),
        "from_ref": from_ref,
        "to_ref": to_ref,
        "branch": branch,
        "surfaces_synced": len(deliv.surfaces_synced),
        "doctor": doctor_summary,
        "message": f"Updated dev symlink checkout at {checkout_dir} and synced surfaces.",
    }


def upgrade_cloned_plugins(
    config_dir: Optional[Path | str] = None,
    *,
    check: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Audit or fast-forward pull clean git-cloned Antigravity plugins under <config_dir>/plugins/*."""
    audit = check_cloned_plugins(config_dir=config_dir, fetch=True)
    results: List[Dict[str, Any]] = []
    has_errors = False

    for entry in audit.get("plugins", []):
        item = dict(entry)
        if check or dry_run:
            item["action"] = "check" if check else "dry_run"
        elif entry.get("dirty"):
            item["action"] = "skipped_dirty"
        elif not entry.get("upstream"):
            item["action"] = "skipped_no_upstream"
        elif int(entry.get("behind") or 0) == 0:
            item["action"] = "up_to_date"
        else:
            proc = subprocess.run(
                ["git", "-C", entry["path"], "pull", "--ff-only"],
                capture_output=True, text=True, timeout=60.0, check=False,
            )
            if proc.returncode == 0:
                item["action"] = "updated"
                item["behind"] = 0
            else:
                item["action"] = "error"
                item["error"] = (proc.stderr or proc.stdout or "git pull --ff-only failed").strip()
                has_errors = True
        results.append(item)

    return {
        "success": not has_errors,
        "plugins_dir": audit.get("plugins_dir"),
        "cloned_count": audit.get("cloned_count", 0),
        "behind_count": audit.get("behind_count", 0),
        "dirty_count": audit.get("dirty_count", 0),
        "results": results,
    }


def _safe_refresh_update_cache(
    *,
    state_dir: Optional[Path] = None,
    latest_version: Optional[str] = None,
    channel: str = "auto",
    update_available: bool = False,
    tag: Optional[str] = None,
) -> None:
    """Best-effort refresh of update_check.json without failing upgrade/rollback."""
    try:
        from harness.delivery.upgrade_notifier import write_update_check_cache

        write_update_check_cache(
            state_dir=state_dir,
            installed_version=__version__,
            latest_version=latest_version,
            channel=channel,
            update_available=update_available,
            error=None,
            tag=tag,
        )
    except OSError as exc:
        _logger.warning("Failed to refresh update_check.json cache: %s", exc)


def _record_upgrade_history_from_result(result: Dict[str, Any], state_dir: Optional[Path] = None) -> None:
    """Record a bounded upgrade history entry when an actual upgrade succeeded."""
    if result.get("status") != "upgraded" or not result.get("success"):
        return
    mode = str(result.get("mode") or "")
    entry: Dict[str, Any] = {
        "action": "upgrade",
        "mode": mode,
        "from_version": str(result.get("installed_version") or __version__),
        "to_version": str(result.get("target_version") or __version__),
        "channel": str(result.get("channel") or "auto"),
    }
    if mode == "dev_symlink":
        from_ref = result.get("from_ref")
        to_ref = result.get("to_ref")
        if from_ref and to_ref and from_ref == to_ref:
            return
        entry["checkout_dir"] = result.get("checkout_dir")
        entry["from_ref"] = from_ref
        entry["to_ref"] = to_ref
        if result.get("branch"):
            entry["branch"] = result.get("branch")
    elif result.get("sha256"):
        entry["sha256"] = result.get("sha256")
    try:
        record_upgrade_event(entry, state_dir=state_dir)
    except OSError as exc:
        _logger.warning("Failed to record upgrade history event: %s", exc)


def rollback_upgrade(
    *,
    dry_run: bool = False,
    no_restart: bool = False,
    state_dir: Optional[Path] = None,
    repo: str = GITHUB_REPO,
) -> Dict[str, Any]:
    """Atomically roll back to the most recent prior known-good version or git ref in upgrade_history.json."""
    target = get_latest_rollback_target(state_dir=state_dir, current_version=__version__)
    if target is None:
        return {
            "success": False,
            "status": "no_rollback_target",
            "installed_version": __version__,
            "message": "No prior upgrade history entry available for rollback.",
        }

    mode = str(target.get("mode") or "")
    if dry_run:
        return {
            "success": True,
            "mode": mode,
            "status": "dry_run",
            "installed_version": __version__,
            "target": target,
            "message": f"Dry-run: would roll back ({mode}) using recorded history target.",
        }

    if mode == "release":
        prev_ver = str(target.get("from_version") or "").strip()
        selected = fetch_github_release_by_tag(prev_ver, repo=repo)
        if selected is None:
            return {
                "success": False,
                "mode": "release",
                "status": "not_found",
                "installed_version": __version__,
                "target_version": prev_ver,
                "message": f"Rollback release '{prev_ver}' not found on {repo}.",
            }
        with tempfile.TemporaryDirectory() as tmpdir:
            wheel_path, sha256_hex = download_and_verify_wheel(selected, Path(tmpdir))
            agyis_bin, doctor_summary = _install_wheel_and_sync(wheel_path, no_restart=no_restart)
        record_upgrade_event(
            {
                "action": "rollback",
                "mode": "release",
                "from_version": __version__,
                "to_version": prev_ver,
                "sha256": sha256_hex,
            },
            state_dir=state_dir,
        )
        _safe_refresh_update_cache(
            state_dir=state_dir, latest_version=prev_ver, channel=str(target.get("channel") or "auto"), update_available=False
        )
        return {
            "success": True,
            "mode": "release",
            "status": "rolled_back",
            "installed_version": __version__,
            "target_version": prev_ver,
            "sha256": sha256_hex,
            "agyis_bin": agyis_bin,
            "doctor": doctor_summary,
            "message": f"Rolled back agyis-harness {__version__} -> {prev_ver} (SHA256 verified).",
        }

    if mode == "dev_symlink":
        checkout_dir = Path(str(target.get("checkout_dir") or ""))
        from_ref = str(target.get("from_ref") or "").strip()
        st_proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "status", "--porcelain"],
            capture_output=True, text=True, timeout=10.0, check=False,
        )
        if st_proc.returncode != 0:
            err = (st_proc.stderr or st_proc.stdout or "git status --porcelain failed").strip()
            return {
                "success": False,
                "mode": "dev_symlink",
                "status": "error",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
                "message": f"Refusing rollback: failed to inspect git status at {checkout_dir}: {err}",
            }
        if st_proc.stdout.strip():
            return {
                "success": False,
                "mode": "dev_symlink",
                "status": "blocked_dirty",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
                "message": f"Refusing rollback on dirty dev symlink checkout at {checkout_dir}.",
            }
        cat_proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "cat-file", "-e", from_ref],
            capture_output=True, text=True, timeout=5.0, check=False,
        )
        if cat_proc.returncode != 0:
            return {
                "success": False,
                "mode": "dev_symlink",
                "status": "invalid_ref",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
                "target_ref": from_ref,
                "message": f"Rollback git ref '{from_ref}' does not exist in {checkout_dir}.",
            }
        cur_head = _git_rev_parse_head(checkout_dir)
        branch = str(target.get("branch") or "").strip() or _git_current_branch(checkout_dir)
        checkout_cmd = (
            ["git", "-C", str(checkout_dir), "checkout", "-B", branch, from_ref]
            if branch
            else ["git", "-C", str(checkout_dir), "checkout", "--detach", from_ref]
        )
        co_proc = subprocess.run(
            checkout_cmd,
            capture_output=True, text=True, timeout=30.0, check=False,
        )
        if co_proc.returncode != 0:
            err = (co_proc.stderr or co_proc.stdout or "git checkout failed").strip()
            return {
                "success": False,
                "mode": "dev_symlink",
                "status": "error",
                "installed_version": __version__,
                "checkout_dir": str(checkout_dir),
                "message": f"Rollback checkout failed: {err}",
            }
        deliv, doctor_summary = _sync_dev_checkout_and_restart(checkout_dir, no_restart=no_restart)
        rb_event: Dict[str, Any] = {
            "action": "rollback",
            "mode": "dev_symlink",
            "checkout_dir": str(checkout_dir),
            "from_ref": cur_head,
            "to_ref": from_ref,
        }
        if branch:
            rb_event["branch"] = branch
        record_upgrade_event(rb_event, state_dir=state_dir)
        rb_res: Dict[str, Any] = {
            "success": deliv.success,
            "mode": "dev_symlink",
            "status": "rolled_back" if deliv.success else "error",
            "installed_version": __version__,
            "checkout_dir": str(checkout_dir),
            "from_ref": cur_head,
            "to_ref": from_ref,
            "doctor": doctor_summary,
            "message": f"Rolled back dev symlink checkout at {checkout_dir} to {from_ref[:12]}.",
        }
        if branch:
            rb_res["branch"] = branch
        return rb_res

    return {
        "success": False,
        "status": "unsupported_mode",
        "installed_version": __version__,
        "message": f"Unsupported rollback mode '{mode}'.",
    }


def run_upgrade(
    *,
    check: bool = False,
    channel: str = "auto",
    target_version: Optional[str] = None,
    plugins: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
    auto: bool = False,
    state_dir: Optional[Path] = None,
    plugin_dir: Optional[Path] = None,
    config_dir: Optional[Path | str] = None,
    repo: str = GITHUB_REPO,
) -> Dict[str, Any]:
    """Execute self-upgrade (dev symlink guard or GitHub release SHA256 wheel) and optional plugin updates."""
    if auto:
        active = detect_recent_session_activity(state_dir=state_dir, window_seconds=600.0)
        if active is not None:
            return {
                "success": True,
                "status": "skipped_active_session",
                "installed_version": __version__,
                "active_session": active,
                "message": "Skipped auto-upgrade: active session detected within 600s.",
            }

    dev_checkout = detect_dev_symlink_checkout(plugin_dir=plugin_dir)
    if dev_checkout is not None and not target_version:
        result = upgrade_dev_checkout(
            dev_checkout, check=check, dry_run=dry_run, no_restart=no_restart, auto=auto
        )
    else:
        releases = fetch_github_releases(repo=repo)
        selected, eff_channel = select_target_release(
            releases, __version__, channel=channel, target_version=target_version
        )
        if selected is None and target_version:
            selected = fetch_github_release_by_tag(target_version, repo=repo)
        if selected is None:
            if target_version:
                result = {
                    "success": False,
                    "mode": "release",
                    "status": "not_found",
                    "installed_version": __version__,
                    "channel": eff_channel,
                    "message": f"Release '{target_version}' not found on {repo}.",
                }
            else:
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "up_to_date",
                    "installed_version": __version__,
                    "channel": eff_channel,
                    "update_available": False,
                    "message": f"No newer releases found for channel '{eff_channel}'.",
                }
        else:
            tag = str(selected.get("tag_name") or "").strip()
            target_ver = tag.lstrip("vV")
            cur_parsed = parse_semver_version(__version__)
            tgt_parsed = parse_semver_version(tag)
            update_available = bool(
                target_version
                or (cur_parsed is not None and tgt_parsed is not None and tgt_parsed[:2] > cur_parsed[:2])
            )
            if check or not update_available:
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "update_available" if update_available else "up_to_date",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "update_available": update_available,
                    "message": (
                        f"Update available: {__version__} -> {target_ver} (channel={eff_channel})."
                        if update_available
                        else f"Already up to date ({__version__}, channel={eff_channel})."
                    ),
                }
            elif dry_run:
                wheel_asset, sums_asset = _find_release_assets(selected)
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "dry_run",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "wheel_asset": wheel_asset.get("name"),
                    "checksum_asset": sums_asset.get("name"),
                    "message": f"Dry-run: would verify {sums_asset.get('name')} and install {wheel_asset.get('name')}.",
                }
            else:
                with tempfile.TemporaryDirectory() as tmpdir:
                    wheel_path, sha256_hex = download_and_verify_wheel(selected, Path(tmpdir))
                    agyis_bin, doctor_summary = _install_wheel_and_sync(
                        wheel_path, no_restart=no_restart
                    )
                result = {
                    "success": True,
                    "mode": "release",
                    "status": "upgraded",
                    "installed_version": __version__,
                    "target_version": target_ver,
                    "tag": tag,
                    "channel": eff_channel,
                    "wheel_name": wheel_path.name,
                    "sha256": sha256_hex,
                    "agyis_bin": agyis_bin,
                    "doctor": doctor_summary,
                    "message": f"Upgraded agyis-harness {__version__} -> {target_ver} (SHA256 verified).",
                }

    if plugins:
        plug_res = upgrade_cloned_plugins(config_dir=config_dir, check=check, dry_run=dry_run)
        result["plugins"] = plug_res
        if not plug_res.get("success", True):
            result["success"] = False

    _record_upgrade_history_from_result(result, state_dir=state_dir)
    if result.get("mode") == "release" and (check or result.get("status") == "upgraded"):
        _safe_refresh_update_cache(
            state_dir=state_dir,
            latest_version=result.get("target_version") if check else None,
            channel=str(result.get("channel") or channel),
            update_available=bool(result.get("update_available", False)) if check else False,
            tag=result.get("tag") if check else None,
        )
    return result


__all__ = [
    "GITHUB_RELEASES_API",
    "GITHUB_REPO",
    "VALID_CHANNELS",
    "detect_dev_symlink_checkout",
    "detect_recent_session_activity",
    "download_and_verify_wheel",
    "fetch_github_release_by_tag",
    "fetch_github_releases",
    "parse_semver_version",
    "parse_sha256sums",
    "resolve_effective_channel",
    "rollback_upgrade",
    "run_upgrade",
    "select_target_release",
    "upgrade_cloned_plugins",
    "upgrade_dev_checkout",
    "verify_wheel_sha256",
]
