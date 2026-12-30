# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Opt-in systemd user service and daily timer for background self-upgrade (`agyis upgrade --service`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, Optional, Union

from harness.utils import theme
from harness.utils.systemd import (
    get_user_systemd_dir,
    is_transient_working_dir,
    quote_systemd_token,
    run_user_systemctl,
)

SERVICE_NAME = "agyis-upgrade.service"
TIMER_NAME = "agyis-upgrade.timer"


def get_upgrade_systemd_dir(systemd_dir: Optional[Union[str, Path]] = None) -> Path:
    """Return the destination directory for user systemd unit and timer files."""
    return get_user_systemd_dir(systemd_dir)


_quote_systemd_token = quote_systemd_token
_is_transient_dir = is_transient_working_dir


def _resolve_working_dir(working_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolve a stable non-transient WorkingDirectory for systemd unit execution."""
    if working_dir:
        return Path(working_dir).resolve()
    cand = Path(__file__).resolve().parents[2]
    if (cand / "harness").is_dir() and not _is_transient_dir(cand):
        return cand
    try:
        cwd_resolved = Path.cwd().resolve()
    except OSError:
        cwd_resolved = None
    if cwd_resolved is not None and (cwd_resolved / "harness").is_dir() and not _is_transient_dir(cwd_resolved):
        return cwd_resolved
    return Path.home()


def resolve_preferred_agyis_binary() -> Optional[str]:
    """Resolve agyis executable preferring uv tool bin directories over PATH."""
    candidates: list[Path] = []
    for env_key in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME"):
        raw = (os.environ.get(env_key) or "").strip()
        if raw:
            candidates.append(Path(raw).expanduser() / "agyis")
    candidates.append(Path.home() / ".local" / "bin" / "agyis")
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which("agyis")


def generate_upgrade_service(
    agyis_bin: Optional[str] = None,
    working_dir: Optional[Union[str, Path]] = None,
) -> str:
    """Generate the systemd user oneshot service unit for agyis-upgrade.service."""
    work_dir = _quote_systemd_token(str(_resolve_working_dir(working_dir)))
    if agyis_bin:
        exec_cmd = f"{_quote_systemd_token(agyis_bin)} upgrade --auto --plugins"
    else:
        discovered_agyis = resolve_preferred_agyis_binary()
        if discovered_agyis:
            exec_cmd = f"{_quote_systemd_token(discovered_agyis)} upgrade --auto --plugins"
        else:
            py_path = sys.executable or "/usr/bin/python3"
            exec_cmd = f"{_quote_systemd_token(py_path)} -m harness.cli upgrade --auto --plugins"

    return f"""[Unit]
Description=Agyis Harness Automatic Self-Upgrade Service
Documentation=https://github.com/kuasha420/agyis-harness
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory={work_dir}
ExecStart={exec_cmd}
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
"""


def generate_upgrade_timer() -> str:
    """Generate the daily systemd user timer unit for agyis-upgrade.timer."""
    return f"""[Unit]
Description=Daily Agyis Harness Self-Upgrade Timer
Documentation=https://github.com/kuasha420/agyis-harness

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true
Unit={SERVICE_NAME}

[Install]
WantedBy=timers.target
"""


def _run_systemctl(args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    """Invoke systemctl --user with standard timeout and output capture."""
    return run_user_systemctl(args, timeout=timeout)


def _handle_systemctl_error(err_str: str) -> None:
    """Print formatted diagnostics for systemd user session failures."""
    if "Failed to connect to bus" in err_str or "not been booted with systemd" in err_str:
        sys.stderr.write(
            theme.badge("FAIL", "Unable to communicate with systemd user session bus.", stream=sys.stderr) + "\n"
            f"  • Verbatim error: {err_str.strip()}\n"
            "  • Diagnosis: Systemd user session is inactive or XDG_RUNTIME_DIR is not set.\n"
        )
    else:
        sys.stderr.write(theme.badge("FAIL", f"systemctl command failed: {err_str.strip()}", stream=sys.stderr) + "\n")


def _missing_systemctl_error(json_output: bool, action: str) -> int:
    if json_output:
        print(json.dumps({"success": False, "action": action, "error": "systemctl not found"}, indent=2))
    else:
        sys.stderr.write(theme.badge("FAIL", "systemctl command not found.", stream=sys.stderr) + "\n")
    return 1


def _install_upgrade_units(target_dir: Path, json_output: bool) -> int:
    service_path = target_dir / SERVICE_NAME
    timer_path = target_dir / TIMER_NAME
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        for p in (service_path, timer_path):
            if p.is_symlink():
                p.unlink()
        service_path.write_text(generate_upgrade_service(), encoding="utf-8")
        timer_path.write_text(generate_upgrade_timer(), encoding="utf-8")
        res_reload = _run_systemctl(["daemon-reload"])
        if res_reload.returncode != 0:
            _handle_systemctl_error(res_reload.stderr)
            return 1
        res_enable = _run_systemctl(["enable", TIMER_NAME])
        if res_enable.returncode != 0:
            _handle_systemctl_error(res_enable.stderr)
            return 1
    except subprocess.TimeoutExpired:
        sys.stderr.write(theme.badge("FAIL", "Timed out communicating with systemd daemon.", stream=sys.stderr) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(theme.badge("FAIL", f"Failed to install upgrade timer: {exc}", stream=sys.stderr) + "\n")
        return 1

    if json_output:
        print(json.dumps({
            "success": True,
            "action": "install",
            "service": SERVICE_NAME,
            "timer": TIMER_NAME,
            "service_path": str(service_path),
            "timer_path": str(timer_path),
        }, indent=2))
    else:
        print(theme.badge("PASS", f"Installed {service_path} and {timer_path}"))
        print(theme.badge("PASS", f"Enabled {TIMER_NAME}"))
    return 0


def _status_upgrade_units(target_dir: Path, json_output: bool) -> int:
    service_path = target_dir / SERVICE_NAME
    timer_path = target_dir / TIMER_NAME
    broken = [p for p in (service_path, timer_path) if p.is_symlink() and not p.exists()]
    if broken:
        msg = (
            f"Broken systemd unit symlink(s): {', '.join(str(p) for p in broken)}. "
            "Run 'agyis upgrade --service install' or 'uninstall'."
        )
        if json_output:
            print(json.dumps({
                "service": SERVICE_NAME,
                "timer": TIMER_NAME,
                "installed": False,
                "active": False,
                "status": "broken_symlink",
                "broken_paths": [str(p) for p in broken],
                "error": msg,
            }, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", msg, stream=sys.stderr) + "\n")
        return 1
    if not timer_path.exists() or not service_path.exists():
        if json_output:
            print(json.dumps({"service": SERVICE_NAME, "timer": TIMER_NAME, "installed": False, "active": False, "status": "not_installed"}, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Timer '{TIMER_NAME}' is not installed at {target_dir}.", stream=sys.stderr) + "\n")
        return 1
    try:
        res = _run_systemctl(["status", TIMER_NAME])
        if "Failed to connect to bus" in res.stderr:
            _handle_systemctl_error(res.stderr)
            return 1
        is_active = res.returncode == 0
        if json_output:
            print(json.dumps({
                "service": SERVICE_NAME,
                "timer": TIMER_NAME,
                "installed": True,
                "active": is_active,
                "exit_code": res.returncode,
                "output": res.stdout,
            }, indent=2))
        else:
            print((res.stdout or res.stderr).rstrip())
        return 0 if res.returncode in (0, 3) else 1
    except subprocess.TimeoutExpired:
        sys.stderr.write(theme.badge("FAIL", "Timed out querying systemd timer status.", stream=sys.stderr) + "\n")
        return 1


def _control_upgrade_timer(action: str, target_dir: Path, json_output: bool) -> int:
    timer_path = target_dir / TIMER_NAME
    if action in ("start", "restart"):
        if timer_path.is_symlink() and not timer_path.exists():
            msg = f"Timer '{TIMER_NAME}' at {timer_path} is a broken symlink. Run 'agyis upgrade --service install' first."
            if json_output:
                print(json.dumps({"success": False, "action": action, "error": msg}, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", msg, stream=sys.stderr) + "\n")
            return 1
        if not timer_path.exists():
            msg = f"Timer '{TIMER_NAME}' is not installed. Run 'agyis upgrade --service install' first."
            if json_output:
                print(json.dumps({"success": False, "action": action, "error": msg}, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", msg, stream=sys.stderr) + "\n")
            return 1
    try:
        res = _run_systemctl([action, TIMER_NAME])
        if res.returncode != 0:
            _handle_systemctl_error(res.stderr)
            return 1
    except subprocess.TimeoutExpired:
        sys.stderr.write(theme.badge("FAIL", f"Timed out running systemctl {action} {TIMER_NAME}.", stream=sys.stderr) + "\n")
        return 1
    if json_output:
        print(json.dumps({"success": True, "action": action, "timer": TIMER_NAME}, indent=2))
    else:
        print(theme.badge("PASS", f"{action.title()}ed {TIMER_NAME}"))
    return 0


def _is_benign_unit_absent_err(stderr: str) -> bool:
    """Return True when systemctl reports an expected non-loaded or absent unit error."""
    low = (stderr or "").lower()
    return any(tok in low for tok in ("not loaded", "not found", "does not exist", "no such file", "not active", "not enabled"))


def _uninstall_upgrade_units(target_dir: Path, json_output: bool) -> int:
    service_path = target_dir / SERVICE_NAME
    timer_path = target_dir / TIMER_NAME
    try:
        for cmd in (["stop", TIMER_NAME], ["stop", SERVICE_NAME], ["disable", TIMER_NAME]):
            res = _run_systemctl(cmd)
            if res.returncode != 0:
                err_txt = (res.stderr or res.stdout or "").strip()
                if not _is_benign_unit_absent_err(err_txt):
                    _handle_systemctl_error(err_txt or f"exit {res.returncode}")
                    return 1
        for p in (timer_path, service_path):
            if p.exists() or p.is_symlink():
                p.unlink()
        res_reload = _run_systemctl(["daemon-reload"])
        if res_reload.returncode != 0:
            _handle_systemctl_error(res_reload.stderr or res_reload.stdout or f"exit {res_reload.returncode}")
            return 1
    except subprocess.TimeoutExpired:
        sys.stderr.write(theme.badge("FAIL", "Timed out uninstalling upgrade timer.", stream=sys.stderr) + "\n")
        return 1
    if json_output:
        print(json.dumps({"success": True, "action": "uninstall", "service": SERVICE_NAME, "timer": TIMER_NAME}, indent=2))
    else:
        print(theme.badge("PASS", f"Uninstalled {SERVICE_NAME} and {TIMER_NAME}"))
    return 0


def manage_upgrade_service(
    action: str,
    *,
    systemd_dir: Optional[Union[str, Path]] = None,
    json_output: bool = False,
) -> int:
    """Manage opt-in agyis-upgrade service/timer (systemd on Linux, LaunchAgent on macOS, Task Scheduler on Windows)."""
    if not shutil.which("systemctl"):
        if systemd_dir is None:
            if sys.platform == "win32":
                from harness.utils.schtasks import is_schtasks_available
                if is_schtasks_available():
                    from harness.utils.schtasks_services import manage_upgrade_schtasks_service
                    return manage_upgrade_schtasks_service(
                        action,
                        json_output=json_output,
                        agyis_bin=resolve_preferred_agyis_binary(),
                    )
            from harness.utils.launchd import is_launchd_available
            if is_launchd_available():
                from harness.utils.launchd_services import manage_upgrade_launchd_service
                return manage_upgrade_launchd_service(
                    action,
                    json_output=json_output,
                    agyis_bin=resolve_preferred_agyis_binary(),
                )
        return _missing_systemctl_error(json_output, action)
    target_dir = get_upgrade_systemd_dir(systemd_dir)
    dispatch = {
        "install": lambda: _install_upgrade_units(target_dir, json_output),
        "status": lambda: _status_upgrade_units(target_dir, json_output),
        "start": lambda: _control_upgrade_timer("start", target_dir, json_output),
        "stop": lambda: _control_upgrade_timer("stop", target_dir, json_output),
        "restart": lambda: _control_upgrade_timer("restart", target_dir, json_output),
        "uninstall": lambda: _uninstall_upgrade_units(target_dir, json_output),
    }
    handler = dispatch.get(action)
    if not handler:
        sys.stderr.write(
            theme.badge(
                "FAIL",
                f"Unknown service action '{action}'. Choose from: install, status, start, stop, restart, uninstall.",
                stream=sys.stderr,
            ) + "\n"
        )
        return 2
    return handler()


__all__ = [
    "SERVICE_NAME",
    "TIMER_NAME",
    "generate_upgrade_service",
    "generate_upgrade_timer",
    "get_upgrade_systemd_dir",
    "manage_upgrade_service",
    "resolve_preferred_agyis_binary",
]
