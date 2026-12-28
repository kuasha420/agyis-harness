# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Terminal report rendering for Agyis Workstation Doctor (`agyis doctor`).
Extracted from `harness/runtime/doctor.py` to keep presentation logic modular.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from harness.runtime.tool_checks_cua import format_cua_doctor_lines
from harness.utils import theme

_TIER_SYMBOLS: Dict[str, str] = {
    "OK": theme.badge("PASS", "PASS", bracketed=True),
    "PASS": theme.badge("PASS", "PASS", bracketed=True),
    "WARNING": theme.badge("WARN", "WARN", bracketed=True),
    "WARN": theme.badge("WARN", "WARN", bracketed=True),
    "OUTDATED": theme.badge("FAIL", "FAIL", bracketed=True),
    "MISSING": theme.badge("MISS", "MISS", bracketed=True),
    "OPTIONAL_MISSING": theme.badge("INFO", "INFO", bracketed=True),
    "INFO": theme.badge("INFO", "INFO", bracketed=True),
    "UNKNOWN_VERSION": theme.badge("UNKN", "UNKN", bracketed=True),
}


def _format_status_row(
    label: str,
    kind: str,
    detail: str,
    remediation: Optional[str] = None,
    label_width: int = 21,
) -> None:
    """Print an aligned status row with bracketed badge and optional remediation."""
    badge_txt = theme.badge(kind, kind, bracketed=True)
    print(f" {theme.pad_display(label, label_width)} {badge_txt} -> {detail}")
    if remediation:
        print(f"    Remediation:\n      {remediation}")


def _render_header_and_hygiene(audit: Dict[str, Any]) -> None:
    """Render banner, Python/CLI probe, hygiene rows, and package engine checks."""
    print(
        "\n"
        + theme.banner(
            "AGYIS WORKSTATION DOCTOR & RUNTIME GUARANTEE AUDIT",
            subtitle="Antigravity Immune System (Autonomous Agent Runtime)",
        )
    )
    print(f" OS Family: {audit['os_family'].upper()}")
    herm_py = audit.get("hermetic_python_available")
    if herm_py:
        print(f" Hermetic uv Python: {herm_py} (CPython >= 3.12 Ready)")
    else:
        print(" Hermetic uv Python: Not found in ~/.local/share/uv/python")

    cli_bin = audit.get("cli_binary")
    if cli_bin:
        if cli_bin.get("collision") or cli_bin.get("status") == "WARNING":
            _format_status_row("Agyis Launcher:", "WARN", str(cli_bin.get("details", "")), cli_bin.get("remediation"), 21)
        elif cli_bin.get("status") == "OK" or cli_bin.get("agyis_status") == "OK":
            _format_status_row("Agyis Launcher:", "PASS", str(cli_bin.get("agyis_path") or cli_bin.get("path") or ""), None, 21)
        else:
            _format_status_row("Agyis Launcher:", "INFO", str(cli_bin.get("details", "")), None, 21)

    for key, label, lw in (
        ("stale_psl_shims", "Stale PSL Shims:", 21),
        ("duplicate_agents", "Duplicate Agents:", 21),
        ("duplicate_skills", "Duplicate Skills:", 21),
        ("node_script_hygiene", "Node Script Hygiene:", 21),
    ):
        item = audit.get(key)
        if not item:
            continue
        st = item.get("status")
        if st == "WARNING":
            _format_status_row(label, "WARN", str(item.get("details", "")), item.get("remediation"), lw)
        elif st in ("OK", "PASS"):
            _format_status_row(label, "PASS", str(item.get("details", "")), None, lw)
        else:
            _format_status_row(label, "INFO", str(item.get("details", "")), None, lw)

    pkg_eng = audit.get("package_engines")
    if pkg_eng and pkg_eng.get("status") != "SKIPPED":
        pe_st = pkg_eng.get("status")
        pe_rem = "; ".join(pkg_eng.get("fix_hints") or []) or pkg_eng.get("remediation")
        if pe_st == "ERROR":
            _format_status_row("Package Engines:", "FAIL", str(pkg_eng.get("details", "")), pe_rem, 21)
        elif pe_st == "WARNING":
            _format_status_row("Package Engines:", "WARN", str(pkg_eng.get("details", "")), pe_rem, 21)
        elif pe_st in ("OK", "PASS"):
            _format_status_row("Package Engines:", "PASS", str(pkg_eng.get("details", "")), None, 21)


def _render_rea_section(rea_t: Dict[str, Any]) -> None:
    """Render REA tooling and provider availability rows."""
    st = rea_t.get("status")
    if rea_t.get("fast_path", False):
        if st == "ok":
            _format_status_row("REA Tooling:", "PASS", str(rea_t.get("details", "")))
        else:
            _format_status_row("REA Tooling:", "INFO", "REA not detected (optional reverse engineering toolchain)", rea_t.get("remediation"))
        return

    if st == "ok":
        v = rea_t.get("version") or "unknown"
        bin_path = rea_t.get("binary") or "rea"
        prov_active = len((rea_t.get("providers") or {}).get("active") or [])
        mcp_str = "Configured" if rea_t.get("mcp_configured") else "Not configured"
        _format_status_row("REA Tooling:", "PASS", f"rea {v} ({bin_path}) | Providers: {prov_active} active | MCP: {mcp_str}")
    elif st == "optional_missing":
        _format_status_row("REA Tooling:", "INFO", "REA not detected (optional reverse engineering toolchain)", rea_t.get("remediation"))
    elif st == "warning":
        _format_status_row("REA Tooling:", "WARN", str(rea_t.get("details", "")), rea_t.get("remediation"))
    else:
        _format_status_row("REA Tooling:", "INFO", str(rea_t.get("details", "")))

    prov_data = rea_t.get("providers") or {}
    for p in prov_data.get("details") or []:
        name = str(p.get("name") or "Unknown")
        if p.get("available"):
            sym = theme.badge("PASS", "PASS", bracketed=True)
            print(f"   • {theme.pad_display(name, 20)}: {sym} -> Active & verified")
        else:
            sym = theme.badge("INFO", "INFO", bracketed=True)
            reason_str = f" ({p.get('reason')})" if p.get('reason') else ""
            print(f"   • {theme.pad_display(name, 20)}: {sym} -> Unavailable{reason_str}")


def _render_antigravity_surfaces(audit: Dict[str, Any]) -> None:
    """Render detected Antigravity Desktop, CLI, and IDE surfaces and versions."""
    surfaces = audit.get("antigravity_surfaces")
    if isinstance(surfaces, dict):
        surf_parts = []
        for lbl, bin_k, ver_k in (
            ("Desktop", "desktop_bin", "desktop_version"),
            ("CLI", "cli_bin", "cli_version"),
            ("IDE", "ide_bin", "ide_version"),
        ):
            if surfaces.get(bin_k):
                ver = surfaces.get(ver_k)
                surf_parts.append(f"{lbl} v{ver}" if ver else f"{lbl} (detected)")
        if surf_parts:
            _format_status_row("Antigravity Surfaces:", "PASS", " · ".join(surf_parts))
        else:
            _format_status_row("Antigravity Surfaces:", "INFO", "No Antigravity binaries detected on PATH")

    fleet_caps = audit.get("fleet_capabilities")
    if isinstance(fleet_caps, dict):
        fc_st = str(fleet_caps.get("status") or "INFO").upper()
        fc_kind = "PASS" if fc_st in ("OK", "PASS") else ("WARN" if fc_st == "WARNING" else "INFO")
        _format_status_row(
            "Fleet Readiness:",
            fc_kind,
            str(fleet_caps.get("details") or ""),
            fleet_caps.get("remediation") if fc_kind != "PASS" else None,
        )
        opt_bins = fleet_caps.get("optional_binaries") or []
        if opt_bins:
            parts = []
            for entry in opt_bins:
                name = str(entry.get("name") or "")
                mark = "ok" if entry.get("available") else "missing"
                parts.append(f"{name}={mark}")
            _format_status_row("Optional Runtimes:", "INFO", " · ".join(parts))


def _render_telemetry_section(audit: Dict[str, Any]) -> None:
    """Render telemetry daemon, split-brain DB, and hub capability rows."""
    telem_d = audit.get("telemetry_daemon")
    if telem_d:
        st = telem_d.get("status")
        msg = str(telem_d.get("message") or telem_d.get("details", ""))
        td_kind = "PASS" if st in ("OK", "PASS") else ("WARN" if st == "WARNING" else "INFO")
        _format_status_row("Telemetry Daemon:", td_kind, msg, telem_d.get("remediation") if td_kind == "WARN" else None)
        lag = telem_d.get("telemetry_lag") or {}
        sh = telem_d.get("sync_health") or {}
        if sh.get("last_harvest_at") or lag.get("unsynced_local") or lag.get("stale_local"):
            print(
                f"    Sync Health:      state={sh.get('status', 'unknown')}, "
                f"last_harvest={str(sh.get('last_harvest_at') or 'never')[:19]}, "
                f"lag={lag.get('unsynced_local', 0)} unsynced / {lag.get('stale_local', 0)} stale"
            )

    sb = audit.get("telemetry_db_split_brain")
    if sb:
        sb_st = sb.get("status")
        sb_kind = "WARN" if sb_st == "WARNING" else ("PASS" if sb_st in ("OK", "PASS") else "INFO")
        _format_status_row(
            "Telemetry DB:",
            sb_kind,
            str(sb.get("details", "")),
            sb.get("remediation") if sb_kind == "WARN" else None,
        )

    hub_caps = audit.get("telemetry_hub_capabilities")
    if hub_caps and hub_caps.get("status") != "SKIPPED":
        hc_st = hub_caps.get("status")
        hc_kind = "WARN" if hc_st == "WARNING" else ("PASS" if hc_st in ("OK", "PASS") else "INFO")
        _format_status_row(
            "Telemetry Hub:",
            hc_kind,
            str(hub_caps.get("details", "")),
            hub_caps.get("remediation") if hc_kind == "WARN" else None,
        )


def _render_services_and_toolchains(audit: Dict[str, Any]) -> None:
    """Render hooks, DB port, telemetry daemon, AFF, REA, and CUA sections."""
    hooks_h = audit.get("hooks_health")
    if hooks_h:
        if hooks_h.get("status") == "WARNING":
            _format_status_row("Lifecycle Hooks:", "WARN", f"{len(hooks_h.get('failures', []))} failure(s) in {hooks_h.get('hooks_path')}")
            for fail in hooks_h.get("failures", []):
                print(f"    {theme.badge('WARN', str(fail))}")
            if hooks_h.get("remediation"):
                print(f"    Remediation:\n      {hooks_h['remediation']}")
        elif hooks_h.get("status") == "OK":
            hook_count = len(hooks_h.get("checked_hooks", []))
            _format_status_row("Lifecycle Hooks:", "PASS", f"{hook_count} hooks verified ({hooks_h.get('hooks_path')})")
        else:
            _format_status_row("Lifecycle Hooks:", "INFO", str(hooks_h.get("status", "")))

    db_conflict = audit.get("database_port_conflicts")
    if db_conflict:
        port = db_conflict.get("port", 5432)
        db_st = db_conflict.get("status")
        db_kind = "WARN" if db_st == "WARNING" else ("PASS" if db_st in ("OK", "PASS") else "INFO")
        _format_status_row(
            f"Database Port ({port}):",
            db_kind,
            str(db_conflict.get("details", "")),
            db_conflict.get("remediation") if db_kind == "WARN" else None,
        )

    _render_telemetry_section(audit)

    aff_data = audit.get("architectural_fitness")
    if aff_data:
        st = aff_data.get("status", "PASS")
        score = aff_data.get("score", 100.0)
        scanned = aff_data.get("scanned_files_count", 0)
        lat = aff_data.get("benchmark_latency_s", 0.0)
        aff_kind = "PASS" if st in ("PASS", "OK") else ("WARN" if st == "WARNING" else "FAIL")
        _format_status_row(
            "Architectural Fitness (AFF):",
            aff_kind,
            f"Score: {score:.1f}/100 ({scanned} files in {lat:.3f}s)",
            label_width=28,
        )

    pv_data = audit.get("plugin_validation")
    if pv_data and pv_data.get("status") != "SKIPPED":
        pv_st = pv_data.get("status", "FAIL")
        pv_findings = pv_data.get("findings") or []
        pv_blocking = pv_data.get("blocking_findings")
        pv_blocking_count = len(pv_blocking) if isinstance(pv_blocking, list) else len(pv_findings)
        pv_kind = "PASS" if pv_st == "PASS" else "FAIL"
        pv_detail = (
            f"agy plugin validate --strict passed ({len(pv_findings)} note(s))"
            if pv_kind == "PASS" and pv_findings
            else (
                "agy plugin validate --strict passed (0 findings)"
                if pv_kind == "PASS"
                else f"agy plugin validate --strict failed ({pv_blocking_count} blocking finding(s), exit={pv_data.get('exit_code')})"
            )
        )
        _format_status_row(
            "Plugin Validate:",
            pv_kind,
            pv_detail,
            "Run 'agy plugin validate . --strict' to inspect findings." if pv_kind == "FAIL" else None,
        )

    _render_antigravity_surfaces(audit)

    rea_t = audit.get("rea_tooling")
    if rea_t:
        _render_rea_section(rea_t)

    cloned_plugins = audit.get("cloned_plugins")
    if cloned_plugins and cloned_plugins.get("plugins"):
        cp_st = cloned_plugins.get("status")
        cp_kind = "WARN" if cp_st == "WARNING" else "PASS"
        _format_status_row(
            "Cloned Plugins:",
            cp_kind,
            str(cloned_plugins.get("details", "")),
            cloned_plugins.get("remediation") if cp_kind == "WARN" else None,
        )

    harness_upd = audit.get("harness_update")
    if harness_upd:
        hu_st = harness_upd.get("status")
        hu_kind = "INFO" if hu_st == "INFO" else "PASS"
        _format_status_row(
            "Harness Update:",
            hu_kind,
            str(harness_upd.get("details", "")),
            harness_upd.get("remediation") if hu_kind == "INFO" else None,
        )

    ff_data = audit.get("feature_flags")
    if ff_data:
        ff_st = ff_data.get("status")
        ff_kind = "WARN" if ff_st == "WARNING" else "PASS"
        ff_detail = str(
            ff_data.get("details")
            or f"channel={ff_data.get('channel', 'stable')} | {ff_data.get('enabled_count', 0)}/{ff_data.get('total_flags', 0)} enabled"
        )
        _format_status_row(
            "Feature Flags:",
            ff_kind,
            ff_detail,
            ff_data.get("remediation") if ff_kind == "WARN" else None,
        )

    for line in format_cua_doctor_lines(audit.get("cua_tooling") or {}):
        print(line)
    print(theme.rule())


def _render_tiers_and_summary(audit: Dict[str, Any]) -> None:
    """Render tiered tool audit, forensic toolchain, and summary footer."""
    arrow = theme.style(theme.GLYPHS["ARROW"], "optical")
    for tier_key, tier_data in audit["tiers"].items():
        tier_title = tier_key.replace("_", " ").upper()
        print(f"\n{arrow} {theme.style(tier_title, 'ink', bold=True)}: {tier_data['description']}")
        for tool in tier_data["tools"]:
            sym = _TIER_SYMBOLS.get(tool["status"], "[????]")
            v_info = tool["version"] or "N/A"
            req_info = f"(min: {tool['min_version']})" if tool["min_version"] else ""
            if tool.get("is_shim"):
                shim_kind = "INFO" if tool.get("status") == "OK" else "WARN"
                shim_note = f" {theme.badge(shim_kind, shim_kind, bracketed=True)} {tool['shim_details']}"
            elif tool.get("note"):
                shim_note = f" {theme.badge('INFO', 'INFO', bracketed=True)} {tool['note']}"
            else:
                shim_note = ""
            print(
                f"  {theme.pad_display(sym, 8)} {theme.pad_display(tool['name'], 10)} "
                f"{theme.pad_display(v_info, 12)} {theme.pad_display(req_info, 14)} "
                f"-> {tool['path'] or 'NOT FOUND'}{shim_note}"
            )

    ft = audit.get("forensic_toolchain")
    if ft:
        prof = ft.get("profile", "static-cleanroom")
        print(f"\n{arrow} {theme.style(f'REVERSE ENGINEERING & DIRTYROOM TOOLCHAIN (Profile: {prof})', 'ink', bold=True)}")
        for tool in ft.get("tools", []):
            st = tool.get("status", "INFO")
            sym = _TIER_SYMBOLS.get(st, f"[{st:^4}]")
            t_name = tool.get("name", "tool")
            v_info = tool.get("version") or "N/A"
            p_info = tool.get("path") or "NOT FOUND"
            cat = f"[{tool.get('category', 'core')}]"
            print(
                f"  {theme.pad_display(sym, 8)} {theme.pad_display(t_name, 20)} "
                f"{theme.pad_display(cat, 10)} {theme.pad_display(v_info, 14)} -> {p_info}"
            )
        if ft.get("remediation"):
            print("    Remediation:")
            for rem in ft.get("remediation"):
                print(f"      • {rem}")

    summ = audit["summary"]
    print("\n" + theme.rule())
    print(f" Summary: {summ['ok']} OK | {summ['warning']} Warnings | {summ['outdated']} Outdated | {summ['missing']} Missing")
    print(theme.rule("━") + "\n")


def print_cli_report(audit: Dict[str, Any]) -> None:
    """Print beautifully styled terminal report."""
    _render_header_and_hygiene(audit)
    _render_services_and_toolchains(audit)
    _render_tiers_and_summary(audit)
