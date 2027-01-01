# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Toolchain and binary version checks for Agyis Harness (ADR-014 / Antigravity Immune System).
"""

from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from .tool_checks_common import (
    check_node_toolchain,
    find_hermetic_uv_python,
    find_uv_binary,
    is_rea_node_compatible,
    parse_version,
    version_less_than,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

__all__ = [
    "REPO_ROOT",
    "STALE_PSL_SHIM_NAMES",
    "check_cli_binary",
    "check_node_toolchain",
    "check_rea_tooling",
    "check_stale_psl_shims",
    "check_tool",
    "configure_rea_mcp_server",
    "detect_installed_ghidra_version",
    "detect_os_family",
    "find_hermetic_uv_python",
    "find_jdk21_path",
    "find_rea_binary",
    "is_ghidra_12_2_installed",
    "is_rea_mcp_configured",
    "is_rea_node_compatible",
    "parse_version",
    "version_less_than",
]


def detect_os_family() -> str:
    """Detect operating system family for package manager suggestions."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "darwin"
    if sys_name == "windows":
        return "windows"

    os_release = Path("/etc/os-release")
    if os_release.exists():
        content = os_release.read_text().lower()
        if "arch" in content or "endeavouros" in content or "manjaro" in content:
            return "arch"
        if "debian" in content or "ubuntu" in content or "pop" in content:
            return "debian"
        if "fedora" in content or "rhel" in content or "centos" in content:
            return "fedora"
    return "linux"


STALE_PSL_SHIM_NAMES = (
    "psl",
    "psl-doctor",
    "psl-audit",
    "psl-classify",
    "psl-inventory",
)

_SYSTEM_BIN_DIRS = frozenset({
    "/bin",
    "/sbin",
    "/usr/bin",
    "/usr/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
})

_AGYIS_SHIM_MARKERS = (
    "harness.cli",
    "harness.runtime.doctor",
    "deprecated_psl_main",
    "deprecated_psl_doctor_main",
    "agyis-harness",
    "psl-agy-harness",
    "psl_doctor",
    "pipeline.extract_transcripts",
    "pipeline.classify_failures",
    "pipeline.inventory_customizations",
)


def _is_agyis_psl_shim(path: Path) -> bool:
    """Return True only if *path* is an Agyis/PSL-generated shim or symlink, never a system binary."""
    try:
        if path.is_symlink():
            try:
                target_str = os.readlink(path)
                if any(marker in target_str for marker in _AGYIS_SHIM_MARKERS):
                    return True
            except OSError:
                pass
            if not path.exists():
                return False

        if not path.is_file():
            return False

        raw = path.read_bytes()[:4096]
        # Reject ELF / Mach-O / binary executables immediately
        if raw.startswith(b"\x7fELF") or raw[:4] in (
            b"\xfe\xed\xfa\xce",
            b"\xce\xfa\xed\xfe",
            b"\xfe\xed\xfa\xcf",
            b"\xcf\xfa\xed\xfe",
            b"\xca\xfe\xba\xbe",
        ) or b"\x00" in raw:
            return False

        text = raw.decode("utf-8", errors="ignore")
        return any(marker in text for marker in _AGYIS_SHIM_MARKERS)
    except OSError:
        return False


def _default_user_bin_dirs() -> List[Path]:
    """Return user-owned bin directories to inspect for stale PSL shims."""
    dirs: List[Path] = []
    if "AGYIS_BIN_DIR" in os.environ:
        dirs.append(Path(os.environ["AGYIS_BIN_DIR"]).expanduser())
    else:
        dirs.append(Path.home() / ".local" / "bin")

    if "AGYIS_AUX_BIN_DIRS" in os.environ:
        for raw_dir in os.environ["AGYIS_AUX_BIN_DIRS"].split(os.pathsep):
            if raw_dir.strip():
                dirs.append(Path(raw_dir).expanduser())
    else:
        dirs.extend([
            Path.home() / ".gemini" / "antigravity" / "bin",
            Path.home() / ".gemini" / "antigravity-cli" / "bin",
            Path.home() / ".gemini" / "antigravity-ide" / "bin",
        ])

    deduped: List[Path] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            resolved = str(d.resolve())
        except OSError:
            resolved = str(d)
        if resolved in _SYSTEM_BIN_DIRS or resolved in seen:
            continue
        seen.add(resolved)
        deduped.append(d)
    return deduped


def check_stale_psl_shims(bin_dirs: Optional[List[Path]] = None) -> Dict[str, Any]:
    """Inspect user-owned bin directories for stale Agyis/PSL shims."""
    candidate_dirs = _default_user_bin_dirs() if bin_dirs is None else list(bin_dirs)
    stale_shims: List[str] = []
    seen_paths: set[str] = set()

    for bdir in candidate_dirs:
        try:
            resolved_dir = str(bdir.resolve())
        except OSError:
            resolved_dir = str(bdir)
        if resolved_dir in _SYSTEM_BIN_DIRS or not bdir.is_dir():
            continue
        for name in STALE_PSL_SHIM_NAMES:
            cand = bdir / name
            if not (cand.is_symlink() or cand.exists()):
                continue
            cand_key = str(cand)
            if cand_key in seen_paths:
                continue
            if _is_agyis_psl_shim(cand):
                seen_paths.add(cand_key)
                stale_shims.append(cand_key)

    if stale_shims:
        return {
            "status": "WARNING",
            "stale_shims": stale_shims,
            "count": len(stale_shims),
            "details": f"Found {len(stale_shims)} stale PSL shim(s): {', '.join(stale_shims)}",
            "remediation": "Run 'agyis doctor --heal' to safely unlink stale PSL shims from user bin directories.",
        }

    return {
        "status": "OK",
        "stale_shims": [],
        "count": 0,
        "details": "No stale PSL shims found in user bin directories.",
        "remediation": None,
    }


_MAX_WINDOWS_BIN_PROBE_BYTES = 2 * 1024 * 1024


def _is_windows_agyis_binary(agyis_path: str) -> bool:
    """Recognize Windows agyis.cmd/.exe console-script launchers without false-negatives on PE binaries."""
    p = Path(agyis_path)
    low_name = p.name.lower()
    if low_name == "agyis.exe":
        try:
            if p.stat().st_size > _MAX_WINDOWS_BIN_PROBE_BYTES:
                return False
            with p.open("rb") as fh:
                raw = fh.read(_MAX_WINDOWS_BIN_PROBE_BYTES)
            if b"harness.cli" in raw or b"agyis-harness" in raw:
                return True
        except OSError:
            pass
    return False


def check_cli_binary() -> Dict[str, Any]:
    """Audit host CLI binary: probes 'agyis' as primary binary."""
    agyis_path = shutil.which("agyis")

    is_agyis_harness = False
    if agyis_path:
        if sys.platform == "win32" and _is_windows_agyis_binary(agyis_path):
            is_agyis_harness = True
        else:
            try:
                with open(agyis_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read(2048)
                    if "harness" in content or "agyis" in content:
                        is_agyis_harness = True
            except OSError:
                pass

    if not agyis_path:
        agyis_status = "WARNING"
        agyis_details = "'agyis' binary not found on PATH."
        remediation = (
            "Deploy the Agyis launcher via 'python3 -m harness.cli install' or ensure ~/.local/bin is on PATH."
        )
        status = "WARNING"
        collision = False
        details = agyis_details
    elif not is_agyis_harness:
        agyis_status = "WARNING"
        collision = True
        status = "WARNING"
        agyis_details = f"Collision detected: 'agyis' resolves to non-harness binary ({agyis_path})."
        details = agyis_details
        remediation = (
            "Ensure Agyis harness bin directory is prioritized in PATH:\n"
            "    export PATH=\"$HOME/.local/bin:$PATH\"\n"
            "And ensure the launcher is installed via: python3 -m harness.cli install"
        )
    else:
        agyis_status = "OK"
        collision = False
        status = "OK"
        agyis_details = f"'agyis' binary correctly resolves to Agyis Harness launcher ({agyis_path})."
        details = agyis_details
        remediation = None

    return {
        "status": status,
        "primary_binary": "agyis",
        "path": agyis_path,
        "agyis_path": agyis_path,
        "agyis_status": agyis_status,
        "agyis_details": agyis_details,
        "collision": collision,
        "details": details,
        "remediation": remediation,
    }


def _is_windows_store_python_stub(path_str: Optional[str]) -> bool:
    """Return True when path is a 0-byte Microsoft Store App Execution Alias for python/python3."""
    if not path_str or sys.platform != "win32":
        return False
    low = path_str.lower().replace("\\", "/")
    if "microsoft/windowsapps/" not in low:
        return False
    try:
        return Path(path_str).stat().st_size == 0
    except OSError:
        return True


def _resolve_tool_binary(
    name: str,
    spec: Dict[str, Any],
    hermetic_python_path: Optional[Path],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Resolve binary path on PATH, uv candidate dirs, or hermetic uv Python."""
    binary = spec.get("binary", name)
    fallback = spec.get("fallback_binary")
    resolved_path = shutil.which(binary)
    if _is_windows_store_python_stub(resolved_path):
        resolved_path = None
    if not resolved_path and fallback:
        resolved_path = shutil.which(fallback)
        if resolved_path:
            binary = fallback
    if not resolved_path and sys.platform == "win32" and (name == "python" or binary == "python3"):
        cand_py = shutil.which("python")
        if cand_py and not _is_windows_store_python_stub(cand_py):
            resolved_path = cand_py
            binary = "python"

    if not resolved_path and (name == "uv" or binary == "uv"):
        resolved_path = find_uv_binary()

    hermetic_str: Optional[str] = None
    if hermetic_python_path is not None and (name == "python" or binary in ("python3", "python")):
        hp = Path(hermetic_python_path)
        if hp.is_file() and os.access(hp, os.X_OK):
            hermetic_str = str(hp)
            if not resolved_path:
                resolved_path = hermetic_str

    return binary, resolved_path, hermetic_str


def _detect_tool_shim_and_collision(
    name: str,
    binary: str,
    resolved_path: Optional[str],
    hermetic_str: Optional[str],
) -> Tuple[bool, Optional[str], bool, Optional[str]]:
    """Detect pyenv/conda PATH hijacking shims and non-harness binary collisions."""
    is_shim = False
    shim_details = None
    if resolved_path:
        p_lower = resolved_path.replace("\\", "/").lower()
        if ".pyenv/shims" in p_lower or ".pyenv/versions" in p_lower:
            is_shim = True
            shim_details = "pyenv shim active in PATH"
        elif "conda" in p_lower or "miniconda" in p_lower:
            is_shim = True
            shim_details = "conda environment active in PATH"
        if is_shim and hermetic_str:
            shim_details = f"{shim_details} (hermetic uv Python ready at {hermetic_str})"

    is_collision = False
    collision_details = None
    if (name in ("psl", "agyis") or binary in ("psl", "agyis")) and resolved_path:
        is_harness = False
        try:
            with open(resolved_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read(2048)
                if "harness" in content or "agyis" in content:
                    is_harness = True
        except OSError:
            pass
        if (binary == "psl" and resolved_path in ("/usr/bin/psl", "/bin/psl")) or not is_harness:
            is_collision = True
            collision_details = f"Collision detected: '{binary}' resolves to non-harness binary ({resolved_path})"

    return is_shim, shim_details, is_collision, collision_details


def _probe_tool_version(binary: str, resolved_path: str, spec: Dict[str, Any]) -> Optional[str]:
    """Extract tool version string via argv or shell pipeline command."""
    raw_cmd = spec.get("version_command", f"{binary} --version")
    needs_shell = any(tok in raw_cmd for tok in ("|", "&&", "||", ";", ">", "<", "`", "$("))
    regex = spec.get("version_regex", r"([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
    try:
        if needs_shell:
            quoted_bin = shlex.quote(resolved_path)
            if raw_cmd.startswith(f"{binary} "):
                shell_cmd = f"{quoted_bin} " + raw_cmd[len(binary) + 1:]
            elif raw_cmd == binary:
                shell_cmd = quoted_bin
            else:
                shell_cmd = raw_cmd
            proc = subprocess.run(shell_cmd, shell=True, capture_output=True, text=True, timeout=3)
        else:
            argv = shlex.split(raw_cmd)
            if argv and argv[0] == binary:
                argv[0] = resolved_path
            elif not argv:
                argv = [resolved_path, "--version"]
            proc = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=3)
        stdout_s = proc.stdout if isinstance(proc.stdout, str) else ""
        stderr_s = proc.stderr if isinstance(proc.stderr, str) else ""
        m = re.search(regex, (stdout_s + " " + stderr_s).strip())
        return m.group(1) if m else None
    except (subprocess.SubprocessError, OSError, ValueError):
        return None


def _evaluate_tool_status(
    version_str: Optional[str],
    min_version_str: Optional[str],
    is_collision: bool,
    is_shim: bool,
    hermetic_str: Optional[str],
) -> Tuple[str, bool]:
    """Compute final status string and whether a shim was mitigated by hermetic Python."""
    if not version_str:
        return "UNKNOWN_VERSION", False
    if min_version_str and version_less_than(parse_version(version_str), parse_version(min_version_str)):
        return "OUTDATED", False
    if is_collision:
        return "WARNING", False
    if is_shim:
        return ("OK", True) if hermetic_str else ("WARNING", False)
    return "OK", False


def check_tool(
    name: str,
    spec: Dict[str, Any],
    hermetic_python_path: Optional[Path] = None
) -> Dict[str, Any]:
    """Audit an individual tool against its matrix specification."""
    min_version_str = spec.get("min_version")
    optional = spec.get("optional", False)
    binary, resolved_path, hermetic_str = _resolve_tool_binary(name, spec, hermetic_python_path)
    is_shim, shim_details, is_collision, collision_details = _detect_tool_shim_and_collision(
        name, binary, resolved_path, hermetic_str
    )

    if not resolved_path:
        missing_info: Dict[str, Any] = {
            "name": name,
            "binary": binary,
            "status": "OPTIONAL_MISSING" if optional else "MISSING",
            "path": None,
            "version": None,
            "min_version": min_version_str,
            "is_shim": False,
            "shim_details": None,
            "is_collision": False,
            "collision_details": None,
            "spec": spec,
        }
        if name == "ripgrep" or binary == "rg":
            install_hint = "brew install ripgrep" if sys.platform == "darwin" else "install ripgrep via your package manager"
            missing_info["advisory"] = (
                f"Optional tool 'rg' (ripgrep) not found on PATH; fast repo search will fall back to slower scans ({install_hint})."
            )
        return missing_info

    version_str = _probe_tool_version(binary, resolved_path, spec)
    status, shim_mitigated = _evaluate_tool_status(
        version_str, min_version_str, is_collision, is_shim, hermetic_str
    )
    hermetic_note: Optional[str] = None
    system_python_path: Optional[str] = None
    system_python_version: Optional[str] = None
    if (
        status in ("OUTDATED", "MISSING", "UNKNOWN", "UNKNOWN_VERSION")
        and hermetic_str
        and (name == "python" or binary in ("python3", "python"))
        and os.path.realpath(resolved_path) != os.path.realpath(hermetic_str)
    ):
        hermetic_ver = _probe_tool_version(binary, hermetic_str, spec)
        if hermetic_ver and (
            not min_version_str
            or not version_less_than(parse_version(hermetic_ver), parse_version(min_version_str))
        ):
            system_python_path = resolved_path
            system_python_version = version_str
            resolved_path = hermetic_str
            version_str = hermetic_ver
            status = "OK"
            hermetic_note = (
                f"hermetic uv Python {hermetic_ver} active; "
                f"system python3 is {system_python_version or 'unknown'}"
            )
    result_dict: Dict[str, Any] = {
        "name": name,
        "binary": binary,
        "status": status,
        "path": resolved_path,
        "version": version_str,
        "min_version": min_version_str,
        "is_shim": is_shim,
        "shim_details": shim_details,
        "is_collision": is_collision,
        "collision_details": collision_details,
        "spec": spec,
    }
    if shim_mitigated:
        result_dict["shim_mitigated"] = True
    if hermetic_str:
        result_dict["hermetic_python_path"] = hermetic_str
    if hermetic_note:
        result_dict["note"] = hermetic_note
        result_dict["system_python_path"] = system_python_path
        result_dict["system_python_version"] = system_python_version
    return result_dict


from .tool_checks_rea import (  # noqa: E402, F401
    _is_jdk21_or_higher,
    _parse_rea_providers,
    check_rea_tooling,
    configure_rea_mcp_server,
    detect_installed_ghidra_version,
    find_jdk21_path,
    find_rea_binary,
    is_ghidra_12_2_installed,
    is_rea_mcp_configured,
)
from .tool_checks_cua import (  # noqa: E402, F401
    CUA_OBSERVATION_LOOP_TOOLS,
    CUA_READONLY_TOOLS,
    CUA_SERVER_NAMES,
    CUA_WAYLAND_ENV_KEY,
    MIN_CUA_VERSION,
    check_cua_display_prerequisites,
    check_cua_tooling,
    configure_cua_mcp_server,
    find_cua_binary,
    format_cua_doctor_lines,
    get_cua_mcp_wayland_setting,
    heal_cua_tooling,
    is_cua_mcp_configured,
    is_wayland_environment,
    parse_cua_version,
)
