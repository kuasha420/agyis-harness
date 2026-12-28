# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""REA (Reverse Engineer Anything) tooling and OpenJDK 21+ runtime checks."""

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.jsonc import loads_jsonc
from harness.utils.state import atomic_write_json

from .tool_checks_common import (
    check_node_toolchain,
    parse_version,
    version_less_than,
)


def _tc_attr(name: str, default: Any = None) -> Any:
    """Resolve attributes via harness.runtime.tool_checks to honor test patches cleanly without circular imports."""
    mod = sys.modules.get("harness.runtime.tool_checks")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def find_rea_binary() -> Optional[Path]:
    """Find installed REA (Reverse Engineer Anything) binary.

    Checks PATH via shutil.which, $PNPM_HOME/rea, and standard pnpm global bin directories:
    - ~/.local/share/pnpm/rea (Linux)
    - ~/.pnpm-global/bin/rea
    - ~/Library/pnpm/rea (macOS)
    """
    path_cls = _tc_attr("Path", Path)
    shutil_mod = _tc_attr("shutil", shutil)

    which_rea = shutil_mod.which("rea")
    if which_rea:
        try:
            p = path_cls(which_rea)
            if p.is_file() and os.access(p, os.X_OK):
                return p
        except OSError:
            pass

    candidates: List[Path] = []
    pnpm_home = os.environ.get("PNPM_HOME")
    if pnpm_home:
        try:
            candidates.append(path_cls(pnpm_home) / "rea")
        except OSError:
            pass

    try:
        home = path_cls.home() if hasattr(path_cls, "home") else Path.home()
        candidates.extend(
            [
                home / ".local/share/pnpm/rea",
                home / ".pnpm-global/bin/rea",
                home / "Library/pnpm/rea",
            ]
        )
    except OSError:
        pass

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            continue

    return None


def is_rea_mcp_configured(mcp_config_path: Optional[Path] = None) -> bool:
    """Check if REA MCP server is registered and enabled in agent configuration."""
    path_cls = _tc_attr("Path", Path)
    candidates = (
        [mcp_config_path]
        if mcp_config_path is not None
        else [
            path_cls.home() / ".gemini" / "config" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity-cli" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity-ide" / "mcp_config.json",
        ]
    )
    for target_path in candidates:
        try:
            if not target_path.is_file():
                continue
            data = loads_jsonc(target_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            servers = data.get("mcpServers", {})
            if not isinstance(servers, dict):
                continue
            if "rea" in servers:
                rea_def = servers["rea"]
                if isinstance(rea_def, dict):
                    disabled_val = rea_def.get("disabled", False)
                    is_disabled = False
                    if isinstance(disabled_val, bool):
                        is_disabled = disabled_val
                    elif isinstance(disabled_val, str):
                        is_disabled = disabled_val.strip().lower() in ("true", "1", "yes")
                    elif isinstance(disabled_val, (int, float)):
                        is_disabled = bool(disabled_val)
                    if not is_disabled:
                        return True
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError, AttributeError):
            continue
    return False


def _is_jdk21_or_higher(jdk_path: Path) -> bool:
    """Verifies that a directory contains an OpenJDK/Java 21+ installation."""
    if not jdk_path.is_dir():
        return False
    # 1. Fast check: parse release file
    release_file = jdk_path / "release"
    if release_file.is_file():
        try:
            content = release_file.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'JAVA_VERSION="?(\d+)(?:\.(\d+))?', content)
            if m:
                major = int(m.group(1))
                if major >= 21:
                    return True
                if major < 21:
                    return False
        except OSError:
            pass

    # 2. Subprocess check: java -version
    java_bin = jdk_path / "bin" / "java"
    if java_bin.is_file() and os.access(java_bin, os.X_OK):
        sub_mod = _tc_attr("subprocess", subprocess)
        try:
            proc = sub_mod.run(
                [str(java_bin), "-version"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=2.0,
            )
            combined = (proc.stdout or "") + " " + (proc.stderr or "")
            m = re.search(r'version "?(\d+)(?:\.(\d+))?', combined)
            if m:
                major = int(m.group(1))
                if major >= 21:
                    return True
        except (subprocess.SubprocessError, OSError):
            pass
    return False


def _read_jdk_major(jdk_path: Path) -> int:
    """Extracts numeric Java major version from release file or directory name (0 if unknown)."""
    release_file = jdk_path / "release"
    if release_file.is_file():
        try:
            content = release_file.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'JAVA_VERSION="?(\d+)', content)
            if m:
                return int(m.group(1))
        except OSError:
            pass
    m_name = re.search(r"(\d+)", jdk_path.name)
    return int(m_name.group(1)) if m_name else 0


def detect_installed_ghidra_version(ghidra_dir: Optional[str] = None) -> Optional[str]:
    """Return installed Ghidra version string if detected (preferring 12.x), else None."""
    path_cls = _tc_attr("Path", Path)
    candidates = []
    if ghidra_dir:
        candidates.append(path_cls(ghidra_dir))
    env_dir = os.environ.get("GHIDRA_INSTALL_DIR") or os.environ.get("GHIDRA_HOME")
    if env_dir:
        candidates.append(path_cls(env_dir))
    candidates.extend([
        path_cls("/opt/ghidra"),
        path_cls("/usr/share/ghidra"),
        path_cls("/usr/local/opt/ghidra"),
        path_cls("/opt/homebrew/opt/ghidra"),
    ])
    hb_cask = path_cls("/opt/homebrew/Caskroom/ghidra")
    if hb_cask.is_dir():
        try:
            for ver_dir in sorted(hb_cask.iterdir(), reverse=True):
                if ver_dir.is_dir():
                    candidates.append(ver_dir)
                    for sub in ver_dir.glob("ghidra_*"):
                        if sub.is_dir():
                            candidates.append(sub)
        except OSError:
            pass
    fallback_ver: Optional[str] = None
    for base in candidates:
        for prop in [
            base / "Ghidra" / "application.properties",
            base / "application.properties",
        ]:
            if prop.is_file():
                try:
                    txt = prop.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r"application\.version\s*=\s*([0-9]+(?:\.[0-9]+)*)", txt)
                    if m:
                        ver = m.group(1)
                        if parse_version(ver)[0] == 12:
                            return ver
                        if fallback_ver is None:
                            fallback_ver = ver
                except OSError:
                    pass
    return fallback_ver


def is_ghidra_12_2_installed(ghidra_dir: Optional[str] = None) -> bool:
    """Checks whether Ghidra 12.2+ is detected in the environment (DEF-BB-040)."""
    ver = detect_installed_ghidra_version(ghidra_dir)
    return bool(ver and not version_less_than(parse_version(ver), (12, 2)))


def find_jdk21_path() -> Optional[Path]:
    """
    Discovers OpenJDK 21+ installation directory across environment and standard platform paths.
    Validates that the candidate directory exists on disk and reports Java >= 21.
    """
    path_cls = _tc_attr("Path", Path)
    jdk_check = _tc_attr("_is_jdk21_or_higher", _is_jdk21_or_higher)

    env_java_home = os.environ.get("JAVA_HOME")
    if env_java_home and env_java_home.strip():
        cand = path_cls(env_java_home.strip())
        if cand.is_dir() and jdk_check(cand):
            return cand.resolve()

    # Dynamically scan standard JVM roots and prefer highest installed JDK >= 21
    discovered: List[Tuple[int, Path]] = []
    jvm_roots = [
        path_cls("/usr/lib/jvm"),
        path_cls("/Library/Java/JavaVirtualMachines"),
    ]
    for hb_jdk in (
        path_cls("/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home"),
        path_cls("/opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home"),
        path_cls("/usr/local/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home"),
    ):
        if hb_jdk.is_dir() and jdk_check(hb_jdk):
            discovered.append((_read_jdk_major(hb_jdk), hb_jdk))
    for root in jvm_roots:
        try:
            if not root.is_dir():
                continue
            for entry in root.iterdir():
                cand = entry / "Contents" / "Home" if (entry / "Contents" / "Home").is_dir() else entry
                if cand.is_dir() and jdk_check(cand):
                    discovered.append((_read_jdk_major(cand), cand))
        except OSError:
            continue

    if discovered:
        discovered.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
        return discovered[0][1].resolve()

    return None


def _resolve_nondot_ghidra_dir(dr: Path) -> Optional[Path]:
    """Resolve a non-dot Ghidra project directory path for DEF-BB-038 compliance.

    Ghidra rejects any path component starting with '.' (such as '.dirtyroom').
    Prefers an existing sibling non-dot symlink (e.g. 'dirtyroom/ghidra') that
    resolves to the same directory as 'dr / ghidra', creates it safely if
    missing, and returns 'dr / ghidra' only when no leading dot is present.
    Returns None if 'dr' starts with '.' and no safe non-dot alias can be used.
    """
    ghidra_dir = dr / "ghidra"
    if not dr.name.startswith("."):
        return ghidra_dir

    nondot_name = dr.name.lstrip(".")
    if not nondot_name:
        return None

    nondot_alias = dr.parent / nondot_name
    if not nondot_alias.exists() and not nondot_alias.is_symlink():
        try:
            nondot_alias.symlink_to(dr.name, target_is_directory=True)
        except OSError:
            return None

    nondot_ghidra = nondot_alias / "ghidra"
    try:
        if nondot_ghidra.is_dir() and nondot_ghidra.resolve() == ghidra_dir.resolve():
            return nondot_ghidra
    except OSError:
        return None
    return None


def configure_rea_mcp_server(
    config_paths: Optional[List[Path]] = None,
    jdk21_path: Optional[Path] = None,
    ghidra_dir: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
) -> Tuple[List[Path], List[str]]:
    """
    Configures or updates the 'rea' MCP server entry in Antigravity mcp_config.json files.
    Returns a tuple of (configured_paths, error_messages).
    """
    path_cls = _tc_attr("Path", Path)
    jdk_check = _tc_attr("_is_jdk21_or_higher", _is_jdk21_or_higher)
    jdk_finder = _tc_attr("find_jdk21_path", find_jdk21_path)

    if config_paths is None:
        config_paths = [
            path_cls.home() / ".gemini" / "config" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity-cli" / "mcp_config.json",
            path_cls.home() / ".gemini" / "antigravity-ide" / "mcp_config.json",
        ]

    if not ghidra_dir:
        ghidra_dir = os.environ.get("GHIDRA_INSTALL_DIR")
        if not ghidra_dir:
            for cand in [
                path_cls("/opt/ghidra"),
                path_cls("/usr/local/opt/ghidra"),
                path_cls.home() / "ghidra",
            ]:
                if cand.is_dir():
                    ghidra_dir = str(cand)
                    break

    if jdk21_path is None:
        jdk21_path = jdk_finder()
    elif isinstance(jdk21_path, (str, Path)):
        p = path_cls(jdk21_path)
        jdk21_path = p.resolve() if (p.is_dir() and jdk_check(p)) else None

    configured: List[Path] = []
    errors: List[str] = []

    for cfg_p in config_paths:
        try:
            data: Dict[str, Any] = {}
            if cfg_p.is_file():
                try:
                    data = loads_jsonc(cfg_p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                    data = {}
            if not isinstance(data, dict):
                data = {}
            if "mcpServers" not in data or not isinstance(data["mcpServers"], dict):
                data["mcpServers"] = {}

            existing_rea = data["mcpServers"].get("rea")
            existing_env = (
                existing_rea.get("env")
                if isinstance(existing_rea, dict) and isinstance(existing_rea.get("env"), dict)
                else {}
            )

            # Preserve existing user-pinned env vars (REA_GHIDRA_*, AGYIS_DIRTYROOM*,
            # IMMORTAL_DIRTYROOM, REA_BINARY_MAP, etc.) across reinstalls.
            env_vars: Dict[str, str] = {
                str(k): str(v)
                for k, v in existing_env.items()
                if v is not None and str(v) != ""
            }
            env_vars["GHIDRA_INSTALL_DIR"] = (
                ghidra_dir or env_vars.get("GHIDRA_INSTALL_DIR") or "/opt/ghidra"
            )
            env_vars["REA_MCP_INPUT_SCHEMA_PROFILE"] = "full"
            env_vars["REA_MCP_OUTPUT_SCHEMA_PROFILE"] = "off"
            # Always enable global direct-mount acceleration unless explicitly disabled ("0").
            if env_vars.get("REA_GHIDRA_DIRECT_MOUNT") != "0":
                env_vars["REA_GHIDRA_DIRECT_MOUNT"] = "1"
            if jdk21_path:
                env_vars["JAVA_HOME"] = str(jdk21_path)

            try:
                from harness.re.scaffold import get_dirtyroom_root

                dr = get_dirtyroom_root(workspace_dir)
                if dr and (dr / "ghidra").is_dir():
                    raw_gprs = sorted((dr / "ghidra").glob("*.gpr"))
                    if raw_gprs:
                        ghidra_proj_dir = _resolve_nondot_ghidra_dir(dr)
                        if ghidra_proj_dir is not None:
                            gprs = sorted(ghidra_proj_dir.glob("*.gpr"))
                            if gprs:
                                env_vars["REA_GHIDRA_PROJECT_DIR"] = str(ghidra_proj_dir)
                                env_vars["REA_GHIDRA_PROJECT_NAME"] = gprs[0].stem
                                env_vars["REA_GHIDRA_PROJECT_PATH"] = str(gprs[0])
                                env_vars["AGYIS_DIRTYROOM"] = str(dr)
            except (OSError, ImportError) as exc:
                errors.append(f"Warning: Failed to resolve dirtyroom environment: {exc}")

            rea_entry: Dict[str, Any] = dict(existing_rea) if isinstance(existing_rea, dict) else {}
            rea_entry["command"] = "rea"
            rea_entry["args"] = ["mcp"]
            rea_entry["env"] = env_vars
            data["mcpServers"]["rea"] = rea_entry
            cfg_p.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(cfg_p, data, indent=2, trailing_newline=True, mode=0o600)
            configured.append(cfg_p)
        except (OSError, PermissionError) as e:
            errors.append(f"Failed to write MCP configuration to {cfg_p}: {e}")

    return configured, errors


def _parse_rea_providers(raw_json: str) -> Dict[str, Any]:
    """Parse output from 'rea providers --json' into active and unavailable providers."""
    active: List[str] = []
    unavailable: List[str] = []
    details: List[Dict[str, Any]] = []

    try:
        data = json.loads(raw_json)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return {"active": active, "unavailable": unavailable, "details": details}

    if not isinstance(data, (dict, list)):
        return {"active": active, "unavailable": unavailable, "details": details}

    candidates = data.get("analysis_provider_candidates") if isinstance(data, dict) else None
    if candidates is None and isinstance(data, dict) and "providers" in data:
        candidates = data.get("providers")
    if candidates is None:
        candidates = data

    if isinstance(candidates, list):
        for cand in candidates:
            if isinstance(cand, dict):
                provider_obj = cand.get("provider")
                if isinstance(provider_obj, dict):
                    name = str(provider_obj.get("name") or provider_obj.get("id") or "Unknown")
                else:
                    name = str(cand.get("name") or cand.get("id") or "Unknown")

                avail = cand.get("availability")
                if isinstance(avail, dict):
                    is_available = avail.get("available") is True or avail.get("status") == "available"
                    reason = str(avail.get("reason")) if avail.get("reason") is not None else None
                elif isinstance(avail, bool):
                    is_available = avail
                    reason = str(cand.get("reason")) if cand.get("reason") is not None else None
                else:
                    is_available = cand.get("available") is True or cand.get("status") == "available"
                    reason = str(cand.get("reason")) if cand.get("reason") is not None else None

                if is_available:
                    active.append(name)
                else:
                    unavailable.append(name)

                details.append({
                    "name": name,
                    "available": is_available,
                    "reason": reason,
                })
            elif isinstance(cand, str):
                active.append(cand)
                details.append({"name": cand, "available": True, "reason": None})
    elif isinstance(candidates, dict):
        for k, cand in candidates.items():
            name = str(k)
            if isinstance(cand, bool):
                is_available = cand
                reason = None
            elif isinstance(cand, dict):
                is_available = cand.get("available") is True or cand.get("status") == "available"
                reason = str(cand.get("reason")) if cand.get("reason") is not None else None
            else:
                is_available = False
                reason = str(cand)

            if is_available:
                active.append(name)
            else:
                unavailable.append(name)

            details.append({
                "name": name,
                "available": is_available,
                "reason": reason,
            })

    return {"active": active, "unavailable": unavailable, "details": details}


def _probe_rea_version_and_providers(
    rea_bin: Path,
    sub_mod: Any,
    parse_prov_fn: Any,
    timeout: float,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Probe REA CLI version and providers JSON with bounded retry and timeout."""
    version_timeout = max(float(timeout), 5.0)
    version_str: Optional[str] = None
    for _attempt in range(2):
        try:
            proc = sub_mod.run(
                [str(rea_bin), "--version"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=version_timeout,
            )
            stdout = proc.stdout if isinstance(proc.stdout, str) else ""
            stderr = proc.stderr if isinstance(proc.stderr, str) else ""
            if proc.returncode == 0:
                combined = (stdout + " " + stderr).strip()
                m = re.search(r"([0-9]+(?:\.[0-9]+)+)", combined) or re.search(
                    r"([0-9]+\.[0-9]+(?:\.[0-9]+)?)", combined
                )
                if m:
                    version_str = m.group(1)
                    break
                if stdout.strip():
                    break
            elif stdout.strip():
                break
        except subprocess.TimeoutExpired:
            version_str = None
            continue
        except (subprocess.SubprocessError, OSError, UnicodeDecodeError):
            version_str = None
            break

    providers: Dict[str, Any] = {"active": [], "unavailable": [], "details": []}
    providers_data: Any = None
    try:
        proc_prov = sub_mod.run(
            [str(rea_bin), "providers", "--json"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        stdout_prov = proc_prov.stdout if isinstance(proc_prov.stdout, str) else ""
        if proc_prov.returncode == 0 and stdout_prov.strip():
            providers = parse_prov_fn(stdout_prov)
            try:
                providers_data = json.loads(stdout_prov)
            except (json.JSONDecodeError, ValueError, TypeError):
                providers_data = None
    except (subprocess.TimeoutExpired, subprocess.SubprocessError, OSError, UnicodeDecodeError):
        providers = {"active": [], "unavailable": [], "details": []}

    if not version_str and isinstance(providers_data, dict):
        server_id = providers_data.get("server_identity")
        srv_ver = server_id.get("version") if isinstance(server_id, dict) else None
        if isinstance(srv_ver, str) and srv_ver.strip():
            m_srv = re.search(r"([0-9]+(?:\.[0-9]+)+)", srv_ver.strip())
            if m_srv:
                version_str = m_srv.group(1)

    return version_str, providers


def check_rea_tooling(
    timeout: float = 3.0,
    mcp_config_path: Optional[Path] = None,
    rea: bool = False,  # agyis: no-mutant (covered by test_rea_doctor.py)
) -> Dict[str, Any]:
    """Audit REA (Reverse Engineer Anything) tooling, version, providers, and MCP registration.

    When REA deep audit is inactive (the default fast path):
      Performs a fast-path binary presence check via shutil.which (<0.005s)
      without launching subprocesses, ensuring sub-second doctor benchmarks.

    When rea=True:
      Performs comprehensive deep diagnostics: CLI version (>=6.0.0), MCP server registration,
      dynamic OpenJDK 21+ discovery ladder, Ghidra, Hopper, IDA, JADX, and candidate providers.
    """
    deep_audit = bool(rea)
    find_bin_fn = _tc_attr("find_rea_binary", find_rea_binary)
    is_mcp_fn = _tc_attr("is_rea_mcp_configured", is_rea_mcp_configured)
    parse_prov_fn = _tc_attr("_parse_rea_providers", _parse_rea_providers)
    sub_mod = _tc_attr("subprocess", subprocess)
    parse_ver_fn = _tc_attr("parse_version", parse_version)
    ver_lt_fn = _tc_attr("version_less_than", version_less_than)
    node_chk_fn = _tc_attr("check_node_toolchain", check_node_toolchain)

    # 1. Fast-path optimization (when deep REA audit is disabled)
    if not deep_audit:
        rea_bin = find_bin_fn()
        if rea_bin:
            return {
                "status": "ok",
                "binary": str(rea_bin),
                "version": None,
                "min_version": "6.0.0",
                "fast_path": True,
                "mcp_configured": None,
                "providers": {"active": [], "unavailable": [], "details": []},
                "details": f"REA detected at {rea_bin} (run with --rea for deep audit).",
                "remediation": None,
            }
        return {
            "status": "optional_missing",
            "binary": None,
            "version": None,
            "min_version": "6.0.0",
            "fast_path": True,
            "mcp_configured": False,
            "providers": {"active": [], "unavailable": [], "details": []},
            "details": "REA binary not found (optional reverse engineering toolchain).",
            "remediation": "Install REA via: pnpm add -g rea-agents (run with --rea for full REA suite)",
        }

    # 2. Deep audit (when rea=True)
    mcp_configured = is_mcp_fn(mcp_config_path)
    rea_bin = find_bin_fn()

    if not rea_bin:
        return {
            "status": "warning",
            "binary": None,
            "version": None,
            "min_version": "6.0.0",
            "fast_path": False,
            "providers": {"active": [], "unavailable": [], "details": []},
            "mcp_configured": mcp_configured,
            "remediation": "Install REA via: pnpm add -g rea-agents (or run 'agyis doctor --rea --heal')",
            "details": "REA binary not found (--rea requested).",
        }

    version_str, providers = _probe_rea_version_and_providers(
        rea_bin, sub_mod, parse_prov_fn, timeout
    )

    min_version = "6.0.0"
    current_v = parse_ver_fn(version_str) if version_str else (0,)
    min_v = parse_ver_fn(min_version)

    if not version_str or ver_lt_fn(current_v, min_v):
        return {
            "status": "warning",
            "binary": str(rea_bin),
            "version": version_str,
            "min_version": min_version,
            "fast_path": False,
            "providers": providers,
            "mcp_configured": mcp_configured,
            "remediation": f"Update REA to >= {min_version} via: pnpm add -g rea-agents",
            "details": (
                f"REA {version_str} is outdated (< {min_version}) at {rea_bin}."
                if version_str
                else f"REA binary detected at {rea_bin}, but version could not be determined."
            ),
        }

    node_compat = node_chk_fn(timeout=timeout)
    if not node_compat.get("rea_compatible", False) or node_compat.get("status") in (
        "WARNING",
        "MISSING",
        "UNKNOWN_VERSION",
    ):
        node_status = node_compat.get("status", "UNKNOWN")
        node_ver = node_compat.get("version") or node_status
        return {
            "status": "warning",
            "binary": str(rea_bin),
            "version": version_str,
            "min_version": min_version,
            "fast_path": False,
            "providers": providers,
            "mcp_configured": mcp_configured,
            "node_toolchain": node_compat,
            "remediation": node_compat.get("remediation") or "Switch to Node 24 LTS via: pnpm env use --global 24",
            "details": f"REA {version_str} verified, but Node.js ({node_ver}) is incompatible or unavailable for REA.",
        }

    if not mcp_configured:
        return {
            "status": "warning",
            "binary": str(rea_bin),
            "version": version_str,
            "min_version": min_version,
            "fast_path": False,
            "providers": providers,
            "mcp_configured": False,
            "node_toolchain": node_compat,
            "remediation": "Run 'rea setup --yes' or register 'rea' in ~/.gemini/config/mcp_config.json (or run 'agyis doctor --rea --heal')",
            "details": f"REA {version_str} verified ({rea_bin}), but REA MCP server is not registered in agent configuration.",
        }

    rea_patch_info = None
    try:
        patcher_mod = importlib.import_module("harness.re.patcher")
        rea_patch_info = patcher_mod.check_patch()
    except (ImportError, OSError, RuntimeError):
        rea_patch_info = None

    return {
        "status": "ok",
        "binary": str(rea_bin),
        "version": version_str,
        "min_version": min_version,
        "fast_path": False,
        "providers": providers,
        "mcp_configured": True,
        "node_toolchain": node_compat,
        "rea_patch": rea_patch_info,
        "remediation": None,
        "details": f"REA {version_str} verified ({rea_bin}) with MCP registered.",
    }
