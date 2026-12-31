# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Opt-in user-level systemd service management for Agyis Watchtower HTTP server."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Mapping

from harness.utils import theme
from harness.utils.state import atomic_write_text
from harness.utils.systemd import (
    format_systemd_env,
    get_user_systemd_dir,
    is_transient_working_dir,
    quote_systemd_token,
    run_user_systemctl,
)

WATCHTOWER_SERVICE_NAME = "agyis-watchtower.service"
DEFAULT_WATCHTOWER_PORT = 40624


def get_watchtower_unit_path(systemd_dir: str | Path | None = None) -> Path:
    """Return the resolved path for ``agyis-watchtower.service``."""
    return get_user_systemd_dir(systemd_dir) / WATCHTOWER_SERVICE_NAME


def _resolve_exec_start(port: int, *, python_bin: str | None = None, agyis_bin: str | None = None) -> tuple[str, bool]:
    """Build a safely quoted ExecStart command and indicate whether an ``agyis`` binary is used."""
    port_i = int(port)
    if python_bin:
        return f"{quote_systemd_token(python_bin)} -m harness.cli gui --server --server-port {port_i}", False
    if agyis_bin:
        return f"{quote_systemd_token(agyis_bin)} gui --server --server-port {port_i}", True
    if discovered := shutil.which("agyis"):
        return f"{quote_systemd_token(discovered)} gui --server --server-port {port_i}", True
    py_path = sys.executable or "/usr/bin/python3"
    return f"{quote_systemd_token(py_path)} -m harness.cli gui --server --server-port {port_i}", False


def _resolve_working_dir(working_dir: str | Path | None, *, using_agyis_bin: bool) -> Path:
    """Select a durable WorkingDirectory without pinning to transient worktrees or /tmp."""
    if working_dir is not None:
        return Path(working_dir).expanduser().resolve()
    if using_agyis_bin:
        return Path.home()
    cand = Path(__file__).resolve().parents[2]
    return cand if (cand / "harness").is_dir() and not is_transient_working_dir(cand) else Path.home()


def render_watchtower_unit(
    *,
    port: int = DEFAULT_WATCHTOWER_PORT,
    python_bin: str | None = None,
    agyis_bin: str | None = None,
    working_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> str:
    """Render the opt-in ``agyis-watchtower.service`` user systemd unit file."""
    exec_cmd, using_agyis_bin = _resolve_exec_start(
        port,
        python_bin=python_bin,
        agyis_bin=agyis_bin,
    )
    work_dir = quote_systemd_token(
        str(_resolve_working_dir(working_dir, using_agyis_bin=using_agyis_bin))
    )

    env_lines = [format_systemd_env("PYTHONUNBUFFERED", "1")]
    if not using_agyis_bin:
        from harness.utils.pythonpath import resolve_harness_root

        env_lines.append(format_systemd_env("PYTHONPATH", str(resolve_harness_root())))
    if state_dir is not None and str(state_dir).strip():
        env_lines.append(
            format_systemd_env("WATCHTOWER_STATE_DIR", str(Path(state_dir).expanduser().resolve()))
        )
    if extra_env:
        for key in sorted(extra_env):
            env_lines.append(format_systemd_env(str(key), str(extra_env[key])))
    env_block = "\n".join(env_lines)

    return (
        "[Unit]\n"
        "Description=Agyis Watchtower Live Fleet & Trajectory HTTP Server\n"
        "Documentation=https://github.com/kuasha420/agyis-harness\n"
        "After=default.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={work_dir}\n"
        f"ExecStart={exec_cmd}\n"
        "Nice=10\n"
        "MemoryHigh=128M\n"
        "MemoryMax=256M\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        f"{env_block}\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _err_result(action: str, path: Path, message: str, *, exit_code: int = 1) -> dict[str, Any]:
    return {
        "success": False, "service": WATCHTOWER_SERVICE_NAME, "action": action,
        "path": str(path), "error": message, "exit_code": exit_code,
    }


def _systemctl_error_text(res: subprocess.CompletedProcess[str]) -> str:
    return (res.stderr or res.stdout or f"systemctl exited with code {res.returncode}").strip()


def install_watchtower_service(
    systemd_dir: str | Path | None = None,
    *,
    port: int = DEFAULT_WATCHTOWER_PORT,
    enable: bool = True,
    start_now: bool = False,
    python_bin: str | None = None,
    agyis_bin: str | None = None,
    working_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Install (and optionally enable) the opt-in ``agyis-watchtower.service`` unit."""
    target = get_watchtower_unit_path(systemd_dir)
    unit_text = render_watchtower_unit(
        port=port, python_bin=python_bin, agyis_bin=agyis_bin, working_dir=working_dir, state_dir=state_dir
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(target, unit_text)
        res_reload = run_user_systemctl(["daemon-reload"])
        if res_reload.returncode != 0:
            return _err_result("install", target, _systemctl_error_text(res_reload))
        if enable:
            enable_args = ["enable", "--now", WATCHTOWER_SERVICE_NAME] if start_now else ["enable", WATCHTOWER_SERVICE_NAME]
            res_enable = run_user_systemctl(enable_args)
            if res_enable.returncode != 0:
                return _err_result("install", target, _systemctl_error_text(res_enable))
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return _err_result("install", target, str(exc))
    return {
        "success": True, "service": WATCHTOWER_SERVICE_NAME, "action": "install",
        "installed": True, "enabled": bool(enable), "started": bool(enable and start_now),
        "port": int(port), "path": str(target), "exit_code": 0,
    }


def remove_watchtower_service(systemd_dir: str | Path | None = None) -> dict[str, Any]:
    """Stop, disable, delete the unit file, and reload user systemd."""
    target = get_watchtower_unit_path(systemd_dir)
    existed = target.exists()
    try:
        run_user_systemctl(["stop", WATCHTOWER_SERVICE_NAME])
        run_user_systemctl(["disable", WATCHTOWER_SERVICE_NAME])
        if existed:
            target.unlink()
        res_reload = run_user_systemctl(["daemon-reload"])
        if res_reload.returncode != 0:
            return _err_result("remove", target, _systemctl_error_text(res_reload))
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return _err_result("remove", target, str(exc))
    return {
        "success": True, "service": WATCHTOWER_SERVICE_NAME, "action": "remove",
        "installed": False, "removed": existed, "path": str(target), "exit_code": 0,
    }


def watchtower_service_status(systemd_dir: str | Path | None = None) -> dict[str, Any]:
    """Report installation and runtime status for ``agyis-watchtower.service``."""
    target = get_watchtower_unit_path(systemd_dir)
    if not target.is_file():
        return {
            "success": True, "service": WATCHTOWER_SERVICE_NAME, "action": "status",
            "installed": False, "active": False, "status": "not_installed",
            "path": str(target), "exit_code": 0,
        }
    try:
        res = run_user_systemctl(["status", WATCHTOWER_SERVICE_NAME])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return _err_result("status", target, str(exc))
    if "Failed to connect to bus" in (res.stderr or ""):
        return _err_result("status", target, _systemctl_error_text(res))
    is_active, ok = res.returncode == 0, res.returncode in (0, 3)
    state_label = "active" if is_active else ("inactive" if res.returncode == 3 else f"exit_{res.returncode}")
    return {
        "success": ok, "service": WATCHTOWER_SERVICE_NAME, "action": "status",
        "installed": True, "active": is_active, "status": state_label,
        "path": str(target), "output": (res.stdout or res.stderr or "").rstrip(),
        "exit_code": 0 if ok else 1,
    }


def _control_watchtower_service(action: str, systemd_dir: str | Path | None = None) -> dict[str, Any]:
    """Run start/stop/restart against ``agyis-watchtower.service``."""
    target = get_watchtower_unit_path(systemd_dir)
    if action in ("start", "restart") and not target.is_file():
        return _err_result(action, target, f"Service '{WATCHTOWER_SERVICE_NAME}' is not installed.")
    try:
        res = run_user_systemctl([action, WATCHTOWER_SERVICE_NAME])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return _err_result(action, target, str(exc))
    if res.returncode != 0:
        return _err_result(action, target, _systemctl_error_text(res))
    return {"success": True, "service": WATCHTOWER_SERVICE_NAME, "action": action, "path": str(target), "exit_code": 0}


def manage_watchtower_service(
    action: str,
    *,
    systemd_dir: str | Path | None = None,
    port: int = DEFAULT_WATCHTOWER_PORT,
    enable: bool = True,
    start_now: bool = False,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Central dispatcher for ``agyis gui --watchtower-service <action>`` (systemd, launchd, or schtasks)."""
    if systemd_dir is None and not shutil.which("systemctl"):
        if sys.platform == "win32":
            from harness.utils.schtasks import is_schtasks_available
            if is_schtasks_available():
                from harness.utils.schtasks_services import manage_watchtower_schtasks_service
                return manage_watchtower_schtasks_service(
                    action,
                    port=port,
                    enable=enable,
                    start_now=start_now,
                    state_dir=state_dir,
                )
        from harness.utils.launchd import is_launchd_available
        if is_launchd_available():
            from harness.utils.launchd_services import manage_watchtower_launchd_service
            return manage_watchtower_launchd_service(
                action,
                port=port,
                enable=enable,
                start_now=start_now,
                state_dir=state_dir,
            )
    norm = str(action or "").strip().lower()
    if norm == "install":
        return install_watchtower_service(
            systemd_dir=systemd_dir,
            port=port,
            enable=enable,
            start_now=start_now,
            state_dir=state_dir,
        )
    if norm in ("remove", "uninstall"):
        return remove_watchtower_service(systemd_dir=systemd_dir)
    if norm == "status":
        return watchtower_service_status(systemd_dir=systemd_dir)
    if norm in ("start", "stop", "restart"):
        return _control_watchtower_service(norm, systemd_dir=systemd_dir)
    return _err_result(
        norm or "unknown",
        get_watchtower_unit_path(systemd_dir),
        f"Unknown watchtower service action '{action}'.",
        exit_code=2,
    )


def format_watchtower_service_report(result: Mapping[str, Any]) -> str:
    """Render a concise human-readable status message for CLI output."""
    if not result.get("success"):
        return theme.badge("FAIL", str(result.get("error") or "Watchtower service command failed."))
    action = str(result.get("action") or "")
    svc = str(result.get("service") or WATCHTOWER_SERVICE_NAME)
    if action == "status":
        if not result.get("installed"):
            return theme.badge("INFO", f"{svc} is not installed ({result.get('path', '')}).")
        output = str(result.get("output") or "").strip()
        if output:
            return output
        return theme.badge("PASS" if result.get("active") else "INFO", f"{svc}: {result.get('status', 'unknown')}")
    if action == "install":
        return theme.badge("PASS", f"Installed {svc} on port {result.get('port', DEFAULT_WATCHTOWER_PORT)} ({result.get('path', '')})")
    if action == "remove":
        return theme.badge("PASS", f"Removed {svc} ({result.get('path', '')})")
    return theme.badge("PASS", f"Completed '{action}' for {svc}")


__all__ = [
    "DEFAULT_WATCHTOWER_PORT", "WATCHTOWER_SERVICE_NAME", "format_watchtower_service_report",
    "get_watchtower_unit_path", "install_watchtower_service", "manage_watchtower_service",
    "remove_watchtower_service", "render_watchtower_unit", "watchtower_service_status",
]
