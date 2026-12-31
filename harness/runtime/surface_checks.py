# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Fast, non-GUI Antigravity Desktop/CLI/IDE surface detection across Linux, macOS, and Windows."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

_SEMVER_SURFACE_RE = re.compile(r"(\d+\.\d+\.\d+)")


def _first_executable(candidates: List[Path]) -> Optional[str]:
    """Return the first executable file path from candidates, or None."""
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


def _which_binary(binary: str, path_val: Optional[str]) -> Optional[str]:
    """Call `shutil.which` without passing `path=` when unset (preserves 1-arg test stubs)."""
    return shutil.which(binary, path=path_val) if path_val is not None else shutil.which(binary)


def find_agentapi_binary(
    explicit_exe: Optional[str] = None,
    *,
    env: Optional[Dict[str, str]] = None,
    home: Optional[Path] = None,
) -> Optional[str]:
    """Resolve `agentapi` via explicit path, env var, PATH, or standard user bin fallbacks."""
    if explicit_exe and str(explicit_exe).strip():
        return str(explicit_exe).strip()
    env_map = os.environ if env is None else env
    env_exe = str(env_map.get("ANTIGRAVITY_AGENTAPI_EXE") or "").strip()
    if env_exe:
        return env_exe
    path_val = env_map.get("PATH") if env is not None else None
    found = _which_binary("agentapi", path_val)
    if found:
        return found
    eff_home = Path(home) if home is not None else Path.home()
    candidates = [
        eff_home / ".gemini" / "antigravity" / "bin" / "agentapi",
        eff_home / ".local" / "bin" / "agentapi",
    ]
    if sys.platform == "win32":
        candidates = [
            eff_home / ".gemini" / "antigravity" / "bin" / "agentapi.exe",
            eff_home / ".gemini" / "antigravity" / "bin" / "agentapi.bat",
            eff_home / ".gemini" / "antigravity" / "bin" / "agentapi.cmd",
            eff_home / ".local" / "bin" / "agentapi.exe",
            eff_home / ".local" / "bin" / "agentapi.bat",
            *candidates,
        ]
    return _first_executable(candidates)


def find_agy_binary(
    *,
    env: Optional[Dict[str, str]] = None,
    home: Optional[Path] = None,
) -> Optional[str]:
    """Resolve `antigravity-cli` (`agy`) via PATH or common user/Homebrew/Windows install locations."""
    env_map = os.environ if env is None else env
    path_val = env_map.get("PATH") if env is not None else None
    found = _which_binary("agy", path_val)
    if found:
        return found
    eff_home = Path(home) if home is not None else Path.home()
    candidates = [
        eff_home / ".gemini" / "antigravity" / "bin" / "agy",
        eff_home / ".local" / "bin" / "agy",
    ]
    if sys.platform == "win32":
        local_app = (env_map.get("LOCALAPPDATA") or "").strip()
        win_cands = []
        if local_app:
            win_cands.append(Path(local_app) / "agy" / "bin" / "agy.exe")
        win_cands.extend([
            eff_home / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
            eff_home / ".gemini" / "antigravity" / "bin" / "agy.exe",
            eff_home / ".local" / "bin" / "agy.exe",
        ])
        candidates = [*win_cands, *candidates]
    elif sys.platform == "darwin":
        candidates.extend([Path("/opt/homebrew/bin/agy"), Path("/usr/local/bin/agy")])
    return _first_executable(candidates)


def detect_antigravity_surface_binaries() -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Detect Antigravity Desktop, CLI (`agy`), and IDE binaries on PATH, fallbacks, macOS bundles, or Windows Programs."""
    desktop_bin = shutil.which("antigravity")
    cli_bin = find_agy_binary()
    ide_bin = shutil.which("antigravity-ide")
    if sys.platform == "win32":
        local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
        bases = [Path(local_app)] if local_app else []
        bases.append(Path.home() / "AppData" / "Local")
        if not desktop_bin:
            for base in bases:
                cand = base / "Programs" / "Antigravity" / "Antigravity.exe"
                if cand.is_file():
                    desktop_bin = str(cand)
                    break
        if not ide_bin:
            for base in bases:
                cand = base / "Programs" / "Antigravity IDE" / "Antigravity IDE.exe"
                if cand.is_file():
                    ide_bin = str(cand)
                    break
    elif sys.platform == "darwin":
        if not desktop_bin:
            for cand in (
                Path("/Applications/Antigravity.app/Contents/MacOS/Antigravity"),
                Path.home() / "Applications/Antigravity.app/Contents/MacOS/Antigravity",
            ):
                if cand.is_file() and os.access(cand, os.X_OK):
                    desktop_bin = str(cand)
                    break
        if not ide_bin:
            for cand in (
                Path("/Applications/Antigravity IDE.app/Contents/MacOS/Antigravity IDE"),
                Path.home() / "Applications/Antigravity IDE.app/Contents/MacOS/Antigravity IDE",
            ):
                if cand.is_file() and os.access(cand, os.X_OK):
                    ide_bin = str(cand)
                    break
    return desktop_bin, cli_bin, ide_bin


def _read_json_version(candidates: List[Path], keys: Tuple[str, ...]) -> Optional[str]:
    """Read the first semver match from a JSON object file across candidate paths."""
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            pdata = json.loads(candidate.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(pdata, dict):
                continue
            for key in keys:
                m = _SEMVER_SURFACE_RE.search(str(pdata.get(key) or ""))
                if m:
                    return m.group(1)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return None


def _read_windows_uninstall_version(
    name_prefix: str,
    *,
    exclude_prefixes: Tuple[str, ...] = (),
) -> Optional[str]:
    """Read DisplayVersion from Windows Uninstall registry keys for an installed app."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    subkeys = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    prefix_low = name_prefix.lower()
    exclude_low = tuple(p.lower() for p in exclude_prefixes if p)
    fallback_ver: Optional[str] = None
    for hive, root_path in subkeys:
        try:
            with winreg.OpenKey(hive, root_path) as root_key:
                idx = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(root_key, idx)
                    except OSError:
                        break
                    idx += 1
                    try:
                        with winreg.OpenKey(root_key, child_name) as child_key:
                            disp, _ = winreg.QueryValueEx(child_key, "DisplayName")
                            if not isinstance(disp, str):
                                continue
                            disp_low = disp.lower()
                            if not disp_low.startswith(prefix_low):
                                continue
                            if any(disp_low.startswith(ex) for ex in exclude_low):
                                continue
                            ver, _ = winreg.QueryValueEx(child_key, "DisplayVersion")
                            m = _SEMVER_SURFACE_RE.search(str(ver or ""))
                            if m:
                                if disp_low == prefix_low:
                                    return m.group(1)
                                if fallback_ver is None:
                                    fallback_ver = m.group(1)
                    except OSError:
                        continue
        except OSError:
            continue
    return fallback_ver


def _read_macos_bundle_version(candidates: List[Path]) -> Optional[str]:
    """Read CFBundleShortVersionString/CFBundleVersion from macOS Info.plist candidates."""
    try:
        import plistlib
    except ImportError:
        return None
    for plist_path in candidates:
        try:
            if not plist_path.is_file():
                continue
            pl = plistlib.loads(plist_path.read_bytes())
            if isinstance(pl, dict):
                for key in ("CFBundleShortVersionString", "CFBundleVersion"):
                    m = _SEMVER_SURFACE_RE.search(str(pl.get(key) or ""))
                    if m:
                        return m.group(1)
        except (OSError, ValueError):
            continue
    return None


def probe_antigravity_surface_versions(
    desktop_bin: Optional[str],
    cli_bin: Optional[str],
    ide_bin: Optional[str],
) -> Dict[str, Optional[str]]:
    """Fast, non-GUI version probe for Antigravity Desktop, CLI (`agy`), and IDE."""
    desktop_ver: Optional[str] = None
    cli_ver: Optional[str] = None
    ide_ver: Optional[str] = None

    if cli_bin:
        try:
            proc = subprocess.run(
                [cli_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            out_s = proc.stdout if isinstance(proc.stdout, str) else ""
            err_s = proc.stderr if isinstance(proc.stderr, str) else ""
            m = _SEMVER_SURFACE_RE.search(f"{out_s} {err_s}")
            if proc.returncode == 0 and m:
                cli_ver = m.group(1)
        except (subprocess.SubprocessError, OSError):
            pass

    if ide_bin:
        ide_candidates: List[Path] = [Path("/opt/antigravity-ide/resources/app/product.json")]
        ide_plists: List[Path] = [Path("/Applications/Antigravity IDE.app/Contents/Info.plist")]
        try:
            resolved_ide = Path(ide_bin).resolve()
            ide_candidates.insert(0, resolved_ide.parent.parent / "resources" / "app" / "product.json")
            ide_plists.insert(0, resolved_ide.parent.parent / "Info.plist")
        except OSError:
            pass
        ide_ver = _read_json_version(ide_candidates, ("ideVersion", "version"))
        if ide_ver is None:
            ide_ver = _read_macos_bundle_version(ide_plists)
        if ide_ver is None and sys.platform == "win32":
            ide_ver = _read_windows_uninstall_version("Antigravity IDE")

    if desktop_bin:
        desktop_candidates: List[Path] = [
            Path("/opt/Antigravity/resources/app/package.json"),
            Path("/usr/lib/antigravity/resources/app/package.json"),
        ]
        desktop_plists: List[Path] = [
            Path("/Applications/Antigravity.app/Contents/Info.plist"),
            Path.home() / "Applications/Antigravity.app/Contents/Info.plist",
        ]
        try:
            resolved_desktop = Path(desktop_bin).resolve()
            desktop_candidates = [
                resolved_desktop.parent.parent / "resources" / "app" / "package.json",
                resolved_desktop.parent / "resources" / "app" / "package.json",
                *desktop_candidates,
            ]
            desktop_plists.insert(0, resolved_desktop.parent.parent / "Info.plist")
        except OSError:
            pass
        desktop_ver = _read_json_version(desktop_candidates, ("version",))
        if desktop_ver is None:
            pacman_local = Path("/var/lib/pacman/local")
            try:
                if pacman_local.is_dir():
                    for desc in sorted(pacman_local.glob("antigravity-[0-9]*/desc")):
                        lines = desc.read_text(encoding="utf-8", errors="replace").splitlines()
                        for idx, ln in enumerate(lines):
                            if ln.strip() == "%VERSION%" and idx + 1 < len(lines):
                                m = _SEMVER_SURFACE_RE.search(lines[idx + 1])
                                if m:
                                    desktop_ver = m.group(1)
                                    break
                        if desktop_ver:
                            break
            except OSError:
                pass
        if desktop_ver is None:
            desktop_ver = _read_macos_bundle_version(desktop_plists)
        if desktop_ver is None and sys.platform == "win32":
            desktop_ver = _read_windows_uninstall_version("Antigravity", exclude_prefixes=("Antigravity IDE",))

    return {
        "desktop_version": desktop_ver,
        "cli_version": cli_ver,
        "ide_version": ide_ver,
    }


def check_fleet_and_optional_capabilities(
    antigravity_surfaces: Dict[str, Any],
    *,
    feature_flags: Optional[Dict[str, Any]] = None,
    home: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Audit `agy` readiness for /fleet + D8 quota and optional runtime binaries (Issue #187)."""
    eff_home = Path(home) if home is not None else Path.home()
    env_map = os.environ if env is None else env
    path_val = env_map.get("PATH") if env is not None else None

    raw_mf = str(env_map.get("AGYIS_FLEET_MANIFEST") or "").strip()
    raw_cfg = str(env_map.get("AGYIS_CONFIG_DIR") or "").strip()
    if raw_mf:
        fleet_manifest_path = Path(raw_mf).expanduser()
    elif raw_cfg:
        fleet_manifest_path = Path(raw_cfg).expanduser() / "fleet.json"
    else:
        fleet_manifest_path = eff_home / ".config" / "agyis" / "fleet.json"
    fleet_manifest_exists = fleet_manifest_path.is_file()
    fleet_configured = bool(fleet_manifest_exists)

    desktop_bin = antigravity_surfaces.get("desktop_bin")
    cli_bin = antigravity_surfaces.get("cli_bin")
    has_desktop = bool(desktop_bin)
    has_cli = bool(cli_bin)

    agentapi_bin = find_agentapi_binary(env=env, home=eff_home)
    gemini_api_bin = _which_binary("gemini-api", path_val)
    litert_bin = _which_binary("litert-lm", path_val)
    gpg_bin = _which_binary("gpg", path_val)

    optional_binaries: List[Dict[str, Any]] = [
        {
            "name": "agentapi",
            "binary": "agentapi",
            "available": bool(agentapi_bin),
            "path": agentapi_bin,
            "status": "OK" if agentapi_bin else "OPTIONAL_MISSING",
            "purpose": "/crosstalk send, --visible Fleet workers & LS-restart wakeup fallback",
        },
        {
            "name": "gemini-api",
            "binary": "gemini-api",
            "available": bool(gemini_api_bin),
            "path": gemini_api_bin,
            "status": "OK" if gemini_api_bin else "OPTIONAL_MISSING",
            "purpose": "Ring 4B --cloud workers & Gemini CLI synthesis",
        },
        {
            "name": "litert-lm",
            "binary": "litert-lm",
            "available": bool(litert_bin),
            "path": litert_bin,
            "status": "OK" if litert_bin else "OPTIONAL_MISSING",
            "purpose": "Watchtower v2 local $0 Gemma LiteRT macro verdicts",
        },
        {
            "name": "gpg",
            "binary": "gpg",
            "available": bool(gpg_bin),
            "path": gpg_bin,
            "status": "OK" if gpg_bin else "OPTIONAL_MISSING",
            "purpose": "Fleet coordinator Gate 2 signed merges (git merge --no-ff -S)",
        },
    ]

    supported_local: List[str] = []
    if has_cli:
        supported_local.append("headless_stream")
    if has_desktop or agentapi_bin:
        supported_local.append("visible")

    if has_cli:
        status = "OK"
        details = f"antigravity-cli (agy) ready ({cli_bin}) — /fleet headless_stream & D8 quota enabled"
        remediation: Optional[str] = None
    elif has_desktop:
        status = "WARNING" if fleet_configured else "INFO"
        details = (
            "Desktop detected without antigravity-cli (agy); "
            "/fleet headless_stream workers & D8 'agy usage' quota checks require agy"
        )
        remediation = (
            "Install antigravity-cli ('agy') for /fleet headless_stream workers and D8 quota guards, "
            "or dispatch with '--visible' / transport='visible' on Desktop-only hosts."
        )
    else:
        status = "WARNING" if fleet_configured else "INFO"
        details = (
            "antigravity-cli (agy) not detected; "
            "/fleet headless_stream workers & D8 quota checks unavailable on this host"
        )
        remediation = (
            "Install antigravity-cli ('agy') before running /fleet headless_stream workers on this host."
        )

    return {
        "status": status,
        "fleet_configured": fleet_configured,
        "fleet_manifest_exists": fleet_manifest_exists,
        "agy_cli_available": has_cli,
        "agy_cli_bin": cli_bin,
        "desktop_only": bool(has_desktop and not has_cli),
        "supported_local_transports": supported_local,
        "details": details,
        "remediation": remediation,
        "optional_binaries": optional_binaries,
    }


__all__ = [
    "check_fleet_and_optional_capabilities",
    "detect_antigravity_surface_binaries",
    "find_agentapi_binary",
    "find_agy_binary",
    "probe_antigravity_surface_versions",
]
