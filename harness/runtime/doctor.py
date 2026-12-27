#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness for Google Antigravity™
Workstation Diagnostic & Environment Health Engine (agyis doctor)
Antigravity Immune System (Self-Healing Runtime Architecture)

Audits host workstation runtimes against harness/runtime/matrix.json across:
- Tier 1: Core Languages & Package Managers (Python >= 3.12, Node >= 20, uv, pnpm)
- Tier 2: Core SWE CLI (git, gh, ripgrep, fd)
- Tier 3: Remote/Host (ssh)

Detects pyenv/conda shim hijacking, audits hermetic uv toolchains, probes agyis
CLI binary and stale PSL shims, and provides zero-sudo auto-healing via `--heal`.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.runtime.engine_checks import check_package_engines
from harness.runtime.healing import heal_environment
from harness.runtime.hygiene_checks import (
    check_cloned_plugins,
    check_database_port_conflicts,
    check_duplicate_agents,
    check_duplicate_skills,
    check_hooks_health,
    check_node_script_hygiene,
)
from harness.runtime.re_checks import audit_forensic_toolchain, is_re_workspace
from harness.runtime.tool_checks import (
    REPO_ROOT,
    check_cli_binary,
    check_rea_tooling,
    check_stale_psl_shims,
    check_tool,
    detect_os_family,
    find_hermetic_uv_python,
    find_rea_binary,
    parse_version,
)
from harness.runtime.doctor_report import _format_status_row, print_cli_report
from harness.runtime.tool_checks_common import register_cua_flags, register_rea_flags
from harness.runtime.tool_checks_cua import check_cua_tooling
from harness.utils import theme

DEFAULT_MATRIX = Path(__file__).resolve().parent / "matrix.json"

__all__ = [
    "DEFAULT_MATRIX",
    "REPO_ROOT",
    "audit_environment",
    "audit_forensic_toolchain",
    "check_architectural_fitness",
    "check_cli_binary",
    "check_cloned_plugins",
    "check_database_port_conflicts",
    "check_duplicate_agents",
    "check_duplicate_skills",
    "check_feature_flags",
    "check_hooks_health",
    "check_node_script_hygiene",
    "check_package_engines",
    "check_plugin_validation",
    "check_rea_tooling",
    "check_stale_psl_shims",
    "check_telemetry_daemon",
    "check_telemetry_db_split_brain",
    "check_telemetry_hub_capabilities",
    "check_tool",
    "detect_os_family",
    "execute_doctor_cli",
    "find_hermetic_uv_python",
    "find_rea_binary",
    "heal_environment",
    "is_re_workspace",
    "main",
    "parse_version",
    "print_cli_report",
    "run_doctor",
    "run_doctor_checks",
]


def check_feature_flags(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Audit global and workspace feature flag overrides for unknown keys or invalid types."""
    from harness.runtime.feature_flags import audit_feature_flags

    return audit_feature_flags(workspace_root=workspace_root)


def check_harness_update() -> Dict[str, Any]:
    """Read-only cached update check for doctor (zero network; strictly INFO or OK)."""
    from harness import __version__
    from harness.delivery.upgrade_notifier import read_cached_update_notice

    notice = read_cached_update_notice(installed_version=__version__)
    if notice and notice.get("update_available"):
        latest = str(notice.get("latest_version") or "")
        chan = str(notice.get("channel") or "auto")
        return {
            "status": "INFO",
            "update_available": True,
            "installed_version": __version__,
            "latest_version": latest,
            "channel": chan,
            "details": f"Update available: v{__version__} -> v{latest} (channel={chan})",
            "remediation": "Run 'agyis upgrade' to update.",
        }
    return {
        "status": "OK",
        "update_available": False,
        "installed_version": __version__,
        "details": f"v{__version__} (cached check)",
    }


def check_plugin_validation(workspace_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Run `agy plugin validate --strict --json` when workspace contains plugin.json."""
    if not workspace_root:
        return None
    target_ws = Path(workspace_root).resolve()
    if not (target_ws / "plugin.json").is_file():
        return None
    from harness.release.plugin_validate import run_agy_plugin_validate

    return run_agy_plugin_validate(target_ws, strict=True)


def check_architectural_fitness(workspace_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Audits workspace structural invariants and architectural fitness (ADR-014 / Phase 1)."""
    if not workspace_root:
        return None
    target_ws = Path(workspace_root).resolve()
    if not (target_ws / "harness").is_dir():
        return None
    try:
        from harness.runtime.aff import audit_architectural_fitness

        rep = audit_architectural_fitness(workspace_root=target_ws)
        return rep.to_dict()
    except Exception as exc:
        return {
            "status": "FAIL",
            "score": 0.0,
            "error": str(exc),
            "details": f"AFF evaluation crashed: {exc}",
            "scanned_files_count": 0,
            "benchmark_latency_s": 0.0,
        }


from harness.telemetry.migrate_db import (
    check_telemetry_db_split_brain,
    check_telemetry_hub_capabilities,
)


def check_telemetry_daemon() -> Optional[Dict[str, Any]]:
    """Checks the status and harvest/sync health of agyis-sync.service (Issue #55)."""
    if not shutil.which("systemctl"):
        return None

    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", "agyis-sync.service"],
            capture_output=True,
            text=True,
            timeout=0.5,
        )
        output = (proc.stdout or proc.stderr or "").strip().lower()
    except Exception:
        output = "unknown"

    sync_health: Dict[str, Any] = {}
    telemetry_lag: Dict[str, Any] = {}
    try:
        from harness.telemetry.sync.daemon import compute_telemetry_lag, read_sync_status
        sync_health = read_sync_status()
        telemetry_lag = compute_telemetry_lag()
    except (ImportError, OSError, ValueError, RuntimeError):
        sync_health = {}
        telemetry_lag = {}

    if output == "active":
        failures = int(sync_health.get("consecutive_failures") or 0)
        if failures > 0 or sync_health.get("status") == "error":
            last_err = sync_health.get("last_error") or "consecutive daemon failures"
            remediation = (
                f"agyis-sync.service is active but failing ({failures} consecutive failure(s): {last_err}). "
                "Run 'agyis sync' or check 'agyis sync --service status'."
            )
            return {
                "status": "WARNING",
                "service": "agyis-sync.service",
                "state": "active_failing",
                "message": remediation,
                "details": remediation,
                "remediation": remediation,
                "sync_health": sync_health,
                "telemetry_lag": telemetry_lag,
            }
        daemon_ver = str(sync_health.get("daemon_version") or "").strip()
        if daemon_ver:
            import harness
            current_ver = str(getattr(harness, "__version__", "") or "").strip()
            if current_ver and daemon_ver != current_ver:
                remediation = (
                    f"agyis-sync.service is running version {daemon_ver} != installed {current_ver}. "
                    "Run 'agyis sync --service restart'."
                )
                return {
                    "status": "WARNING",
                    "service": "agyis-sync.service",
                    "state": "version_drift",
                    "daemon_version": daemon_ver,
                    "installed_version": current_ver,
                    "message": remediation,
                    "details": remediation,
                    "remediation": remediation,
                    "sync_health": sync_health,
                    "telemetry_lag": telemetry_lag,
                }
        return {
            "status": "OK",
            "service": "agyis-sync.service",
            "state": "active",
            "message": "Telemetry Sync Service (agyis-sync.service is active)",
            "details": "Telemetry Sync Service (agyis-sync.service is active)",
            "sync_health": sync_health,
            "telemetry_lag": telemetry_lag,
        }
    elif output == "failed":
        remediation = "agyis-sync.service in failed state. Run 'agyis sync --service status' for logs."
        return {
            "status": "WARNING",
            "service": "agyis-sync.service",
            "state": "failed",
            "message": remediation,
            "details": remediation,
            "remediation": remediation,
            "sync_health": sync_health,
            "telemetry_lag": telemetry_lag,
        }
    elif output == "inactive":
        remediation = "agyis-sync.service is inactive. Run 'agyis sync --service install' / 'start' to enable background sync."
        return {
            "status": "WARNING",
            "service": "agyis-sync.service",
            "state": "inactive",
            "message": remediation,
            "details": remediation,
            "remediation": remediation,
            "sync_health": sync_health,
            "telemetry_lag": telemetry_lag,
        }
    else:
        remediation = f"agyis-sync.service is {output}. Run 'agyis sync --service install' / 'start' to enable background sync."
        return {
            "status": "WARNING",
            "service": "agyis-sync.service",
            "state": output,
            "message": remediation,
            "details": remediation,
            "remediation": remediation,
            "sync_health": sync_health,
            "telemetry_lag": telemetry_lag,
        }


def run_doctor_checks(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Runs all doctor checks and returns audit results dictionary."""
    return run_doctor(*args, **kwargs)


def _workspace_config_has_rea(workspace_root: Optional[Path] = None) -> bool:
    """Return True when workspace .agyis/config.json or .psl/config.json enables REA."""
    curr = (workspace_root or Path.cwd()).resolve()
    for rel in (".agyis/config.json", ".psl/config.json"):
        cfg_file = curr / rel
        if not cfg_file.is_file():
            continue
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and bool(data.get("rea")):
            return True
    return False


_SEMVER_SURFACE_RE = re.compile(r"(\d+\.\d+\.\d+)")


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


def _probe_antigravity_surface_versions(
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
        try:
            resolved_ide = Path(ide_bin).resolve()
            ide_candidates.insert(0, resolved_ide.parent.parent / "resources" / "app" / "product.json")
        except OSError:
            pass
        ide_ver = _read_json_version(ide_candidates, ("ideVersion", "version"))

    if desktop_bin:
        desktop_candidates: List[Path] = [
            Path("/opt/Antigravity/resources/app/package.json"),
            Path("/usr/lib/antigravity/resources/app/package.json"),
        ]
        try:
            resolved_desktop = Path(desktop_bin).resolve()
            desktop_candidates = [
                resolved_desktop.parent.parent / "resources" / "app" / "package.json",
                resolved_desktop.parent / "resources" / "app" / "package.json",
                *desktop_candidates,
            ]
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
            plist_path = Path("/Applications/Antigravity.app/Contents/Info.plist")
            try:
                if plist_path.is_file():
                    import plistlib

                    pl = plistlib.loads(plist_path.read_bytes())
                    if isinstance(pl, dict):
                        m = _SEMVER_SURFACE_RE.search(str(pl.get("CFBundleShortVersionString") or ""))
                        if m:
                            desktop_ver = m.group(1)
            except (OSError, ValueError, ImportError):
                pass

    return {
        "desktop_version": desktop_ver,
        "cli_version": cli_ver,
        "ide_version": ide_ver,
    }


def audit_environment(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Alias for run_doctor for backward-compatible environment auditing."""
    return run_doctor(*args, **kwargs)


def _summarize_subsystem_warnings(
    results: Dict[str, Any],
    rea_active: bool,
    re_active: bool,
) -> None:
    """Tally warning and optional_missing counts from subsystem probes into results['summary']."""
    summary = results["summary"]
    cli_binary = results["cli_binary"]
    if cli_binary.get("collision") or cli_binary.get("status") == "WARNING":
        summary["warning"] += 1

    for key in (
        "stale_psl_shims",
        "duplicate_agents",
        "duplicate_skills",
        "node_script_hygiene",
        "database_port_conflicts",
        "cloned_plugins",
        "feature_flags",
        "telemetry_db_split_brain",
        "telemetry_hub_capabilities",
    ):
        if (results.get(key) or {}).get("status") == "WARNING":
            summary["warning"] += 1

    pkg_eng = results["package_engines"]
    if pkg_eng and pkg_eng.get("status") in ("WARNING", "ERROR"):
        summary["warning"] += 1
    if results["hooks_health"].get("status") != "OK":
        summary["warning"] += 1
    telem = results["telemetry_daemon"]
    if telem and telem.get("status") == "WARNING":
        summary["warning"] += 1
    aff = results["architectural_fitness"]
    if aff and aff.get("status") in ("WARNING", "FAIL"):
        summary["warning"] += 1
    pv = results.get("plugin_validation")
    if pv and pv.get("status") == "FAIL":
        summary["warning"] += 1

    rea_tooling = results["rea_tooling"]
    if rea_active and rea_tooling.get("status") == "warning":
        summary["warning"] += 1
    elif rea_tooling.get("status") == "optional_missing":
        summary["optional_missing"] += 1

    cua_tooling = results["cua_tooling"]
    if cua_tooling.get("status") == "warning":
        summary["warning"] += 1
    elif cua_tooling.get("status") == "optional_missing":
        summary["optional_missing"] += 1

    ft = results["forensic_toolchain"]
    if ft:
        ft_summ = ft.get("summary", {})
        summary["forensic_pass"] = ft_summ.get("pass", 0)
        summary["optional_missing"] += ft_summ.get("info", 0)
        if re_active:
            summary["warning"] += ft_summ.get("warn", 0)


def _populate_tiers_summary(
    results: Dict[str, Any],
    matrix: Dict[str, Any],
    checked_tools: Dict[Tuple[str, str], Any],
) -> None:
    """Populate results['tiers'] and tally tool status counts."""
    status_bucket = {
        "OK": "ok",
        "WARNING": "warning",
        "OUTDATED": "outdated",
        "MISSING": "missing",
        "OPTIONAL_MISSING": "optional_missing",
    }
    summary = results["summary"]
    for tier_key, tier_data in matrix.get("tiers", {}).items():
        tier_results = []
        for tool_name, _ in tier_data.get("tools", {}).items():
            check = checked_tools[(tier_key, tool_name)]
            tier_results.append(check)
            summary["total_tools"] += 1
            bucket = status_bucket.get(check["status"])
            if bucket:
                summary[bucket] += 1

        results["tiers"][tier_key] = {
            "description": tier_data.get("description", ""),
            "tools": tier_results,
        }


def run_doctor(
    matrix_path: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    hooks_path: Optional[Path] = None,
    mcp_config_path: Optional[Path] = None,
    repo_root: Optional[Path] = None,
    re_toolchain: bool = False,
    rea: bool = False,
    cua: bool = False,
) -> Dict[str, Any]:
    """Perform complete workstation runtime audit."""
    eff_matrix = matrix_path if matrix_path is not None else DEFAULT_MATRIX
    if not eff_matrix.exists():
        raise FileNotFoundError(f"Matrix file not found: {eff_matrix}")

    with open(eff_matrix, "r", encoding="utf-8") as f:
        matrix = json.load(f)

    effective_workspace = workspace_root or repo_root
    os_family = detect_os_family()
    hermetic_python = find_hermetic_uv_python()
    cli_binary = check_cli_binary()
    stale_psl_shims = check_stale_psl_shims()
    duplicate_agents = check_duplicate_agents(config_dir=config_dir)
    duplicate_skills = check_duplicate_skills(workspace_root=effective_workspace, config_dir=config_dir)
    node_script_hygiene = check_node_script_hygiene(workspace_root=effective_workspace)
    hooks_health = check_hooks_health(hooks_path=hooks_path)
    feature_flags = check_feature_flags(workspace_root=effective_workspace)
    architectural_fitness = check_architectural_fitness(effective_workspace)

    is_re = is_re_workspace(effective_workspace)
    ws_cfg_rea = _workspace_config_has_rea(effective_workspace)
    re_active = bool(re_toolchain or is_re)
    rea_active = bool(rea or re_active or ws_cfg_rea)

    # Execute independent subprocess probes concurrently to keep fast-path doctor <1.0s.
    with ThreadPoolExecutor(max_workers=12) as pool:
        fut_db = pool.submit(check_database_port_conflicts, workspace_root=effective_workspace)
        fut_pkg_eng = pool.submit(check_package_engines, effective_workspace or Path.cwd())
        fut_daemon = pool.submit(check_telemetry_daemon)
        fut_split_brain = pool.submit(check_telemetry_db_split_brain, workspace_root=effective_workspace)
        fut_hub_caps = pool.submit(
            check_telemetry_hub_capabilities,
            allow_network=(os.environ.get("AGYIS_DOCTOR_PROBE_HUB") == "1"),
        )
        fut_plugins = pool.submit(check_cloned_plugins, config_dir=config_dir)
        fut_rea = pool.submit(
            check_rea_tooling,
            mcp_config_path=mcp_config_path,
            rea=rea_active,
        )
        fut_ft = pool.submit(audit_forensic_toolchain, workspace_dir=effective_workspace) if re_active else None
        fut_cua = pool.submit(check_cua_tooling, cua=cua, mcp_config_path=mcp_config_path)
        has_plugin_manifest = effective_workspace is not None and (Path(effective_workspace) / "plugin.json").is_file()
        fut_pv = pool.submit(check_plugin_validation, effective_workspace) if has_plugin_manifest else None
        desktop_bin = shutil.which("antigravity")
        cli_bin = shutil.which("agy")
        ide_bin = shutil.which("antigravity-ide")
        fut_surf = pool.submit(_probe_antigravity_surface_versions, desktop_bin, cli_bin, ide_bin)
        tool_futures: Dict[Tuple[str, str], Any] = {}
        for tier_key, tier_data in matrix.get("tiers", {}).items():
            for tool_name, tool_spec in tier_data.get("tools", {}).items():
                tool_futures[(tier_key, tool_name)] = pool.submit(
                    check_tool, tool_name, tool_spec, hermetic_python
                )

        database_port_conflicts = fut_db.result()
        package_engines = fut_pkg_eng.result()
        telemetry_daemon = fut_daemon.result()
        telemetry_db_split_brain = fut_split_brain.result()
        telemetry_hub_capabilities = fut_hub_caps.result()
        cloned_plugins = fut_plugins.result()
        rea_tooling = fut_rea.result()
        cua_tooling = fut_cua.result()
        plugin_validation = fut_pv.result() if fut_pv else None
        forensic_toolchain = fut_ft.result() if fut_ft else None
        surface_versions = fut_surf.result()
        checked_tools = {k: fut.result() for k, fut in tool_futures.items()}

    antigravity_surfaces = {
        "desktop_bin": desktop_bin,
        "cli_bin": cli_bin,
        "ide_bin": ide_bin,
        "desktop_version": surface_versions.get("desktop_version"),
        "cli_version": surface_versions.get("cli_version"),
        "ide_version": surface_versions.get("ide_version"),
        "desktop_dir": (Path.home() / ".gemini" / "antigravity").is_dir(),
        "cli_dir": (Path.home() / ".gemini" / "antigravity-cli").is_dir(),
        "ide_dir": (Path.home() / ".gemini" / "antigravity-ide").is_dir(),
        "canonical_config": (Path.home() / ".gemini" / "config" / "config.json").is_file(),
        "cli_settings": (Path.home() / ".gemini" / "antigravity-cli" / "settings.json").is_file(),
    }

    results: Dict[str, Any] = {
        "os_family": os_family,
        "hermetic_python_available": str(hermetic_python) if hermetic_python else None,
        "path_environment": os.environ.get("PATH", ""),
        "cli_binary": cli_binary,
        "stale_psl_shims": stale_psl_shims,
        "duplicate_agents": duplicate_agents,
        "duplicate_skills": duplicate_skills,
        "node_script_hygiene": node_script_hygiene,
        "package_engines": package_engines,
        "hooks_health": hooks_health,
        "database_port_conflicts": database_port_conflicts,
        "telemetry_daemon": telemetry_daemon,
        "telemetry_db_split_brain": telemetry_db_split_brain,
        "telemetry_hub_capabilities": telemetry_hub_capabilities,
        "cloned_plugins": cloned_plugins,
        "feature_flags": feature_flags,
        "harness_update": check_harness_update(),
        "rea_tooling": rea_tooling,
        "cua_tooling": cua_tooling,
        "architectural_fitness": architectural_fitness,
        "plugin_validation": plugin_validation,
        "antigravity_surfaces": antigravity_surfaces,
        "rea": rea_active,
        "cua": cua,
        "re_toolchain": re_active,
        "forensic_toolchain": forensic_toolchain,
        "tiers": {},
        "summary": {
            "total_tools": 0,
            "ok": 0,
            "warning": 0,
            "outdated": 0,
            "missing": 0,
            "optional_missing": 0,
        },
    }

    _summarize_subsystem_warnings(results, rea_active=rea_active, re_active=re_active)
    _populate_tiers_summary(results, matrix, checked_tools)
    return results

def execute_doctor_cli(
    matrix_path: Path,
    *,
    workspace_root: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    rea: bool = False,
    re_toolchain: bool = False,
    cua: bool = False,
    heal: bool = False,
    as_json: bool = False,
) -> int:
    """Shared doctor execution and optional --heal flow for CLI and standalone entrypoints."""
    audit = run_doctor(
        matrix_path,
        workspace_root=workspace_root,
        config_dir=config_dir,
        rea=rea,
        re_toolchain=re_toolchain,
        cua=cua,
    )

    if heal:
        if not as_json:
            print_cli_report(audit)
            print(f"\n{theme.badge('BRAND')} {theme.style('Executing Auto-Healing...', 'ink', bold=True)}")
        heal_kwargs: Dict[str, Any] = {
            "rea": rea,
            "re_toolchain": re_toolchain,
            "cua": cua,
            "workspace_dir": workspace_root or Path.cwd().resolve(),
        }
        if config_dir is not None:
            heal_kwargs["config_dir"] = config_dir
        actions = heal_environment(audit, matrix_path, **heal_kwargs)
        if not as_json:
            for act in actions:
                print(f"  {theme.badge('PASS')} {act}")
            print()
        audit = run_doctor(
            matrix_path,
            workspace_root=workspace_root,
            config_dir=config_dir,
            rea=rea,
            re_toolchain=re_toolchain,
            cua=cua,
        )
        if as_json:
            audit = dict(audit)
            audit["heal_actions"] = actions
    elif not as_json:
        print_cli_report(audit)

    if as_json:
        print(json.dumps(audit, indent=2))

    if audit["summary"]["missing"] > 0 or audit["summary"]["outdated"] > 0:
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Agyis Workstation Diagnostic & Runtime Guarantee (Antigravity Immune System)"
    )
    parser.add_argument(
        "--matrix",
        type=Path,
        default=DEFAULT_MATRIX,
        help="Path to matrix.json",
    )
    parser.add_argument("--json", action="store_true", help="Output raw JSON results")
    parser.add_argument("--heal", action="store_true", help="Execute safe user-space auto-healing")
    parser.add_argument(
        "--workspace",
        "-w",
        type=Path,
        default=None,
        help="Target workspace path to inspect for config/RE activation",
    )
    register_rea_flags(
        parser,
        help_text="Enable Reverse Engineer Anything (REA) diagnostics and provider audit",
    )
    register_cua_flags(parser)
    parser.add_argument(
        "--re",
        dest="re_toolchain",
        action="store_true",
        help="Audit reverse engineering & dirtyroom forensic toolchain (Ghidra, objdump, tshark, ydotool)",
    )
    parser.add_argument(
        "--anti-synthetic",
        action="store_true",
        help="Audit test files for synthetic, tautological, and fake test smells (Epic #51 R1)",
    )
    parser.add_argument(
        "--test-path",
        type=Path,
        default=None,
        metavar="PATH",
        help="Target directory or specific test file to audit (defaults to workspace test suites)",
    )
    args = parser.parse_args()

    if getattr(args, "anti_synthetic", False):
        from harness.test_smells.test_smells import run_anti_synthetic_doctor
        return run_anti_synthetic_doctor(
            target_path=getattr(args, "test_path", None),
            as_json=bool(getattr(args, "json", False)),
        )

    rea_flag = bool(getattr(args, "rea", False))  # agyis: no-mutant (argparse always sets args.rea)
    re_tool = bool(getattr(args, "re_toolchain", False) or getattr(args, "re", False))
    ws_root = Path(args.workspace).resolve() if getattr(args, "workspace", None) else Path.cwd().resolve()
    return execute_doctor_cli(
        args.matrix,
        workspace_root=ws_root,
        rea=rea_flag,
        re_toolchain=re_tool,
        cua=bool(getattr(args, "cua", False)),
        heal=bool(getattr(args, "heal", False)),
        as_json=bool(getattr(args, "json", False)),
    )


if __name__ == "__main__":
    sys.exit(main())
