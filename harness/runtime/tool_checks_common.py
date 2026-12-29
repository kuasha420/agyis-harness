# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared version parsing and Node.js toolchain leaf helpers (breaks tool_checks <-> tool_checks_rea cycle)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, Optional, Tuple


_CPYTHON_DIR_VER_RE = re.compile(r"^cpython-(\d+)\.(\d+)(?:\.(\d+))?(?:[^0-9].*)?$")


def _parse_cpython_version(name: str) -> Optional[Tuple[int, int, int]]:
    """Parse CPython version tuple (major, minor, patch) from a uv directory name."""
    match = _CPYTHON_DIR_VER_RE.match(name)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


def _uv_python_search_dirs() -> list[Path]:
    """Return candidate uv Python install directories respecting UV_PYTHON_INSTALL_DIR and XDG_DATA_HOME."""
    dirs: list[Path] = []
    uv_install_dir = (os.environ.get("UV_PYTHON_INSTALL_DIR") or "").strip()
    if uv_install_dir:
        dirs.append(Path(uv_install_dir).expanduser())
    xdg_data = (os.environ.get("XDG_DATA_HOME") or "").strip()
    if xdg_data:
        dirs.append(Path(xdg_data).expanduser() / "uv" / "python")
    if sys.platform == "win32":
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            base = (os.environ.get(env_key) or "").strip()
            if base:
                dirs.append(Path(base) / "uv" / "python")
        dirs.append(Path.home() / "AppData" / "Roaming" / "uv" / "python")
    dirs.append(Path.home() / ".local" / "share" / "uv" / "python")
    deduped: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            deduped.append(d)
    return deduped


def find_hermetic_uv_python() -> Optional[Path]:
    """Find installed CPython 3.12+ in uv's toolchain directory (priority-ordered by env overrides)."""
    rel_candidates = (
        (("python.exe",), ("Scripts", "python.exe"), ("bin", "python3"))
        if sys.platform == "win32"
        else (("bin", "python3"), ("python.exe",))
    )
    for uv_python_dir in _uv_python_search_dirs():
        if not uv_python_dir.is_dir():
            continue
        candidates: list[Tuple[Tuple[int, int, int], str, Path]] = []
        try:
            entries = list(uv_python_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir():
                continue
            ver = _parse_cpython_version(entry.name)
            if ver is None or (ver[0], ver[1]) < (3, 12):
                continue
            for rel in rel_candidates:
                python_bin = entry.joinpath(*rel)
                if python_bin.is_file() and os.access(python_bin, os.X_OK):
                    candidates.append((ver, entry.name, python_bin))
                    break
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            return candidates[0][2]
    return None

def find_uv_binary(*, allow_pyenv_fallback: bool = True) -> Optional[str]:
    """Resolve a working uv executable, preferring non-pyenv-shim binaries."""
    which_uv = shutil.which("uv")
    if which_uv and ".pyenv/shims" not in which_uv.lower():
        return which_uv
    cand_paths = (
        (
            Path.home() / ".local" / "bin" / "uv.exe",
            Path.home() / ".local" / "bin" / "uv",
            Path.home() / ".cargo" / "bin" / "uv.exe",
            Path.home() / ".cargo" / "bin" / "uv",
        )
        if sys.platform == "win32"
        else (
            Path.home() / ".local/bin/uv",
            Path("/opt/homebrew/bin/uv"),
            Path("/usr/local/bin/uv"),
            Path.home() / ".cargo/bin/uv",
        )
    )
    for cand in cand_paths:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    if allow_pyenv_fallback and which_uv:
        return which_uv
    return None


def register_rea_flags(
    parser: argparse.ArgumentParser,
    help_text: str,
) -> None:
    """Register canonical --rea flag."""
    parser.add_argument(
        "--rea",
        dest="rea",
        action="store_true",
        help=help_text,
    )


def register_cua_flags(parser: argparse.ArgumentParser) -> None:
    """Register --cua / --computer-use flags for optional Cua Driver audit."""
    parser.add_argument(
        "--cua",
        "--computer-use",
        dest="cua",
        action="store_true",
        help="Audit optional Cua Driver (cua-driver) desktop computer-use toolchain and MCP registration",
    )


def parse_version(v_str: str) -> Tuple[int, ...]:
    """Parse version string into integer tuple for comparison."""
    parts = re.findall(r"\d+", v_str)
    return tuple(int(p) for p in parts) if parts else (0,)


def version_less_than(v1: Tuple[int, ...], v2: Tuple[int, ...]) -> bool:
    """Compare two version tuples with zero-padding for differing lengths."""
    max_len = max(len(v1), len(v2))
    v1_padded = v1 + (0,) * (max_len - len(v1))
    v2_padded = v2 + (0,) * (max_len - len(v2))
    return v1_padded < v2_padded


def is_rea_node_compatible(version_str: str) -> bool:
    """
    Validates Node.js version against REA 6.8+ / 6.9+ compatibility requirements:
    - 22.x: >= 22.23.4
    - 24.x: >= 24.22.1
    - 26.x+: >= 26.12.1
    """
    if not version_str or not isinstance(version_str, str):
        return False
    clean = version_str.strip().lstrip("v")
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", clean)
    if not m:
        return False
    major = int(m.group(1))
    minor = int(m.group(2))
    patch = int(m.group(3)) if m.group(3) is not None else 0
    v = (major, minor, patch)
    if major == 22:
        return v >= (22, 23, 4)
    elif major == 24:
        return v >= (24, 22, 1)
    elif major >= 26:
        return v >= (26, 12, 1)
    return False


def check_node_toolchain(
    node_bin: Optional[str | Path] = None,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """Audit host Node.js version and compatibility with REA."""
    tc_mod = sys.modules.get("harness.runtime.tool_checks")
    shutil_mod = getattr(tc_mod, "shutil", shutil) if tc_mod is not None else shutil
    sub_mod = getattr(tc_mod, "subprocess", subprocess) if tc_mod is not None else subprocess

    resolved = shutil_mod.which(str(node_bin)) if node_bin else shutil_mod.which("node")
    if not resolved:
        return {
            "status": "MISSING",
            "binary": None,
            "version": None,
            "rea_compatible": False,
            "details": "Node.js binary not found on PATH.",
            "remediation": "Install Node 24 LTS via: pnpm env use --global 24",
        }
    version_str = None
    try:
        proc = sub_mod.run(
            [str(resolved), "-v"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode == 0 and isinstance(proc.stdout, str) and proc.stdout.strip():
            raw_out = proc.stdout.strip()
            if not raw_out.lower().startswith("rea"):
                m = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", raw_out)
                if m:
                    version_str = m.group(1)
    except (subprocess.TimeoutExpired, subprocess.SubprocessError, OSError):
        version_str = None

    if version_str is None:
        return {
            "status": "UNKNOWN_VERSION",
            "binary": str(resolved),
            "version": None,
            "rea_compatible": False,
            "details": f"Node.js binary detected at {resolved}, but version could not be determined.",
            "remediation": "Switch to Node 24 LTS via: pnpm env use --global 24",
        }

    compat = is_rea_node_compatible(version_str)
    if not compat:
        return {
            "status": "WARNING",
            "binary": str(resolved),
            "version": version_str,
            "rea_compatible": False,
            "details": f"Node.js {version_str} does not meet REA requirements (22.x >= 22.23.4, 24.x >= 24.22.1, or >= 26.12.1).",
            "remediation": "Switch to Node 24 LTS via: pnpm env use --global 24",
        }

    return {
        "status": "OK",
        "binary": str(resolved),
        "version": version_str,
        "rea_compatible": True,
        "details": f"Node.js {version_str} meets REA requirements.",
        "remediation": None,
    }
