# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Windows Task Scheduler service controllers for Agyis sync, Watchtower, and upgrade tasks."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional

from harness.utils import theme
from harness.utils.schtasks import (
    SYNC_TASK_NAME,
    UPGRADE_TASK_NAME,
    WATCHTOWER_TASK_NAME,
    is_schtasks_available,
    resolve_agyis_command,
    schtasks_end_task,
    schtasks_install_task,
    schtasks_restart_task,
    schtasks_run_task,
    schtasks_task_status,
    schtasks_uninstall_task,
)


def _emit_cli(ok: bool, payload: Dict[str, Any], message: str, *, json_output: bool) -> int:
    if json_output:
        print(json.dumps(payload, indent=2))
    else:
        stream = sys.stdout if ok else sys.stderr
        print(theme.badge("PASS" if ok else "FAIL", message, stream=stream), file=stream)
    return 0 if ok else 1


def manage_sync_schtasks_service(
    action: str,
    *,
    interval: float = 5.0,
    pull_self: bool = True,
    pull_interval: float = 60.0,
    json_output: bool = False,
    start_now: bool = True,
    dry_run: bool = False,
) -> int:
    """Manage `\\Agyis\\TelemetrySync` scheduled task on Windows."""
    if action == "install":
        sub_args = ["sync", "--watch", "--interval", str(interval)]
        if pull_self:
            sub_args.extend(["--pull-self", "--pull-interval", str(pull_interval)])
        else:
            sub_args.append("--no-pull")
        action_cmd, _ = resolve_agyis_command(sub_args, prefer_python_for_wrappers=True)
        ok, msg = schtasks_install_task(
            SYNC_TASK_NAME, action_cmd, schedule="ONLOGON", start_now=start_now, dry_run=dry_run
        )
        post_status: Optional[Dict[str, Any]] = None
        if ok and start_now and not dry_run:
            post_status = schtasks_task_status(SYNC_TASK_NAME)
            if post_status.get("installed") and not post_status.get("active"):
                exit_info = post_status.get("last_exit_code")
                exit_note = f", last_exit_code={exit_info}" if exit_info is not None else ""
                msg = f"{msg} (status={post_status['state']}{exit_note})"
        payload: Dict[str, Any] = {
            "service": SYNC_TASK_NAME,
            "backend": "schtasks",
            "action": "install",
            "installed": ok,
            "started": bool(
                ok and start_now and (post_status is None or not post_status.get("installed") or post_status.get("active"))
            ),
            "path": SYNC_TASK_NAME,
            "dry_run": dry_run,
            **({"error": msg} if not ok else {}),
        }
        if post_status is not None:
            payload["state"] = post_status.get("state")
            payload["last_exit_code"] = post_status.get("last_exit_code")
        return _emit_cli(ok, payload, msg, json_output=json_output)
    if action == "status":
        st = schtasks_task_status(SYNC_TASK_NAME)
        st["backend"] = "schtasks"
        if not st["installed"]:
            if st["state"] == "unknown":
                return _emit_cli(False, st, st["output"] or f"Failed to query {SYNC_TASK_NAME}.", json_output=json_output)
            return _emit_cli(
                False,
                st,
                f"Scheduled task '{SYNC_TASK_NAME}' is not installed. Run 'agyis sync --service install'.",
                json_output=json_output,
            )
        exit_code = st.get("last_exit_code")
        exit_suffix = f" (last_exit_code={exit_code})" if exit_code is not None else ""
        return _emit_cli(True, st, f"{SYNC_TASK_NAME}: {st['state']}{exit_suffix}", json_output=json_output)
    if action == "start":
        ok, msg = schtasks_run_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "start", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "stop":
        ok, msg = schtasks_end_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "stop", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "restart":
        ok, msg = schtasks_restart_task(SYNC_TASK_NAME, only_if_running=False, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "restart", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    if action == "uninstall":
        ok, msg = schtasks_uninstall_task(SYNC_TASK_NAME, dry_run=dry_run)
        return _emit_cli(ok, {"service": SYNC_TASK_NAME, "backend": "schtasks", "action": "uninstall", "success": ok, "dry_run": dry_run}, msg, json_output=json_output)
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


def try_restart_sync_schtasks_service(*, dry_run: bool = False) -> Dict[str, Any]:
    """Safely restart `\\Agyis\\TelemetrySync` only if installed and currently running."""
    if not is_schtasks_available() and not dry_run:
        return {"service": SYNC_TASK_NAME, "attempted": False, "restarted": False, "reason": "schtasks_not_found"}
    ok, msg = schtasks_restart_task(SYNC_TASK_NAME, only_if_running=True, dry_run=dry_run)
    if not ok and msg in ("not_installed", "not_running"):
        return {"service": SYNC_TASK_NAME, "backend": "schtasks", "attempted": False, "restarted": False, "reason": msg}
    return {
        "service": SYNC_TASK_NAME,
        "backend": "schtasks",
        "attempted": True,
        "restarted": ok,
        "reason": "ok" if ok else msg,
    }


def manage_upgrade_schtasks_service(
    action: str,
    *,
    json_output: bool = False,
    agyis_bin: Optional[str] = None,
    start_time: str = "03:17",
    dry_run: bool = False,
) -> int:
    """Manage daily `\\Agyis\\AutoUpgrade` scheduled task on Windows."""
    if action == "install":
        action_cmd, _ = resolve_agyis_command(["upgrade", "--auto", "--plugins"], agyis_bin=agyis_bin)
        ok, msg = schtasks_install_task(
            UPGRADE_TASK_NAME,
            action_cmd,
            schedule="DAILY",
            start_time=start_time,
            start_now=False,
            dry_run=dry_run,
        )
        return _emit_cli(
            ok,
            {
                "success": ok,
                "backend": "schtasks",
                "action": "install",
                "service": UPGRADE_TASK_NAME,
                "path": UPGRADE_TASK_NAME,
                "dry_run": dry_run,
                **({"error": msg} if not ok else {}),
            },
            msg,
            json_output=json_output,
        )
    if action == "status":
        st = schtasks_task_status(UPGRADE_TASK_NAME)
        st["backend"] = "schtasks"
        if not st["installed"]:
            if st["state"] == "unknown":
                return _emit_cli(False, st, st["output"] or f"Failed to query {UPGRADE_TASK_NAME}.", json_output=json_output)
            return _emit_cli(False, st, f"Scheduled task '{UPGRADE_TASK_NAME}' is not installed.", json_output=json_output)
        return _emit_cli(True, st, f"{UPGRADE_TASK_NAME}: {st['state']}", json_output=json_output)
    if action in ("start", "stop", "restart", "uninstall"):
        if action == "start":
            ok, msg = schtasks_run_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        elif action == "stop":
            ok, msg = schtasks_end_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        elif action == "restart":
            ok, msg = schtasks_restart_task(UPGRADE_TASK_NAME, only_if_running=False, dry_run=dry_run)
        else:
            ok, msg = schtasks_uninstall_task(UPGRADE_TASK_NAME, dry_run=dry_run)
        return _emit_cli(
            ok,
            {
                "success": ok,
                "backend": "schtasks",
                "action": action,
                "service": UPGRADE_TASK_NAME,
                "path": UPGRADE_TASK_NAME,
                "dry_run": dry_run,
                **({"error": msg} if not ok else {}),
            },
            msg,
            json_output=json_output,
        )
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


def manage_watchtower_schtasks_service(
    action: str,
    *,
    port: int = 40624,
    enable: bool = True,
    start_now: bool = False,
    state_dir: Optional[str | Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Manage `\\Agyis\\Watchtower` scheduled task on Windows."""
    del state_dir  # Task Scheduler /TR does not embed arbitrary env vars directly.
    norm = str(action or "").strip().lower()
    if norm == "install":
        action_cmd, _ = resolve_agyis_command(["gui", "--server", "--server-port", str(int(port))])
        ok, msg = schtasks_install_task(
            WATCHTOWER_TASK_NAME,
            action_cmd,
            schedule="ONLOGON",
            enabled=bool(enable),
            start_now=bool(enable and start_now),
            dry_run=dry_run,
        )
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "install",
            "installed": ok,
            "enabled": bool(enable),
            "started": bool(ok and enable and start_now),
            "port": int(port),
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    if norm in ("remove", "uninstall"):
        ok, msg = schtasks_uninstall_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "remove",
            "installed": False,
            "removed": ok,
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    if norm == "status":
        st = schtasks_task_status(WATCHTOWER_TASK_NAME)
        return {
            "success": st["state"] != "unknown",
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": "status",
            "installed": st["installed"],
            "active": st["active"],
            "status": st["state"],
            "path": WATCHTOWER_TASK_NAME,
            "output": st.get("output", ""),
            "error": st.get("output") if st["state"] == "unknown" else None,
            "exit_code": 0 if st["state"] != "unknown" else 1,
        }
    if norm in ("start", "stop", "restart"):
        if norm == "start":
            ok, msg = schtasks_run_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        elif norm == "stop":
            ok, msg = schtasks_end_task(WATCHTOWER_TASK_NAME, dry_run=dry_run)
        else:
            ok, msg = schtasks_restart_task(WATCHTOWER_TASK_NAME, only_if_running=False, dry_run=dry_run)
        return {
            "success": ok,
            "service": WATCHTOWER_TASK_NAME,
            "backend": "schtasks",
            "action": norm,
            "path": WATCHTOWER_TASK_NAME,
            "error": None if ok else msg,
            "exit_code": 0 if ok else 1,
        }
    return {
        "success": False,
        "service": WATCHTOWER_TASK_NAME,
        "backend": "schtasks",
        "action": norm or "unknown",
        "path": WATCHTOWER_TASK_NAME,
        "error": f"Unknown watchtower service action '{action}'.",
        "exit_code": 2,
    }


__all__ = [
    "manage_sync_schtasks_service",
    "manage_upgrade_schtasks_service",
    "manage_watchtower_schtasks_service",
    "try_restart_sync_schtasks_service",
]
