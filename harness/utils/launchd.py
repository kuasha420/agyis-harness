# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib macOS LaunchAgent (`launchd` / `launchctl`) service management."""

from __future__ import annotations

import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.utils.state import atomic_write_bytes

SYNC_LAUNCHD_LABEL = "com.agyis.sync"
WATCHTOWER_LAUNCHD_LABEL = "com.agyis.watchtower"
UPGRADE_LAUNCHD_LABEL = "com.agyis.upgrade"
CRITICAL_LAUNCHD_PREFIXES: Tuple[str, ...] = ("com.agyis.", "agyis-", "com.antigravity.", "antigravity-")

_LAUNCHD_STATE_RE = re.compile(r"^\s*state\s*=\s*(\S+)", re.MULTILINE)
_LAUNCHD_PID_RE = re.compile(r"^\s*pid\s*=\s*(\d+)", re.MULTILINE)
_LAUNCHD_EXIT_RE = re.compile(r"^\s*last exit code\s*=\s*(-?\d+)", re.MULTILINE)


def is_launchd_available() -> bool:
    """Return True when running on macOS with `launchctl` available."""
    return sys.platform == "darwin" and bool(shutil.which("launchctl"))


def launchd_domain() -> str:
    """Return the active per-user launchd GUI domain (`gui/<uid>`)."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return f"gui/{uid}"


def launchd_domains() -> Tuple[str, ...]:
    """Return ordered launchd domains (`gui/<uid>` then headless `user/<uid>` fallback)."""
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return (f"gui/{uid}", f"user/{uid}")


def get_user_launchagents_dir(custom_dir: Optional[Union[str, Path]] = None) -> Path:
    """Return user LaunchAgents directory (`~/Library/LaunchAgents`, overridable via env)."""
    if custom_dir is not None:
        return Path(custom_dir).expanduser()
    env_dir = (os.environ.get("AGYIS_LAUNCHAGENTS_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "Library" / "LaunchAgents"


def get_user_launchd_logs_dir(custom_dir: Optional[Union[str, Path]] = None) -> Path:
    """Return user log directory for Agyis LaunchAgents (`~/Library/Logs/agyis`, overridable via env)."""
    if custom_dir is not None:
        return Path(custom_dir).expanduser()
    env_dir = (os.environ.get("AGYIS_LAUNCHD_LOGS_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / "Library" / "Logs" / "agyis"


def build_launchd_path() -> str:
    """Build a reliable macOS PATH for LaunchAgents (Homebrew, uv/local, Antigravity, system)."""
    home = Path.home()
    entries = [
        str(home / ".local" / "bin"),
        str(home / ".gemini" / "antigravity" / "bin"),
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    return ":".join(dict.fromkeys(entries))


def render_launchd_plist(
    label: str,
    program_arguments: Sequence[str],
    *,
    working_directory: Optional[Union[str, Path]] = None,
    env_vars: Optional[Mapping[str, str]] = None,
    keep_alive: bool = False,
    run_at_load: bool = True,
    start_calendar_interval: Optional[Mapping[str, int]] = None,
    throttle_interval: int = 10,
    log_name: Optional[str] = None,
) -> bytes:
    """Render a valid macOS LaunchAgent XML property list using stdlib `plistlib`."""
    env: Dict[str, str] = {
        "PYTHONUNBUFFERED": "1",
        "PATH": build_launchd_path(),
    }
    if env_vars:
        for k, v in env_vars.items():
            env[str(k)] = str(v)

    payload: Dict[str, Any] = {
        "Label": str(label),
        "ProgramArguments": [str(a) for a in program_arguments],
        "EnvironmentVariables": env,
        "RunAtLoad": bool(run_at_load),
    }
    if working_directory is not None:
        payload["WorkingDirectory"] = str(Path(working_directory).expanduser().resolve())
    if keep_alive:
        payload["KeepAlive"] = {"SuccessfulExit": False}
        payload["ThrottleInterval"] = max(1, int(throttle_interval))
    if start_calendar_interval:
        payload["StartCalendarInterval"] = {str(k): int(v) for k, v in start_calendar_interval.items()}

    logs_dir = get_user_launchd_logs_dir()
    stem = log_name or label
    payload["StandardOutPath"] = str(logs_dir / f"{stem}.out.log")
    payload["StandardErrorPath"] = str(logs_dir / f"{stem}.err.log")
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True)


def run_launchctl(
    args: Sequence[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    """Invoke `launchctl` with bounded timeout and captured text output."""
    if not shutil.which("launchctl"):
        raise FileNotFoundError("launchctl executable not found in PATH")
    return subprocess.run(
        ["launchctl", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _is_not_loaded_err(text: str) -> bool:
    low = (text or "").lower()
    return any(
        tok in low
        for tok in (
            "could not find service",
            "service not found",
            "no such process",
            "input/output error",
            "not loaded",
        )
    )


def _is_already_loaded_err(text: str) -> bool:
    low = (text or "").lower()
    return "already loaded" in low or "service already loaded" in low or "bootstrap failed: 37" in low


def launchd_install_agent(
    label: str,
    plist_path: Path,
    plist_bytes: bytes,
    *,
    load_now: bool = False,
    kickstart: bool = True,
) -> Tuple[bool, str]:
    """Write LaunchAgent plist atomically, create logs dir, and optionally bootstrap it."""
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        get_user_launchd_logs_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    existed = plist_path.exists() or plist_path.is_symlink()
    if plist_path.is_symlink():
        plist_path.unlink()
    atomic_write_bytes(plist_path, plist_bytes, mode=0o644)
    if not load_now:
        return True, f"Installed LaunchAgent plist: {plist_path}"
    if existed or launchd_agent_status(label, plist_path).get("loaded"):
        stop_ok, stop_msg = launchd_stop_agent(label, plist_path)
        if not stop_ok:
            return False, stop_msg
    return launchd_start_agent(label, plist_path, kickstart=kickstart)


def launchd_start_agent(
    label: str,
    plist_path: Path,
    *,
    kickstart: bool = True,
) -> Tuple[bool, str]:
    """Bootstrap (if needed) and optionally kickstart a macOS LaunchAgent via `launchctl`."""
    if not plist_path.is_file():
        return False, f"LaunchAgent plist not found: {plist_path}"
    last_err = ""
    chosen_domain = launchd_domain()
    boot_ok = False
    for domain in launchd_domains():
        try:
            res_boot = run_launchctl(["bootstrap", domain, str(plist_path)])
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            return False, str(exc)
        err_boot = (res_boot.stderr or res_boot.stdout or "").strip()
        if res_boot.returncode == 0 or _is_already_loaded_err(err_boot):
            chosen_domain = domain
            boot_ok = True
            break
        last_err = err_boot or f"launchctl bootstrap exited {res_boot.returncode}"
    if not boot_ok:
        return False, last_err
    if not kickstart:
        return True, f"Loaded {label}"
    target = f"{chosen_domain}/{label}"
    try:
        res_kick = run_launchctl(["kickstart", target])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    err_kick = (res_kick.stderr or res_kick.stdout or "").strip()
    if res_kick.returncode != 0:
        return False, err_kick or f"launchctl kickstart exited {res_kick.returncode}"
    return True, f"Started {label}"


def launchd_stop_agent(label: str, plist_path: Optional[Path] = None) -> Tuple[bool, str]:
    """Stop and unload a macOS LaunchAgent across all candidate domains (`gui/<uid>`, `user/<uid>`)."""
    del plist_path
    booted_any = False
    real_errors: List[str] = []
    for domain in launchd_domains():
        target = f"{domain}/{label}"
        try:
            res = run_launchctl(["bootout", target])
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            return False, str(exc)
        err = (res.stderr or res.stdout or "").strip()
        if res.returncode == 0:
            booted_any = True
        elif not _is_not_loaded_err(err):
            real_errors.append(err or f"launchctl bootout exited {res.returncode}")
    if real_errors and not booted_any:
        return False, real_errors[-1]
    return True, f"Stopped {label}"


def launchd_restart_agent(
    label: str,
    plist_path: Path,
    *,
    only_if_loaded: bool = False,
    kickstart: bool = True,
) -> Tuple[bool, str]:
    """Restart a macOS LaunchAgent via `launchctl kickstart -k` (or clean bootout+bootstrap if `kickstart=False`)."""
    if not plist_path.is_file():
        return False, f"LaunchAgent plist not found: {plist_path}"
    status = launchd_agent_status(label, plist_path)
    if not status.get("loaded"):
        if only_if_loaded:
            return False, "not_loaded"
        return launchd_start_agent(label, plist_path, kickstart=kickstart)
    if not kickstart:
        stop_ok, stop_msg = launchd_stop_agent(label, plist_path)
        if not stop_ok:
            return False, stop_msg
        return launchd_start_agent(label, plist_path, kickstart=False)
    target_domain = status.get("domain") or launchd_domain()
    target = f"{target_domain}/{label}"
    try:
        res = run_launchctl(["kickstart", "-k", target])
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)
    err = (res.stderr or res.stdout or "").strip()
    if res.returncode != 0:
        return False, err or f"launchctl kickstart -k exited {res.returncode}"
    return True, f"Restarted {label}"


def launchd_uninstall_agent(label: str, plist_path: Path) -> Tuple[bool, str]:
    """Bootout and remove a macOS LaunchAgent plist."""
    ok, msg = launchd_stop_agent(label, plist_path)
    if not ok:
        return False, msg
    try:
        if plist_path.exists() or plist_path.is_symlink():
            plist_path.unlink()
    except OSError as exc:
        return False, str(exc)
    return True, f"Uninstalled {label}"


def launchd_agent_status(label: str, plist_path: Path) -> Dict[str, Any]:
    """Inspect a macOS LaunchAgent via `launchctl print` across `gui/<uid>` and `user/<uid>`."""
    installed = plist_path.is_file()
    if not installed:
        return {
            "service": label,
            "installed": False,
            "loaded": False,
            "active": False,
            "state": "not_installed",
            "pid": None,
            "last_exit_code": None,
            "domain": None,
            "path": str(plist_path),
            "output": "",
        }
    last_raw = ""
    had_exc = False
    had_non_exc = False
    for domain in launchd_domains():
        target = f"{domain}/{label}"
        try:
            res = run_launchctl(["print", target], timeout=5.0)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            had_exc = True
            last_raw = str(exc)
            continue
        had_non_exc = True
        raw = (res.stdout or res.stderr or "").strip()
        if res.returncode != 0:
            last_raw = raw
            continue
        m_state = _LAUNCHD_STATE_RE.search(raw)
        m_pid = _LAUNCHD_PID_RE.search(raw)
        m_exit = _LAUNCHD_EXIT_RE.search(raw)
        pid = int(m_pid.group(1)) if m_pid else None
        last_exit = int(m_exit.group(1)) if m_exit else None
        raw_state = (m_state.group(1).lower() if m_state else "")
        active = raw_state == "running" or (pid is not None and pid > 0)
        if active:
            norm_state = "active"
        elif last_exit is not None and last_exit != 0:
            norm_state = "failed"
        else:
            norm_state = "loaded"
        return {
            "service": label,
            "installed": True,
            "loaded": True,
            "active": active,
            "state": norm_state,
            "pid": pid,
            "last_exit_code": last_exit,
            "domain": domain,
            "path": str(plist_path),
            "output": raw,
        }
    return {
        "service": label,
        "installed": True,
        "loaded": False,
        "active": False,
        "state": "unknown" if (had_exc and not had_non_exc) else "inactive",
        "pid": None,
        "last_exit_code": None,
        "domain": None,
        "path": str(plist_path),
        "output": last_raw,
    }


def list_failed_launchd_agents(
    prefixes: Sequence[str] = CRITICAL_LAUNCHD_PREFIXES,
) -> List[Tuple[str, int]]:
    """Return `(label, exit_status)` pairs for failed user LaunchAgents matching prefixes."""
    if not is_launchd_available():
        return []
    try:
        res = run_launchctl(["list"], timeout=3.0)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return []
    if res.returncode != 0:
        return []
    failed: List[Tuple[str, int]] = []
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid_s, status_s, label = parts[0], parts[1], parts[2].strip()
        if pid_s != "-" or not any(label.startswith(pfx) for pfx in prefixes):
            continue
        try:
            code = int(status_s)
        except ValueError:
            continue
        if code != 0:
            failed.append((label, code))
    return failed


__all__ = [
    "CRITICAL_LAUNCHD_PREFIXES",
    "SYNC_LAUNCHD_LABEL",
    "UPGRADE_LAUNCHD_LABEL",
    "WATCHTOWER_LAUNCHD_LABEL",
    "build_launchd_path",
    "get_user_launchagents_dir",
    "get_user_launchd_logs_dir",
    "is_launchd_available",
    "launchd_agent_status",
    "launchd_domain",
    "launchd_domains",
    "launchd_install_agent",
    "launchd_restart_agent",
    "launchd_start_agent",
    "launchd_stop_agent",
    "launchd_uninstall_agent",
    "list_failed_launchd_agents",
    "render_launchd_plist",
    "run_launchctl",
]
