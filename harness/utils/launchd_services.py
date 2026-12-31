# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""macOS LaunchAgent controllers for Agyis sync, Watchtower, and upgrade services."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.utils import theme
from harness.utils.launchd import (
    SYNC_LAUNCHD_LABEL,
    UPGRADE_LAUNCHD_LABEL,
    WATCHTOWER_LAUNCHD_LABEL,
    get_user_launchagents_dir,
    is_launchd_available,
    launchd_agent_status,
    launchd_install_agent,
    launchd_restart_agent,
    launchd_start_agent,
    launchd_stop_agent,
    launchd_uninstall_agent,
    render_launchd_plist,
)
from harness.utils.systemd import is_transient_working_dir


def _resolve_agyis_program_args(
    sub_args: List[str],
    *,
    python_bin: Optional[str] = None,
    agyis_bin: Optional[str] = None,
) -> Tuple[List[str], bool]:
    """Return `(ProgramArguments, using_agyis_bin)` for LaunchAgent plist execution."""
    if python_bin:
        return [python_bin, "-m", "harness.cli", *sub_args], False
    if agyis_bin:
        return [agyis_bin, *sub_args], True
    discovered = shutil.which("agyis")
    if discovered:
        return [discovered, *sub_args], True
    py_path = sys.executable or "/opt/homebrew/bin/python3"
    return [py_path, "-m", "harness.cli", *sub_args], False


def _resolve_durable_working_dir(
    working_dir: Optional[Union[str, Path]],
    *,
    using_agyis_bin: bool,
) -> Path:
    """Resolve a durable WorkingDirectory avoiding transient worktrees and temp folders."""
    if working_dir is not None:
        return Path(working_dir).expanduser().resolve()
    if using_agyis_bin:
        return Path.home()
    cand = Path(__file__).resolve().parents[2]
    if (cand / "harness").is_dir() and not is_transient_working_dir(cand):
        return cand
    return Path.home()


def _resolve_harness_root() -> Optional[Path]:
    """Return repository/package root containing `harness/` if present."""
    harness_root = Path(__file__).resolve().parents[2]
    if (harness_root / "harness").is_dir():
        return harness_root
    return None


def _resolve_sync_db_path() -> Path:
    explicit_db = os.environ.get("AGYIS_TELEMETRY_DB", "").strip()
    if explicit_db:
        return Path(explicit_db).expanduser().resolve()
    explicit_data_dir = os.environ.get("AGYIS_DATA_DIR", "").strip()
    if explicit_data_dir:
        return Path(explicit_data_dir).expanduser().resolve() / "telemetry.db"
    return (Path.home() / ".local" / "share" / "agyis" / "telemetry.db").resolve()


def get_launchd_plist_path(label: str, launchagents_dir: Optional[Union[str, Path]] = None) -> Path:
    """Return `<LaunchAgents>/<label>.plist`."""
    return get_user_launchagents_dir(launchagents_dir) / f"{label}.plist"


def _resolve_ssl_cert_file() -> str:
    """Return SSL_CERT_FILE env override or macOS system CA bundle path."""
    return os.environ.get("SSL_CERT_FILE", "").strip() or "/etc/ssl/cert.pem"


def render_sync_launchd_plist(
    *,
    interval_sec: float = 5.0,
    pull_self: bool = True,
    pull_interval_sec: float = 60.0,
    python_bin: Optional[str] = None,
    agyis_bin: Optional[str] = None,
    working_dir: Optional[Union[str, Path]] = None,
) -> bytes:
    """Render `com.agyis.sync.plist` XML bytes."""
    sub_args = ["sync", "--watch", "--interval", str(interval_sec)]
    if pull_self:
        sub_args.extend(["--pull-self", "--pull-interval", str(pull_interval_sec)])
    else:
        sub_args.append("--no-pull")
    prog_args, using_agyis = _resolve_agyis_program_args(sub_args, python_bin=python_bin, agyis_bin=agyis_bin)
    work_dir = _resolve_durable_working_dir(working_dir, using_agyis_bin=using_agyis)
    env_vars: Dict[str, str] = {"SSL_CERT_FILE": _resolve_ssl_cert_file()}
    if not using_agyis:
        harness_root = _resolve_harness_root()
        if harness_root is not None:
            env_vars["PYTHONPATH"] = str(harness_root)
    if working_dir is None:
        env_vars["AGYIS_TELEMETRY_DB"] = str(_resolve_sync_db_path())
    return render_launchd_plist(
        SYNC_LAUNCHD_LABEL,
        prog_args,
        working_directory=work_dir,
        env_vars=env_vars,
        keep_alive=True,
        run_at_load=True,
        throttle_interval=10,
        log_name="agyis-sync",
    )


def _emit_sync_cli(ok: bool, payload: Dict[str, Any], message: str, *, json_output: bool) -> int:
    if json_output:
        print(json.dumps(payload, indent=2))
    else:
        stream = sys.stdout if ok else sys.stderr
        print(theme.badge("PASS" if ok else "FAIL", message, stream=stream), file=stream)
    return 0 if ok else 1


def manage_sync_launchd_service(
    action: str,
    *,
    interval: float = 5.0,
    pull_self: bool = True,
    pull_interval: float = 60.0,
    json_output: bool = False,
    launchagents_dir: Optional[Union[str, Path]] = None,
    start_now: bool = True,
) -> int:
    """Manage `com.agyis.sync` LaunchAgent on macOS."""
    plist_path = get_launchd_plist_path(SYNC_LAUNCHD_LABEL, launchagents_dir)
    if action == "install":
        plist_bytes = render_sync_launchd_plist(
            interval_sec=interval,
            pull_self=pull_self,
            pull_interval_sec=pull_interval,
        )
        ok, msg = launchd_install_agent(SYNC_LAUNCHD_LABEL, plist_path, plist_bytes, load_now=start_now)
        return _emit_sync_cli(
            ok,
            {"service": SYNC_LAUNCHD_LABEL, "backend": "launchd", "action": "install", "installed": ok, "started": bool(ok and start_now), "path": str(plist_path)},
            msg,
            json_output=json_output,
        )
    if action == "status":
        st = launchd_agent_status(SYNC_LAUNCHD_LABEL, plist_path)
        st["backend"] = "launchd"
        if not st["installed"]:
            return _emit_sync_cli(
                False,
                st,
                f"LaunchAgent '{SYNC_LAUNCHD_LABEL}' is not installed ({plist_path}). Run 'agyis sync --service install'.",
                json_output=json_output,
            )
        summary = f"{SYNC_LAUNCHD_LABEL}: {st['state']}" + (f" (pid={st['pid']})" if st.get("pid") else "")
        return _emit_sync_cli(True, st, summary, json_output=json_output)
    if action == "start":
        ok, msg = launchd_start_agent(SYNC_LAUNCHD_LABEL, plist_path)
        return _emit_sync_cli(ok, {"service": SYNC_LAUNCHD_LABEL, "backend": "launchd", "action": "start", "success": ok}, msg, json_output=json_output)
    if action == "stop":
        ok, msg = launchd_stop_agent(SYNC_LAUNCHD_LABEL, plist_path)
        return _emit_sync_cli(ok, {"service": SYNC_LAUNCHD_LABEL, "backend": "launchd", "action": "stop", "success": ok}, msg, json_output=json_output)
    if action == "restart":
        ok, msg = launchd_restart_agent(SYNC_LAUNCHD_LABEL, plist_path, only_if_loaded=False)
        return _emit_sync_cli(ok, {"service": SYNC_LAUNCHD_LABEL, "backend": "launchd", "action": "restart", "success": ok}, msg, json_output=json_output)
    if action == "uninstall":
        ok, msg = launchd_uninstall_agent(SYNC_LAUNCHD_LABEL, plist_path)
        return _emit_sync_cli(ok, {"service": SYNC_LAUNCHD_LABEL, "backend": "launchd", "action": "uninstall", "success": ok}, msg, json_output=json_output)
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


def try_restart_sync_launchd_service(
    *,
    launchagents_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Safely restart `com.agyis.sync` on macOS only if installed and currently loaded."""
    if not is_launchd_available():
        return {"service": SYNC_LAUNCHD_LABEL, "attempted": False, "restarted": False, "reason": "launchctl_not_found"}
    plist_path = get_launchd_plist_path(SYNC_LAUNCHD_LABEL, launchagents_dir)
    if not plist_path.is_file():
        return {"service": SYNC_LAUNCHD_LABEL, "attempted": False, "restarted": False, "reason": "not_installed"}
    ok, msg = launchd_restart_agent(SYNC_LAUNCHD_LABEL, plist_path, only_if_loaded=True)
    return {
        "service": SYNC_LAUNCHD_LABEL,
        "backend": "launchd",
        "attempted": True,
        "restarted": ok,
        "reason": "ok" if ok else msg,
    }


def check_sync_launchd_daemon(
    *,
    launchagents_dir: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Doctor probe for macOS `com.agyis.sync` LaunchAgent when installed."""
    if not is_launchd_available():
        return None
    plist_path = get_launchd_plist_path(SYNC_LAUNCHD_LABEL, launchagents_dir)
    if not plist_path.is_file():
        return None

    st = launchd_agent_status(SYNC_LAUNCHD_LABEL, plist_path)
    sync_health: Dict[str, Any] = {}
    telemetry_lag: Dict[str, Any] = {}
    try:
        from harness.telemetry.sync.daemon import compute_telemetry_lag, read_sync_status

        sync_health = read_sync_status()
        telemetry_lag = compute_telemetry_lag()
    except (ImportError, OSError, ValueError, RuntimeError):
        pass

    state = str(st.get("state") or "unknown")
    if state == "active":
        failures = int(sync_health.get("consecutive_failures") or 0)
        if failures > 0 or sync_health.get("status") == "error":
            last_err = sync_health.get("last_error") or "consecutive daemon failures"
            rem = f"{SYNC_LAUNCHD_LABEL} is active but failing ({failures} failure(s): {last_err}). Run 'agyis sync --service status'."
            return {
                "status": "WARNING", "service": SYNC_LAUNCHD_LABEL, "backend": "launchd",
                "state": "active_failing", "message": rem, "details": rem, "remediation": rem,
                "sync_health": sync_health, "telemetry_lag": telemetry_lag,
            }
        daemon_ver = str(sync_health.get("daemon_version") or "").strip()
        if daemon_ver:
            import harness
            cur_ver = str(getattr(harness, "__version__", "") or "").strip()
            if cur_ver and daemon_ver != cur_ver:
                rem = f"{SYNC_LAUNCHD_LABEL} is running version {daemon_ver} != installed {cur_ver}. Run 'agyis sync --service restart'."
                return {
                    "status": "WARNING", "service": SYNC_LAUNCHD_LABEL, "backend": "launchd",
                    "state": "version_drift", "daemon_version": daemon_ver, "installed_version": cur_ver,
                    "message": rem, "details": rem, "remediation": rem,
                    "sync_health": sync_health, "telemetry_lag": telemetry_lag,
                }
        msg = f"Telemetry Sync LaunchAgent ({SYNC_LAUNCHD_LABEL} is active)"
        return {
            "status": "OK", "service": SYNC_LAUNCHD_LABEL, "backend": "launchd",
            "state": "active", "message": msg, "details": msg,
            "sync_health": sync_health, "telemetry_lag": telemetry_lag,
        }
    rem = f"{SYNC_LAUNCHD_LABEL} is {state}. Run 'agyis sync --service start' to enable background sync."
    return {
        "status": "WARNING", "service": SYNC_LAUNCHD_LABEL, "backend": "launchd",
        "state": state, "message": rem, "details": rem, "remediation": rem,
        "sync_health": sync_health, "telemetry_lag": telemetry_lag,
    }


def manage_watchtower_launchd_service(
    action: str,
    *,
    port: int = 40624,
    enable: bool = True,
    start_now: bool = False,
    state_dir: Optional[Union[str, Path]] = None,
    launchagents_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Manage `com.agyis.watchtower` LaunchAgent on macOS."""
    norm = str(action or "").strip().lower()
    plist_path = get_launchd_plist_path(WATCHTOWER_LAUNCHD_LABEL, launchagents_dir)
    if norm == "install":
        prog_args, using_agyis = _resolve_agyis_program_args(["gui", "--server", "--server-port", str(int(port))])
        work_dir = _resolve_durable_working_dir(None, using_agyis_bin=using_agyis)
        env_vars: Dict[str, str] = {"SSL_CERT_FILE": _resolve_ssl_cert_file()}
        if not using_agyis:
            harness_root = _resolve_harness_root()
            if harness_root is not None:
                env_vars["PYTHONPATH"] = str(harness_root)
        if state_dir is not None and str(state_dir).strip():
            env_vars["WATCHTOWER_STATE_DIR"] = str(Path(state_dir).expanduser().resolve())
        plist_bytes = render_launchd_plist(
            WATCHTOWER_LAUNCHD_LABEL,
            prog_args,
            working_directory=work_dir,
            env_vars=env_vars,
            keep_alive=True,
            run_at_load=bool(enable),
            throttle_interval=5,
            log_name="agyis-watchtower",
        )
        ok, msg = launchd_install_agent(WATCHTOWER_LAUNCHD_LABEL, plist_path, plist_bytes, load_now=bool(enable and start_now))
        return {
            "success": ok, "service": WATCHTOWER_LAUNCHD_LABEL, "backend": "launchd", "action": "install",
            "installed": ok, "enabled": bool(enable), "started": bool(ok and enable and start_now),
            "port": int(port), "path": str(plist_path), "error": None if ok else msg, "exit_code": 0 if ok else 1,
        }
    if norm in ("remove", "uninstall"):
        existed = plist_path.exists() or plist_path.is_symlink()
        ok, msg = launchd_uninstall_agent(WATCHTOWER_LAUNCHD_LABEL, plist_path)
        return {
            "success": ok, "service": WATCHTOWER_LAUNCHD_LABEL, "backend": "launchd", "action": "remove",
            "installed": False, "removed": bool(ok and existed), "path": str(plist_path),
            "error": None if ok else msg, "exit_code": 0 if ok else 1,
        }
    if norm == "status":
        st = launchd_agent_status(WATCHTOWER_LAUNCHD_LABEL, plist_path)
        return {
            "success": True, "service": WATCHTOWER_LAUNCHD_LABEL, "backend": "launchd", "action": "status",
            "installed": st["installed"], "active": st["active"], "status": st["state"],
            "path": str(plist_path), "output": st.get("output", ""), "exit_code": 0,
        }
    if norm in ("start", "stop", "restart"):
        if norm == "start":
            ok, msg = launchd_start_agent(WATCHTOWER_LAUNCHD_LABEL, plist_path)
        elif norm == "stop":
            ok, msg = launchd_stop_agent(WATCHTOWER_LAUNCHD_LABEL, plist_path)
        else:
            ok, msg = launchd_restart_agent(WATCHTOWER_LAUNCHD_LABEL, plist_path, only_if_loaded=False)
        return {
            "success": ok, "service": WATCHTOWER_LAUNCHD_LABEL, "backend": "launchd", "action": norm,
            "path": str(plist_path), "error": None if ok else msg, "exit_code": 0 if ok else 1,
        }
    return {
        "success": False, "service": WATCHTOWER_LAUNCHD_LABEL, "backend": "launchd", "action": norm or "unknown",
        "path": str(plist_path), "error": f"Unknown watchtower service action '{action}'.", "exit_code": 2,
    }


def manage_upgrade_launchd_service(
    action: str,
    *,
    json_output: bool = False,
    agyis_bin: Optional[str] = None,
    launchagents_dir: Optional[Union[str, Path]] = None,
    load_now: bool = True,
) -> int:
    """Manage daily `com.agyis.upgrade` LaunchAgent on macOS."""
    plist_path = get_launchd_plist_path(UPGRADE_LAUNCHD_LABEL, launchagents_dir)
    if action == "install":
        prog_args, using_agyis = _resolve_agyis_program_args(["upgrade", "--auto", "--plugins"], agyis_bin=agyis_bin)
        work_dir = _resolve_durable_working_dir(None, using_agyis_bin=using_agyis)
        env_vars: Dict[str, str] = {"SSL_CERT_FILE": _resolve_ssl_cert_file()}
        if not using_agyis:
            harness_root = _resolve_harness_root()
            if harness_root is not None:
                env_vars["PYTHONPATH"] = str(harness_root)
        plist_bytes = render_launchd_plist(
            UPGRADE_LAUNCHD_LABEL,
            prog_args,
            working_directory=work_dir,
            env_vars=env_vars,
            keep_alive=False,
            run_at_load=False,
            start_calendar_interval={"Hour": 3, "Minute": 17},
            log_name="agyis-upgrade",
        )
        ok, msg = launchd_install_agent(
            UPGRADE_LAUNCHD_LABEL, plist_path, plist_bytes, load_now=load_now, kickstart=False
        )
        return _emit_sync_cli(
            ok,
            {"success": ok, "backend": "launchd", "action": "install", "service": UPGRADE_LAUNCHD_LABEL, "path": str(plist_path)},
            msg,
            json_output=json_output,
        )
    if action == "status":
        st = launchd_agent_status(UPGRADE_LAUNCHD_LABEL, plist_path)
        st["backend"] = "launchd"
        if not st["installed"]:
            return _emit_sync_cli(False, st, f"LaunchAgent '{UPGRADE_LAUNCHD_LABEL}' is not installed ({plist_path}).", json_output=json_output)
        return _emit_sync_cli(True, st, f"{UPGRADE_LAUNCHD_LABEL}: {st['state']}", json_output=json_output)
    if action in ("start", "stop", "restart", "uninstall"):
        if action == "start":
            ok, msg = launchd_start_agent(UPGRADE_LAUNCHD_LABEL, plist_path, kickstart=False)
        elif action == "stop":
            ok, msg = launchd_stop_agent(UPGRADE_LAUNCHD_LABEL, plist_path)
        elif action == "restart":
            ok, msg = launchd_restart_agent(
                UPGRADE_LAUNCHD_LABEL, plist_path, only_if_loaded=False, kickstart=False
            )
        else:
            ok, msg = launchd_uninstall_agent(UPGRADE_LAUNCHD_LABEL, plist_path)
        return _emit_sync_cli(
            ok,
            {"success": ok, "backend": "launchd", "action": action, "service": UPGRADE_LAUNCHD_LABEL, "path": str(plist_path)},
            msg,
            json_output=json_output,
        )
    sys.stderr.write(theme.badge("FAIL", f"Unknown service action '{action}'.", stream=sys.stderr) + "\n")
    return 2


__all__ = [
    "check_sync_launchd_daemon",
    "get_launchd_plist_path",
    "manage_sync_launchd_service",
    "manage_upgrade_launchd_service",
    "manage_watchtower_launchd_service",
    "render_sync_launchd_plist",
    "try_restart_sync_launchd_service",
]
