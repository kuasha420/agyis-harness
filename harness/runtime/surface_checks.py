# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Fast, non-GUI Antigravity Desktop/CLI/IDE surface detection across Linux and macOS."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

_SEMVER_SURFACE_RE = re.compile(r"(\d+\.\d+\.\d+)")


def detect_antigravity_surface_binaries() -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Detect Antigravity Desktop, CLI (`agy`), and IDE binaries on PATH or macOS .app bundles."""
    desktop_bin = shutil.which("antigravity")
    cli_bin = shutil.which("agy")
    ide_bin = shutil.which("antigravity-ide")
    if sys.platform == "darwin":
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

    return {
        "desktop_version": desktop_ver,
        "cli_version": cli_ver,
        "ide_version": ide_ver,
    }


__all__ = [
    "detect_antigravity_surface_binaries",
    "probe_antigravity_surface_versions",
]
