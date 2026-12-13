# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Forensic Reverse Engineering & Cleanroom Toolchain Diagnostics (Issue #100, ADR-028, PSL-RE-001).
Provides context-aware probing of decompilers, disassemblers, packet triage, and input daemons.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from harness.re.patcher import check_patch
from harness.re.preanalyze import find_ghidra_headless
from harness.re.scaffold import get_dirtyroom_db, get_dirtyroom_root
from harness.runtime.tool_checks import find_jdk21_path, find_rea_binary, parse_version, version_less_than

# Standard package mappings for distro package manager remediation
FORENSIC_PACKAGE_MAP = {
    "arch": {
        "jdk21-openjdk": "jdk21-openjdk",
        "tshark": "wireshark-cli",
        "objdump": "binutils",
        "ydotoold": "ydotool",
        "xdotool": "xdotool",
        "gpu-screen-recorder": "gpu-screen-recorder",
    },
    "debian": {
        "jdk21-openjdk": "openjdk-21-jdk",
        "tshark": "tshark",
        "objdump": "binutils",
        "ydotoold": "ydotool",
        "xdotool": "xdotool",
        "gpu-screen-recorder": "gpu-screen-recorder",
    },
    "fedora": {
        "jdk21-openjdk": "java-21-openjdk",
        "tshark": "wireshark-cli",
        "objdump": "binutils",
        "ydotoold": "ydotool",
        "xdotool": "xdotool",
        "gpu-screen-recorder": "gpu-screen-recorder",
    },
    "darwin": {
        "jdk21-openjdk": "openjdk@21",
        "tshark": "wireshark",
        "objdump": "binutils",
    },
}


def is_re_workspace(workspace_dir: Optional[Path] = None) -> bool:
    """
    Context-aware detection of Reverse Engineering & Cleanroom workspaces.
    Returns True if .dirtyroom exists, cleanroom specifications are present,
    or RE environment variables are active.
    """
    for env_k in ("AGYIS_DIRTYROOM", "IMMORTAL_DIRTYROOM", "REA_DIRTYROOM", "AGYIS_RE_FORCE"):
        if os.environ.get(env_k):
            return True

    curr = (workspace_dir or Path.cwd()).resolve()
    for parent in [curr] + list(curr.parents):
        if (parent / ".dirtyroom").is_dir():
            return True
        if (
            (parent / "docs" / "specs" / "CLEANROOM_POLICY.md").is_file()
            or (parent / "docs" / "specs" / "cleanroom_policy.md").is_file()
        ):
            return True

    return False


def get_dirtyroom_profile(workspace_dir: Optional[Path] = None) -> str:
    """
    Extracts active forensic profile from .dirtyroom/dirtyroom.env.
    Supported profiles: 'static-cleanroom' (default), 'dynamic-game-harness', 'full'.
    """
    env_override = os.environ.get("AGYIS_RE_PROFILE") or os.environ.get("DIRTYROOM_PROFILE")
    if env_override:
        return env_override.strip().lower()

    root = get_dirtyroom_root(workspace_dir)
    if root:
        env_file = root / "dirtyroom.env"
        if env_file.is_file():
            try:
                for line in env_file.read_text(encoding="utf-8").splitlines():
                    clean = line.strip()
                    if clean.startswith("export PROFILE=") or clean.startswith("PROFILE="):
                        val = clean.split("=", 1)[1].strip().strip("'\"")
                        if val:
                            return val.lower()
            except OSError:
                return "static-cleanroom"

    return "static-cleanroom"


def probe_binary_with_version(
    binary_name: str,
    version_arg: str = "--version",
    timeout: float = 0.2,
) -> Tuple[Optional[str], Optional[str]]:
    """Fast which probe (<0.001s) with bounded version extraction (<0.2s)."""
    cand = shutil.which(binary_name)
    if not cand:
        return None, None

    version_str: Optional[str] = None
    try:
        proc = subprocess.run(
            [cand, version_arg],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        stdout = proc.stdout if isinstance(proc.stdout, str) else ""
        stderr = proc.stderr if isinstance(proc.stderr, str) else ""
        out = f"{stdout} {stderr}".strip()
        m = re.search(r"([0-9]+(?:\.[0-9]+)+)", out)
        if m:
            version_str = m.group(1)
    except (subprocess.SubprocessError, OSError):
        version_str = None

    return cand, version_str


def _audit_ghidra_tool(remediation_lines: List[str]) -> Dict[str, Any]:
    """Audits Ghidra headless analyzer availability."""
    ghidra_bin = find_ghidra_headless()
    if ghidra_bin:
        return {
            "name": "ghidra",
            "category": "core",
            "status": "PASS",
            "path": str(ghidra_bin),
            "version": "headless-ready",
            "details": f"Ghidra analyzeHeadless verified at {ghidra_bin}",
        }
    remediation_lines.append("Install Ghidra 11+ and export GHIDRA_INSTALL_DIR=/opt/ghidra")
    return {
        "name": "ghidra",
        "category": "core",
        "status": "WARN",
        "path": None,
        "version": None,
        "details": "Ghidra analyzeHeadless not found in PATH or GHIDRA_INSTALL_DIR",
    }


def _audit_java_tool(
    jdk_path: Optional[Path],
    java_probe: Tuple[Optional[str], Optional[str]],
    missing_packages: List[str],
    remediation_lines: List[str],
) -> Dict[str, Any]:
    """Audits Java 21+ runtime availability."""
    if jdk_path:
        return {
            "name": "java",
            "category": "core",
            "status": "PASS",
            "path": str(jdk_path),
            "version": ">=21",
            "details": f"OpenJDK 21+ verified at {jdk_path}",
        }
    j_bin, j_ver = java_probe
    if j_bin:
        java_major = 0
        if j_ver:
            try:
                java_major = int(j_ver.split(".")[0])
            except (ValueError, IndexError):
                m_num = re.search(r"\d+", j_ver)
                if m_num:
                    java_major = int(m_num.group(0))
        is_java_21 = java_major >= 21
        if not is_java_21:
            missing_packages.append("jdk21-openjdk")
            remediation_lines.append("Install OpenJDK 21+ (e.g. sudo pacman -S jdk21-openjdk / sudo apt install openjdk-21-jdk)")
        return {
            "name": "java",
            "category": "core",
            "status": "PASS" if is_java_21 else "WARN",
            "path": str(j_bin),
            "version": j_ver,
            "details": (
                f"Java 21+ runtime verified at {j_bin} (version {j_ver})"
                if is_java_21
                else f"Java runtime at {j_bin} is version {j_ver or 'unknown'} (< 21); OpenJDK 21+ required for Ghidra"
            ),
        }
    missing_packages.append("jdk21-openjdk")
    remediation_lines.append("Install OpenJDK 21+ (e.g. sudo pacman -S jdk21-openjdk)")
    return {
        "name": "java",
        "category": "core",
        "status": "WARN",
        "path": None,
        "version": None,
        "details": "Java 21+ runtime required for Ghidra decompiler",
    }


def _audit_objdump_tool(
    objdump_bin: Optional[str],
    objdump_ver: Optional[str],
    missing_packages: List[str],
    remediation_lines: List[str],
) -> Dict[str, Any]:
    """Audits objdump / llvm-objdump disassembler availability."""
    if objdump_bin:
        return {
            "name": "objdump",
            "category": "core",
            "status": "PASS",
            "path": str(objdump_bin),
            "version": objdump_ver,
            "details": f"Disassembler verified ({Path(objdump_bin).name} {objdump_ver or ''})",
        }
    missing_packages.append("objdump")
    remediation_lines.append("Install binutils (e.g. sudo pacman -S binutils)")
    return {
        "name": "objdump",
        "category": "core",
        "status": "WARN",
        "path": None,
        "version": None,
        "details": "objdump/llvm-objdump not found in PATH",
    }


def _audit_rea_patch_tool(remediation_lines: List[str]) -> Dict[str, Any]:
    """Audits REA MCP acceleration patch status."""
    patch_info = check_patch()
    p_status = patch_info.get("status")
    launcher_path_str = str(patch_info["launcher_path"]) if patch_info.get("launcher_path") else None
    if p_status == "applied":
        return {
            "name": "rea_patch",
            "category": "core",
            "status": "PASS",
            "path": launcher_path_str,
            "version": "active",
            "details": "REA pre-analyzed Ghidra project acceleration patch active (PSL-RE-001)",
        }
    if p_status in ("unapplied", "partial"):
        remediation_lines.append("Apply REA acceleration patch: agyis re patch-rea --apply (or agyis doctor --heal)")
        return {
            "name": "rea_patch",
            "category": "core",
            "status": "WARN",
            "path": launcher_path_str,
            "version": p_status,
            "details": "REA acceleration patch not applied (decompiler will timeout on >10MB targets)",
        }
    return {
        "name": "rea_patch",
        "category": "core",
        "status": "INFO",
        "path": None,
        "version": "not_installed",
        "details": "REA (rea-agents) package not installed in global store",
    }


def _audit_dirtyroom_db_tool(
    ws: Path,
    is_re: bool,
    remediation_lines: List[str],
) -> Optional[Dict[str, Any]]:
    """Audits dirtyroom SQLite symbol cache state."""
    dr_root = get_dirtyroom_root(ws)
    if dr_root:
        db_conn = get_dirtyroom_db(dr_root)
        if db_conn:
            db_conn.close()
            return {
                "name": "dirtyroom_db",
                "category": "core",
                "status": "PASS",
                "path": str(dr_root / "symbols" / "dirtyroom.db"),
                "version": "schema-ready",
                "details": f"Dirty-room SQLite database verified at {dr_root}",
            }
        remediation_lines.append("Initialize dirtyroom database: agyis re init (or agyis doctor --heal)")
        return {
            "name": "dirtyroom_db",
            "category": "core",
            "status": "WARN",
            "path": str(dr_root),
            "version": "missing_db",
            "details": "Dirty-room directory exists but symbols database is not initialized",
        }
    if is_re:
        remediation_lines.append("Scaffold dirty-room structure: agyis re init")
        return {
            "name": "dirtyroom_db",
            "category": "core",
            "status": "INFO",
            "path": None,
            "version": "unscaffolded",
            "details": "No .dirtyroom/ directory found in workspace",
        }
    return None


def audit_forensic_toolchain(
    workspace_dir: Optional[Path] = None,
    profile: Optional[str] = None,
    timeout: float = 0.2,
) -> Dict[str, Any]:
    """
    Performs context-aware diagnostic audit of the RE and dirtyroom forensic toolchain.
    Upholds the sub-second doctor benchmark (<0.05s execution SLA).
    """
    ws = (workspace_dir or Path.cwd()).resolve()
    active_profile = profile or get_dirtyroom_profile(ws)
    is_re = is_re_workspace(ws)

    # Dynamic tools are mandatory only if profile is dynamic or full
    dynamic_required = active_profile in ("dynamic-game-harness", "dynamic", "full")

    tools: List[Dict[str, Any]] = []
    missing_packages: List[str] = []
    remediation_lines: List[str] = []

    # 1. Ghidra Headless Analyzer (Static Core)
    tools.append(_audit_ghidra_tool(remediation_lines))

    # Probe binary versions concurrently to uphold the sub-second SLA.
    jdk_path = find_jdk21_path()
    dynamic_specs = (
        ("tshark", "tshark", "Wireshark CLI verified", "tshark not found (network frame triage)", "tshark", "Install Wireshark CLI: sudo pacman -S wireshark-cli (or sudo apt install tshark)"),
        ("gpu-screen-recorder", "gpu-screen-recorder", "GPU screen recorder verified", "gpu-screen-recorder not found (Wayland KMS capture)", "gpu-screen-recorder", "Install gpu-screen-recorder: sudo pacman -S gpu-screen-recorder"),
        ("ydotoold", "ydotool", "Wayland uinput automation verified", "ydotool/ydotoold not found in PATH", "ydotoold", "Install ydotool: sudo pacman -S ydotool (or sudo apt install ydotool)"),
        ("xdotool", "xdotool", "X11 automation verified", "xdotool not found in PATH", "xdotool", "Install xdotool: sudo pacman -S xdotool (or sudo apt install xdotool)"),
    )
    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_java = None if jdk_path else pool.submit(probe_binary_with_version, "java", "-version", timeout)
        fut_objdump = pool.submit(probe_binary_with_version, "objdump", "--version", timeout)
        fut_llvm_objdump = pool.submit(probe_binary_with_version, "llvm-objdump", "--version", timeout)
        fut_dyn = {
            dyn_name: pool.submit(probe_binary_with_version, dyn_bin, "--version", timeout)
            for dyn_name, dyn_bin, *_ in dynamic_specs
        }
        java_probe = fut_java.result() if fut_java else (None, None)
        objdump_bin, objdump_ver = fut_objdump.result()
        if not objdump_bin:
            objdump_bin, objdump_ver = fut_llvm_objdump.result()
        dyn_probes = {name: fut.result() for name, fut in fut_dyn.items()}

    # 2. Java 21+ Runtime (Static Core)
    tools.append(_audit_java_tool(jdk_path, java_probe, missing_packages, remediation_lines))

    # 3. Disassembler: objdump / llvm-objdump (Static Core)
    tools.append(_audit_objdump_tool(objdump_bin, objdump_ver, missing_packages, remediation_lines))

    # 4. REA MCP Acceleration Patch (PSL-RE-001)
    tools.append(_audit_rea_patch_tool(remediation_lines))

    # 5. Dirtyroom SQLite Symbol Cache (Static Core)
    dirtyroom_tool = _audit_dirtyroom_db_tool(ws, is_re, remediation_lines)
    if dirtyroom_tool is not None:
        tools.append(dirtyroom_tool)

    # 6-9. Dynamic forensic & desktop automation tools
    for dyn_name, _, ok_prefix, missing_msg, pkg_key, rem_cmd in dynamic_specs:
        d_bin, d_ver = dyn_probes[dyn_name]
        d_status = "PASS" if d_bin else ("WARN" if dynamic_required else "INFO")
        tools.append({
            "name": dyn_name,
            "category": "dynamic",
            "status": d_status,
            "path": d_bin,
            "version": d_ver,
            "details": f"{ok_prefix} ({d_bin})" if d_bin else missing_msg,
        })
        if not d_bin and dynamic_required:
            missing_packages.append(pkg_key)
            remediation_lines.append(rem_cmd)

    pass_count = sum(1 for t in tools if t["status"] == "PASS")
    warn_count = sum(1 for t in tools if t["status"] == "WARN")
    info_count = sum(1 for t in tools if t["status"] == "INFO")

    overall_status = "warning" if warn_count > 0 else "ok"

    return {
        "is_re_workspace": is_re,
        "profile": active_profile,
        "status": overall_status,
        "tools": tools,
        "summary": {
            "total": len(tools),
            "pass": pass_count,
            "warn": warn_count,
            "info": info_count,
        },
        "missing_packages": missing_packages,
        "remediation": remediation_lines,
    }
