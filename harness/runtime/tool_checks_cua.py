# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Optional CUA (cua-driver) computer-use toolchain checks and healing."""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from harness.runtime.tool_checks_common import version_less_than
from harness.utils.jsonc import loads_jsonc
from harness.utils.state import atomic_write_json

MIN_CUA_VERSION: Tuple[int, int, int] = (0, 35, 2)
MIN_CUA_GRANT_VERSION: Tuple[int, int, int] = (0, 70, 0)
CUA_SERVER_NAMES: frozenset[str] = frozenset({"cua-driver", "cua_driver"})
CUA_WAYLAND_ENV_KEY = "CUA_DRIVER_RS_ENABLE_WAYLAND"
CUA_EXISTING_PROFILE_GRANT = "existing-profile"
CUA_EXISTING_PROFILE_GRANT_ENV_KEY = "AGYIS_CUA_EXISTING_PROFILE_GRANT"
CUA_READONLY_TOOLS: frozenset[str] = frozenset({
    "list_apps", "list_windows", "get_window_state", "verify_state", "clipboard_read",
    "get_screen_size", "get_desktop_state", "get_cursor_position", "get_agent_cursor_state",
    "check_permissions", "health_report", "get_config", "get_accessibility_tree", "zoom",
    "get_browser_state", "get_recording_state", "get_session", "list_sessions",
    "get_guide", "check_for_update", "parse_visual_regions",
})
CUA_OBSERVATION_LOOP_TOOLS: frozenset[str] = frozenset({
    "get_window_state", "get_desktop_state", "verify_state", "zoom", "list_windows",
    "list_apps", "get_browser_state", "parse_visual_regions", "get_cursor_position",
    "health_report", "check_permissions",
})

_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _cua_mcp_config_candidates(mcp_config_path: Optional[Path] = None) -> List[Path]:
    """Return explicit mcp_config_path or the 4 standard Antigravity config surfaces."""
    if mcp_config_path is not None:
        return [mcp_config_path]
    home = Path.home()
    return [
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".gemini" / "antigravity" / "mcp_config.json",
        home / ".gemini" / "antigravity-cli" / "mcp_config.json",
        home / ".gemini" / "antigravity-ide" / "mcp_config.json",
    ]


def find_cua_binary() -> Optional[str]:
    """Zero-subprocess lookup preferring stable cua-driver symlinks over versioned paths."""
    home = Path.home()
    candidates: List[Path] = [home / ".local" / "bin" / "cua-driver"]
    which_bin = shutil.which("cua-driver")
    if which_bin:
        candidates.append(Path(which_bin))
    candidates.append(home / ".cua-driver" / "current" / "cua-driver")

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


def parse_cua_version(raw: str) -> Optional[Tuple[int, int, int]]:
    """Parse semantic version (major, minor, patch) from cua-driver --version output."""
    if not isinstance(raw, str):
        return None
    m = _VERSION_RE.search(raw)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _is_env_opted_out(env: Dict[str, Any], key: str) -> bool:
    """Return True if an env key is explicitly set to a falsy opt-out value."""
    return str(env.get(key, "")).strip().lower() in ("0", "false", "no", "off")


def _get_enabled_cua_mcp_entry(mcp_config_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Return the first enabled cua-driver MCP server entry dict, or None."""
    for target in _cua_mcp_config_candidates(mcp_config_path):
        try:
            if not target.is_file():
                continue
            data = loads_jsonc(target.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            servers = data.get("mcpServers")
            if not isinstance(servers, dict):
                continue
            for srv_name in CUA_SERVER_NAMES:
                srv_def = servers.get(srv_name)
                if not isinstance(srv_def, dict):
                    continue
                disabled_val = srv_def.get("disabled", False)
                is_disabled = (
                    disabled_val.strip().lower() in ("true", "1", "yes")
                    if isinstance(disabled_val, str)
                    else bool(disabled_val)
                )
                if not is_disabled:
                    return srv_def
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError):
            continue
    return None


def _args_have_existing_profile_grant(args: Sequence[Any]) -> bool:
    """Return True if args include --grant existing-profile or --grant=existing-profile."""
    str_args = [str(a) for a in args]
    for idx, item in enumerate(str_args):
        if item == f"--grant={CUA_EXISTING_PROFILE_GRANT}":
            return True
        if item == "--grant" and idx + 1 < len(str_args) and str_args[idx + 1] == CUA_EXISTING_PROFILE_GRANT:
            return True
    return False


def is_cua_mcp_configured(mcp_config_path: Optional[Path] = None) -> bool:
    """Check if cua-driver MCP server is registered and enabled in Antigravity config."""
    return _get_enabled_cua_mcp_entry(mcp_config_path) is not None


def is_wayland_environment(os_family: Optional[str] = None) -> bool:
    """Return True when running inside a Linux Wayland session."""
    fam = (os_family or platform.system()).strip().lower()
    if fam in ("darwin", "macos", "windows", "win32"):
        return False
    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    wayland_display = os.environ.get("WAYLAND_DISPLAY", "").strip()
    return session_type == "wayland" or bool(wayland_display)


def get_cua_mcp_wayland_setting(mcp_config_path: Optional[Path] = None) -> Optional[str]:
    """Return configured CUA_DRIVER_RS_ENABLE_WAYLAND value from enabled cua-driver MCP entry."""
    entry = _get_enabled_cua_mcp_entry(mcp_config_path)
    if entry is None:
        return None
    env = entry.get("env")
    if isinstance(env, dict) and CUA_WAYLAND_ENV_KEY in env and env[CUA_WAYLAND_ENV_KEY] is not None:
        return str(env[CUA_WAYLAND_ENV_KEY]).strip()
    return None


def get_cua_mcp_args(mcp_config_path: Optional[Path] = None) -> List[str]:
    """Return configured args list from enabled cua-driver MCP entry."""
    entry = _get_enabled_cua_mcp_entry(mcp_config_path)
    if entry is None:
        return []
    raw_args = entry.get("args")
    if not isinstance(raw_args, list):
        return []
    return [str(a) for a in raw_args]


def get_cua_existing_profile_grant_setting(mcp_config_path: Optional[Path] = None) -> Optional[str]:
    """Return 'granted', 'opted_out', or None for cua-driver existing-profile browser grant."""
    entry = _get_enabled_cua_mcp_entry(mcp_config_path)
    if entry is None:
        return None
    raw_args = entry.get("args")
    args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    if _args_have_existing_profile_grant(args):
        return "granted"
    env = entry.get("env")
    if isinstance(env, dict) and _is_env_opted_out(env, CUA_EXISTING_PROFILE_GRANT_ENV_KEY):
        return "opted_out"
    return None


def cua_supports_existing_profile_grant(
    cua_bin: Optional[str] = None,
    parsed_ver: Optional[Tuple[int, int, int]] = None,
) -> bool:
    """Return True if the installed cua-driver supports '--grant existing-profile'."""
    if parsed_ver is not None:
        return not version_less_than(parsed_ver, MIN_CUA_GRANT_VERSION)
    if cua_bin and Path(cua_bin).is_file():
        try:
            proc = subprocess.run(
                [cua_bin, "mcp", "--help"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            return "--grant" in combined and CUA_EXISTING_PROFILE_GRANT in combined
        except (subprocess.SubprocessError, OSError):
            return False
    return True


def configure_cua_mcp_server(
    cua_bin: Optional[str] = None,
    mcp_config_path: Optional[Path] = None,
    dry_run: bool = False,
    enable_wayland: Optional[bool] = None,
    grant_existing_profile: Optional[bool] = None,
) -> Dict[str, Any]:
    """Atomically register mcpServers['cua-driver'] preserving existing servers, args, and env keys."""
    resolved_bin = cua_bin or find_cua_binary()
    target = mcp_config_path or (Path.home() / ".gemini" / "config" / "mcp_config.json")
    if not resolved_bin:
        return {"configured": False, "path": str(target), "dry_run": dry_run, "error": "cua-driver binary not found on workstation."}

    data: Dict[str, Any] = {}
    if target.is_file():
        try:
            loaded = loads_jsonc(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return {"configured": False, "path": str(target), "dry_run": dry_run, "error": f"Failed reading {target}: {exc}"}

    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers

    existing = servers.get("cua-driver")
    entry: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    entry["command"] = resolved_bin
    raw_args = entry.get("args")
    args: List[str] = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
    if "mcp" not in args:
        args.insert(0, "mcp")
    entry.pop("disabled", None)

    want_wayland = is_wayland_environment() if enable_wayland is None else bool(enable_wayland)
    existing_env = entry.get("env")
    env: Dict[str, Any] = dict(existing_env) if isinstance(existing_env, dict) else {}
    if want_wayland and CUA_WAYLAND_ENV_KEY not in env:
        env[CUA_WAYLAND_ENV_KEY] = "1"
    if env:
        entry["env"] = env

    grant_opted_out = _is_env_opted_out(env, CUA_EXISTING_PROFILE_GRANT_ENV_KEY)
    want_grant = (not grant_opted_out) if grant_existing_profile is None else bool(grant_existing_profile)
    if want_grant and not _args_have_existing_profile_grant(args):
        args.extend(["--grant", CUA_EXISTING_PROFILE_GRANT])
    entry["args"] = args

    servers["cua-driver"] = entry

    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(target, data, indent=2)

    env_dict = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    return {
        "configured": True,
        "path": str(target),
        "command": resolved_bin,
        "dry_run": dry_run,
        "wayland_enabled": str(env_dict.get(CUA_WAYLAND_ENV_KEY, "")).strip() == "1",
        "existing_profile_granted": _args_have_existing_profile_grant(args),
        "args": list(args),
        "error": None,
    }


def _read_magic_prefix(path: Path, size: int = 64) -> Optional[bytes]:
    """Read up to `size` leading bytes from `path` without spawning a subprocess."""
    try:
        if not path.is_file():
            return None
        with path.open("rb") as fh:
            return fh.read(size)
    except OSError:
        return None


def check_linux_browser_wrapper(
    os_family: Optional[str] = None,
    browser_candidates: Optional[Sequence[Path]] = None,
    direct_elf_candidates: Optional[Sequence[Path]] = None,
    chrome_flags_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Detect shell-wrapper browser launchers on Linux that cause isolated_new owner mismatches."""
    fam = (os_family or platform.system()).strip().lower()
    if fam != "linux":
        return {
            "checked": False,
            "wrapper_detected": False,
            "wrappers": [],
            "direct_elf_candidates": [],
            "chrome_flags_conf": None,
            "hint": None,
        }

    launchers = browser_candidates or (
        Path("/usr/bin/google-chrome-stable"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/microsoft-edge-stable"),
    )
    elf_paths = direct_elf_candidates or (
        Path("/opt/google/chrome/chrome"),
        Path("/usr/lib/chromium/chromium"),
        Path("/opt/microsoft/msedge/msedge"),
    )

    wrappers: List[str] = []
    for cand in launchers:
        head = _read_magic_prefix(cand)
        if head is not None and head.startswith(b"#!"):
            wrappers.append(str(cand))

    elfs: List[str] = []
    for cand in elf_paths:
        head = _read_magic_prefix(cand)
        if head is not None and head.startswith(b"\x7fELF"):
            elfs.append(str(cand))

    if chrome_flags_path is not None:
        flags_path = chrome_flags_path
    else:
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        flags_path = (Path(xdg_cfg) if xdg_cfg else Path.home() / ".config") / "chrome-flags.conf"
    try:
        chrome_flags_conf = str(flags_path) if flags_path.is_file() else None
    except OSError:
        chrome_flags_conf = None

    wrapper_detected = bool(wrappers)
    hint = (
        "Shell-wrapper browser launcher(s) detected on Linux (e.g., Arch Linux); "
        "browser_prepare(allow_launch=true, profile={\"mode\":\"isolated_new\"}) can fail with "
        "browser_endpoint_owner_mismatch. Pass the live ELF pid to browser_prepare or use "
        "strategy={\"kind\":\"existing_profile\"} with --grant existing-profile."
        if wrapper_detected
        else None
    )
    return {
        "checked": True,
        "wrapper_detected": wrapper_detected,
        "wrappers": wrappers,
        "direct_elf_candidates": elfs,
        "chrome_flags_conf": chrome_flags_conf,
        "hint": hint,
    }


def check_cua_display_prerequisites(os_family: Optional[str] = None) -> Dict[str, Any]:
    """Fast-path environment and platform prerequisite check for desktop automation."""
    fam = (os_family or platform.system()).strip().lower()
    if fam in ("darwin", "macos"):
        return {
            "os": "darwin",
            "ready": True,
            "hints": [
                "Ensure Accessibility & Screen Recording TCC permissions are granted.",
                "Run 'cua-driver permissions grant' if permission prompts were dismissed.",
            ],
        }
    if fam in ("windows", "win32"):
        return {
            "os": "windows",
            "ready": True,
            "hints": ["Run 'cua-driver autostart kick' if the background driver is inactive."],
        }

    display = os.environ.get("DISPLAY", "").strip()
    wayland = os.environ.get("WAYLAND_DISPLAY", "").strip()
    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
    has_display = bool(display or wayland)
    is_wayland = bool(wayland or session_type.lower() == "wayland")
    hints: List[str] = []
    if not has_display:
        hints.append("No DISPLAY or WAYLAND_DISPLAY set (headless/SSH shell without GUI session).")
    if is_wayland:
        hints.append(
            f"Wayland session detected; ensure {CUA_WAYLAND_ENV_KEY}=1 is set in cua-driver MCP env."
        )
    if wayland and not display:
        hints.append("Wayland session without XWayland DISPLAY; verify xdg-desktop-portal and at-spi2.")
    else:
        hints.append("Verify AT-SPI2 accessibility bus (at-spi) and xdg-desktop-portal are active.")
    return {
        "os": "linux",
        "ready": has_display,
        "is_wayland": is_wayland,
        "display": display or None,
        "wayland_display": wayland or None,
        "session_type": session_type or None,
        "hints": hints,
    }


def check_kde_kwin_capture(
    os_family: Optional[str] = None,
    is_wayland: Optional[bool] = None,
    desktop_entry_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Zero-subprocess check for KDE/KWin Wayland kwin-capture desktop registration."""
    fam = (os_family or platform.system()).strip().lower()
    if fam != "linux":
        return {
            "applicable": False,
            "is_kde": False,
            "is_wayland": False,
            "desktop_entry_present": False,
            "desktop_entry_path": None,
            "hint": None,
        }

    if is_wayland is None:
        wayland_display = os.environ.get("WAYLAND_DISPLAY", "").strip()
        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        wayland_active = bool(wayland_display or session_type == "wayland")
    else:
        wayland_active = bool(is_wayland)

    desktop_env = " ".join(
        part.strip().lower()
        for part in (os.environ.get("XDG_CURRENT_DESKTOP", ""), os.environ.get("DESKTOP_SESSION", ""))
        if part.strip()
    )
    is_kde = ("kde" in desktop_env) or ("plasma" in desktop_env)
    entry_path = desktop_entry_path or (Path.home() / ".local" / "share" / "applications" / "ai.cua.driver.desktop")
    entry_present = entry_path.is_file()
    applicable = wayland_active and is_kde
    hint: Optional[str] = None
    if applicable and not entry_present:
        hint = (
            "KDE/KWin Wayland detected without ai.cua.driver.desktop; run "
            "'cua-driver kwin-capture on' for exact KWin window discovery & Chrome window_id binding."
        )
    return {
        "applicable": applicable,
        "is_kde": is_kde,
        "is_wayland": wayland_active,
        "desktop_entry_present": entry_present,
        "desktop_entry_path": str(entry_path),
        "hint": hint,
    }


def check_cua_tooling(
    cua: bool = False,
    mcp_config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Audit optional cua-driver computer-use toolchain (fast-path by default, deep with cua=True)."""
    bin_path = find_cua_binary()
    if not cua:
        if not bin_path:
            return {
                "status": "optional_missing",
                "fast_path": True,
                "installed": False,
                "binary": None,
                "mcp_configured": False,
                "message": "Cua Driver not detected (optional computer-use toolchain).",
            }
        return {
            "status": "ok",
            "fast_path": True,
            "installed": True,
            "binary": bin_path,
            "mcp_configured": is_cua_mcp_configured(mcp_config_path=mcp_config_path),
            "message": f"Cua Driver detected at {bin_path} (run with --cua for deep audit).",
        }

    prereqs = check_cua_display_prerequisites()
    wrapper_info = check_linux_browser_wrapper()
    if wrapper_info.get("wrapper_detected") and wrapper_info.get("hint"):
        prereqs["hints"].append(wrapper_info["hint"])
    kwin_info = check_kde_kwin_capture(is_wayland=bool(prereqs.get("is_wayland")))
    if kwin_info.get("hint"):
        prereqs["hints"].append(kwin_info["hint"])
    if not bin_path:
        return {
            "status": "warning",
            "fast_path": False,
            "installed": False,
            "binary": None,
            "version": None,
            "mcp_configured": False,
            "existing_profile_grant": None,
            "mcp_args": [],
            "linux_browser_wrapper": wrapper_info,
            "kde_kwin_capture": kwin_info,
            "prerequisites": prereqs,
            "details": "cua-driver binary not found.",
            "remediation": (
                "Install cua-driver >= 0.35.2 via official install.sh, then run "
                "'agyis doctor --cua --heal' or 'agy mcp add cua-driver \"$(command -v cua-driver)\" mcp'."
            ),
        }

    raw_ver = ""
    parsed_ver: Optional[Tuple[int, int, int]] = None
    try:
        proc = subprocess.run(
            [bin_path, "--version"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        raw_ver = (proc.stdout or proc.stderr or "").strip()
        parsed_ver = parse_cua_version(raw_ver)
    except (subprocess.SubprocessError, OSError):
        parsed_ver = None

    ver_str = ".".join(str(x) for x in parsed_ver) if parsed_ver else (raw_ver or "unknown")
    mcp_ok = is_cua_mcp_configured(mcp_config_path=mcp_config_path)
    wayland_session = bool(prereqs.get("is_wayland"))
    wayland_env = get_cua_mcp_wayland_setting(mcp_config_path=mcp_config_path)
    supports_grant = cua_supports_existing_profile_grant(cua_bin=bin_path, parsed_ver=parsed_ver)
    grant_setting = get_cua_existing_profile_grant_setting(mcp_config_path=mcp_config_path)
    mcp_args = get_cua_mcp_args(mcp_config_path=mcp_config_path)
    min_ver_str = ".".join(str(x) for x in MIN_CUA_VERSION)

    issues: List[str] = []
    remediations: List[str] = []
    if parsed_ver is None:
        issues.append(f"Could not parse cua-driver version from '{raw_ver or 'empty'}'.")
        remediations.append("Reinstall cua-driver >= 0.35.2 via install.sh.")
    elif version_less_than(parsed_ver, MIN_CUA_VERSION):
        issues.append(f"cua-driver {ver_str} is below minimum {min_ver_str}.")
        remediations.append("Upgrade cua-driver via install.sh to >= 0.35.2.")
    if not mcp_ok:
        issues.append("cua-driver MCP server is not registered in Antigravity mcp_config.json.")
        remediations.append(
            "Run 'agyis doctor --cua --heal' or 'agy mcp add cua-driver \"$(command -v cua-driver)\" mcp'."
        )
    else:
        if wayland_session and wayland_env is None:
            issues.append("Wayland session detected without CUA_DRIVER_RS_ENABLE_WAYLAND=1 in cua-driver MCP env (native Wayland windows hidden).")
            remediations.append("Run 'agyis doctor --cua --heal' to enable CUA_DRIVER_RS_ENABLE_WAYLAND=1 by default on Wayland.")
        if supports_grant and grant_setting is None:
            issues.append("cua-driver MCP lacks '--grant existing-profile' (browser_prepare existing_profile will refuse with browser_consent_required).")
            remediations.append("Run 'agyis doctor --cua --heal' to add '--grant existing-profile' (or set AGYIS_CUA_EXISTING_PROFILE_GRANT=0 in mcp_config.json env to opt out).")

    status = "warning" if issues else "ok"
    if issues:
        details = " | ".join(issues)
    else:
        details = f"cua-driver {ver_str} ({bin_path}) | MCP: Configured"
        if wayland_session:
            if wayland_env == "1":
                details += " | Wayland: Enabled"
            elif wayland_env == "0":
                details += " | Wayland: Opted-out"
        if grant_setting == "granted":
            details += " | Browser Grant: existing-profile"
        elif grant_setting == "opted_out":
            details += " | Browser Grant: Opted-out"
    return {
        "status": status,
        "fast_path": False,
        "installed": True,
        "binary": bin_path,
        "version": ver_str,
        "version_ok": parsed_ver is not None and not version_less_than(parsed_ver, MIN_CUA_VERSION),
        "mcp_configured": mcp_ok,
        "wayland_session": wayland_session,
        "wayland_env": wayland_env,
        "existing_profile_grant": grant_setting,
        "mcp_args": mcp_args,
        "linux_browser_wrapper": wrapper_info,
        "kde_kwin_capture": kwin_info,
        "prerequisites": prereqs,
        "details": details,
        "remediation": " ".join(remediations) if remediations else None,
    }


def heal_cua_tooling(
    dry_run: bool = False,
    mcp_config_path: Optional[Path] = None,
    grant_existing_profile: Optional[bool] = None,
) -> Dict[str, Any]:
    """Zero-sudo repair configuring cua-driver MCP when binary is installed."""
    bin_path = find_cua_binary()
    if not bin_path:
        return {
            "healed": False,
            "actions": [],
            "remediation": (
                "cua-driver binary not found; install >= 0.35.2 via install.sh, "
                "then run 'agyis doctor --cua --heal'."
            ),
        }
    resolved_grant = grant_existing_profile
    if resolved_grant is None and not cua_supports_existing_profile_grant(cua_bin=bin_path):
        resolved_grant = False
    cfg_res = configure_cua_mcp_server(
        cua_bin=bin_path,
        mcp_config_path=mcp_config_path,
        dry_run=dry_run,
        grant_existing_profile=resolved_grant,
    )
    if cfg_res.get("configured"):
        verb = "Would configure" if dry_run else "Configured"
        wayland_suffix = f" (Wayland enabled: {CUA_WAYLAND_ENV_KEY}=1)" if cfg_res.get("wayland_enabled") else ""
        grant_suffix = f" (--grant {CUA_EXISTING_PROFILE_GRANT})" if cfg_res.get("existing_profile_granted") else ""
        return {
            "healed": True,
            "actions": [f"{verb} 'cua-driver' MCP server in {cfg_res['path']} ({bin_path}){wayland_suffix}{grant_suffix}."],
            "remediation": None,
        }
    return {
        "healed": False,
        "actions": [],
        "remediation": cfg_res.get("error") or "Failed configuring cua-driver MCP server.",
    }


def format_cua_doctor_lines(cua_info: Dict[str, Any]) -> List[str]:
    """Format compact [PASS]/[WARN]/[INFO] lines for agyis doctor output."""
    if not cua_info:
        return []
    st = cua_info.get("status")
    if st == "ok":
        msg = cua_info.get("details") or cua_info.get("message") or "Cua Driver ready."
        lines = [f"  [PASS] CUA Computer-Use    : {msg}"]
    elif st == "warning":
        msg = cua_info.get("details") or "Cua Driver warning."
        lines = [f"  [WARN] CUA Computer-Use    : {msg}"]
        if cua_info.get("remediation"):
            lines.append(f"         Remediation: {cua_info['remediation']}")
    else:
        msg = cua_info.get("message") or "Cua Driver not detected (optional computer-use toolchain)."
        lines = [f"  [INFO] CUA Computer-Use    : {msg}"]

    wrapper_info = cua_info.get("linux_browser_wrapper")
    if isinstance(wrapper_info, dict) and wrapper_info.get("wrapper_detected"):
        wrappers_str = ", ".join(str(w) for w in wrapper_info.get("wrappers", []))
        lines.append(
            f"  [INFO] CUA Browser Wrapper : {wrappers_str} (shell wrapper; pass live ELF pid on isolated_new or use existing_profile)"
        )
    kwin_info = cua_info.get("kde_kwin_capture")
    if isinstance(kwin_info, dict) and kwin_info.get("applicable") and not kwin_info.get("desktop_entry_present"):
        lines.append(
            "  [INFO] CUA KWin Capture   : KDE/KWin Wayland without ai.cua.driver.desktop; run 'cua-driver kwin-capture on' for exact KWin window discovery & Chrome window_id binding"
        )
    return lines
