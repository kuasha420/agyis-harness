# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Generative UI Widget Renderer & CLI Fallback Formatter for Onboarding (`agyis onboard`).

Reuses `harness.ux.widgets` asset loading and HTML-safe JSON escaping to render the
compact monochrome `onboard_preflight.html` `<agent-embed>` card on Desktop surfaces
and a crisp plain-Unicode summary on CLI/headless terminals.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from harness.utils.state import atomic_write_text
from harness.ux.pills import is_desktop_surface, render_pill_strip
from harness.ux.widgets import (
    _clean_text,
    _coerce_int,
    _is_safe_link_uri,
    _safe_json_for_html_script,
    load_ux_asset,
)

ONBOARD_TEMPLATE_FILE = "onboard_preflight.html"


def _file_pill(path_str: str, label: str, *, desktop: bool) -> Tuple[str, str]:
    """Build a safe `(file_uri, markdown_pill)` pair for a workspace artifact path."""
    clean_label = _clean_text(label or path_str, 120).replace("[", "(").replace("]", ")")
    uri = ""
    if path_str:
        try:
            uri = Path(path_str).expanduser().resolve().as_uri()
        except (OSError, ValueError):
            uri = ""
    if uri and not _is_safe_link_uri(uri):
        uri = ""
    if desktop and uri:
        return uri, f"[{clean_label}]({uri})"
    return uri, f"{clean_label} (`{path_str}`)" if path_str else clean_label


def normalize_onboard_view_data(
    view_data: Mapping[str, Any],
    *,
    surface: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and normalize onboarding preflight/report input into the typed view schema."""
    if not isinstance(view_data, Mapping):
        raise TypeError("view_data must be a mapping")

    desktop = is_desktop_surface(surface)
    mode = _clean_text(view_data.get("mode") or "dry-run", 32).lower() or "dry-run"

    raw_goal = view_data.get("goal")
    if isinstance(raw_goal, Mapping):
        goal_title = _clean_text(raw_goal.get("title") or "Onboarding Preflight", 120)
        goal_line = _clean_text(raw_goal.get("line") or raw_goal.get("summary") or "", 180)
    else:
        goal_title = _clean_text(raw_goal or view_data.get("title") or "Onboarding Preflight", 120)
        goal_line = _clean_text(view_data.get("summary") or "", 180)

    raw_ws = view_data.get("workspace") if isinstance(view_data.get("workspace"), Mapping) else {}
    ws_obj = {
        "name": _clean_text(raw_ws.get("name") or "workspace", 80),
        "branch": _clean_text(raw_ws.get("branch"), 80),
        "stack": _clean_text(raw_ws.get("stack") or "auto", 80),
        "role": _clean_text(raw_ws.get("role") or "none", 48),
        "package_manager": _clean_text(raw_ws.get("package_manager"), 48),
    }

    raw_tgt = view_data.get("target") if isinstance(view_data.get("target"), Mapping) else {}
    target_obj = {
        "repo": _clean_text(raw_tgt.get("repo") or "origin", 120),
        "branch": _clean_text(raw_tgt.get("branch"), 80),
        "visibility": _clean_text(raw_tgt.get("visibility") or "private", 24).lower(),
        "visibility_badge": _clean_text(raw_tgt.get("visibility_badge") or "Private", 48),
        "skills_count": max(0, _coerce_int(raw_tgt.get("skills_count"), 0)),
        "caches_count": max(0, _coerce_int(raw_tgt.get("caches_count"), 0)),
        "project_action": _clean_text(raw_tgt.get("project_action"), 48),
    }

    raw_shield = view_data.get("shield") if isinstance(view_data.get("shield"), Mapping) else {}
    warnings = [
        _clean_text(w, 200)
        for w in (raw_shield.get("warnings") if isinstance(raw_shield.get("warnings"), list) else [])
        if _clean_text(w, 200)
    ]
    shield_obj = {
        "blocked": bool(raw_shield.get("blocked", False)),
        "error_code": _clean_text(raw_shield.get("error_code"), 48),
        "secrets_redacted": max(0, _coerce_int(raw_shield.get("secrets_redacted"), 0)),
        "paths_anonymized": max(0, _coerce_int(raw_shield.get("paths_anonymized"), 0)),
        "blocked_refs": max(0, _coerce_int(raw_shield.get("blocked_refs"), 0)),
        "warnings": warnings,
    }

    raw_checks = view_data.get("checks") if isinstance(view_data.get("checks"), list) else []
    checks: List[Dict[str, str]] = []
    for item in raw_checks:
        if isinstance(item, Mapping):
            lbl = _clean_text(item.get("label") or item.get("name"), 48)
            st = _clean_text(item.get("status") or "OK", 24).upper()
            if lbl:
                checks.append({"label": lbl, "status": st})

    raw_arts = view_data.get("artifacts") if isinstance(view_data.get("artifacts"), list) else []
    artifacts: List[Dict[str, str]] = []
    links: List[Dict[str, str]] = []
    for item in raw_arts:
        if not isinstance(item, Mapping):
            continue
        raw_path = _clean_text(item.get("path"), 240)
        label = _clean_text(item.get("label") or raw_path, 120)
        if not (label or raw_path):
            continue
        uri, md_pill = _file_pill(raw_path, label or raw_path, desktop=desktop)
        artifacts.append({
            "label": label or raw_path,
            "path": raw_path,
            "uri": uri,
            "markdown": md_pill,
        })
        if uri:
            links.append({"kind": "file", "label": label or raw_path, "uri": uri, "markdown": md_pill})

    return {
        "version": _clean_text(view_data.get("version") or "1.0", 16),
        "mode": mode,
        "goal": {"title": goal_title, "line": goal_line},
        "workspace": ws_obj,
        "target": target_obj,
        "shield": shield_obj,
        "checks": checks,
        "artifacts": artifacts,
        "links": links,
        "preview": str(view_data.get("preview") or "").strip()[:1400],
        "cli_command": _clean_text(view_data.get("cli_command") or "agyis onboard --dry-run", 240),
    }


def _build_onboard_report_widget_data(
    mode: str,
    ws_name: str,
    report: Mapping[str, Any],
    diagnostics: Optional[Mapping[str, Any]],
    cli_command: Optional[str],
) -> Dict[str, Any]:
    """Builds onboard widget view_data from an issue/diagnostic report."""
    artifacts: List[Dict[str, str]] = []
    checks: List[Dict[str, str]] = []
    warnings: List[str] = []

    diag = report.get("diagnostics") if isinstance(report.get("diagnostics"), Mapping) else (diagnostics or {})
    topo = diag.get("topology") if isinstance(diag.get("topology"), Mapping) else {}
    tm = diag.get("test_manifest") if isinstance(diag.get("test_manifest"), Mapping) else {}
    doc = diag.get("doctor_checks") if isinstance(diag.get("doctor_checks"), Mapping) else {}
    counters = report.get("counters") if isinstance(report.get("counters"), Mapping) else {}

    for key, lbl in (("engine_checks", "engines"), ("duplicate_skills", "skills"), ("hooks_health", "hooks")):
        item = doc.get(key) if isinstance(doc.get(key), Mapping) else {}
        st = str(item.get("status") or "OK")
        checks.append({"label": lbl, "status": st})
        if st in ("WARNING", "ERROR", "FAIL") and item.get("details"):
            warnings.append(f"{lbl}: {item['details']}")

    if report.get("blocked") and report.get("error"):
        warnings.insert(0, str(report["error"]))

    if tm.get("exists") and tm.get("path"):
        artifacts.append({"label": ".agyis/test_manifest.json", "path": str(tm["path"])})

    return {
        "mode": mode,
        "goal": {
            "title": str(report.get("issue_title") or "Onboarding Diagnostic Report"),
            "line": f"{ws_name} -> {report.get('target_repo', 'kuasha420/agyis-harness')} ({report.get('visibility_badge', 'Private -> OSS')})",
        },
        "workspace": {
            "name": ws_name,
            "branch": topo.get("current_branch") or "",
            "stack": str(tm.get("framework") or "auto"),
            "role": "report",
            "package_manager": str(tm.get("package_manager") or ""),
        },
        "target": {
            "repo": str(report.get("target_repo") or "kuasha420/agyis-harness"),
            "branch": str(topo.get("active_base_branch") or ""),
            "visibility": str(report.get("visibility") or "private"),
            "visibility_badge": str(report.get("visibility_badge") or "Private -> OSS"),
            "skills_count": 0,
            "caches_count": 0,
            "project_action": "issue-preview",
        },
        "shield": {
            "blocked": bool(report.get("blocked", False)),
            "error_code": report.get("error_code") or "",
            "secrets_redacted": int(counters.get("secrets_redacted") or 0),
            "paths_anonymized": int(counters.get("paths_anonymized") or 0),
            "blocked_refs": int(counters.get("blocked_refs") or 0),
            "warnings": warnings,
        },
        "checks": checks,
        "artifacts": artifacts,
        "preview": report.get("body") or report.get("mre") or "",
        "cli_command": cli_command or report.get("gh_command_str") or "agyis onboard --report",
    }


def _build_onboard_summary_widget_data(
    mode: str,
    ws_path: Path,
    ws_name: str,
    summary: Mapping[str, Any],
    cli_command: Optional[str],
) -> Dict[str, Any]:
    """Builds onboard widget view_data from an onboarding summary payload."""
    artifacts: List[Dict[str, str]] = []
    checks: List[Dict[str, str]] = []
    warnings: List[str] = []

    topo = summary.get("topology") if isinstance(summary.get("topology"), Mapping) else {}
    tm = summary.get("test_manifest") if isinstance(summary.get("test_manifest"), Mapping) else {}
    eng = summary.get("engine_check") if isinstance(summary.get("engine_check"), Mapping) else {}
    proj = summary.get("project_registry") if isinstance(summary.get("project_registry"), Mapping) else {}
    db_chk = summary.get("database_port_check") if isinstance(summary.get("database_port_check"), Mapping) else {}

    if eng:
        checks.append({"label": "engines", "status": str(eng.get("status") or "SKIPPED")})
        if eng.get("status") in ("WARNING", "ERROR") and eng.get("details"):
            warnings.append(f"engines: {eng['details']}")
    if db_chk:
        checks.append({"label": "db_port", "status": str(db_chk.get("status") or "OK")})
        if db_chk.get("status") == "WARNING" and db_chk.get("details"):
            warnings.append(f"db_port: {db_chk['details']}")
    if summary.get("untracked_warning"):
        warnings.append(str(summary["untracked_warning"]))

    if summary.get("safety_patch"):
        artifacts.append({"label": "pre_onboard_safety.patch", "path": str(summary["safety_patch"])})
    if tm and tm.get("path"):
        artifacts.append({"label": ".agyis/test_manifest.json", "path": str(tm["path"])})
    if (ws_path / "AGENTS.md").is_file():
        artifacts.append({"label": "AGENTS.md", "path": str(ws_path / "AGENTS.md")})

    skills_prov = summary.get("skills_provisioned") or []
    caches_purged = summary.get("caches_purged") or []
    target_branch = summary.get("planned_branch") or summary.get("created_branch") or topo.get("current_branch") or ""
    return {
        "mode": mode,
        "goal": {
            "title": "Onboarding Dry-Run Preflight" if summary.get("dry_run") else "Onboarding Summary",
            "line": f"stack={summary.get('stack', 'auto')} · role={summary.get('role') or 'none'} · skills={len(skills_prov)}",
        },
        "workspace": {
            "name": ws_name,
            "branch": topo.get("current_branch") or "",
            "stack": str(summary.get("stack") or "auto"),
            "role": str(summary.get("role") or "none"),
            "package_manager": str(tm.get("package_manager") or ""),
        },
        "target": {
            "repo": str(topo.get("pr_target_repo") or "origin"),
            "branch": str(target_branch),
            "visibility": "local",
            "visibility_badge": "Dry-Run" if summary.get("dry_run") else "Applied",
            "skills_count": len(skills_prov),
            "caches_count": len(caches_purged),
            "project_action": str(proj.get("action") or ""),
        },
        "shield": {
            "blocked": False,
            "error_code": "",
            "secrets_redacted": 0,
            "paths_anonymized": 0,
            "blocked_refs": 0,
            "warnings": warnings,
        },
        "checks": checks,
        "artifacts": artifacts,
        "preview": "",
        "cli_command": cli_command or f"agyis onboard {ws_path}",
    }


def build_onboard_widget_data(
    *,
    mode: str,
    workspace: Union[Path, str],
    onboard_summary: Optional[Mapping[str, Any]] = None,
    report: Optional[Mapping[str, Any]] = None,
    diagnostics: Optional[Mapping[str, Any]] = None,
    cli_command: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble typed widget view_data from `cmd_onboard`, `build_onboard_report`, or diagnostics."""
    ws_path = Path(workspace).expanduser().resolve()
    ws_name = ws_path.name or str(ws_path)
    if report is not None:
        return _build_onboard_report_widget_data(mode, ws_name, report, diagnostics, cli_command)
    return _build_onboard_summary_widget_data(mode, ws_path, ws_name, onboard_summary or {}, cli_command)


def render_onboard_cli_fallback(
    view_data: Mapping[str, Any],
    *,
    surface: Optional[str] = None,
) -> str:
    """Render a crisp plain-Unicode preflight summary for CLI/headless terminals."""
    payload = normalize_onboard_view_data(view_data, surface=surface)
    goal = payload["goal"]
    ws = payload["workspace"]
    tgt = payload["target"]
    shield = payload["shield"]

    ws_spec = ws["name"] + (f"@{ws['branch']}" if ws["branch"] else "")
    shield_label = f"BLOCKED ({shield['error_code'] or 'dirtyroom_leakage'})" if shield["blocked"] else (
        "WARN" if shield["warnings"] else "CLEAN"
    )
    lines = [
        f"── Onboard Preflight [{tgt['visibility_badge']}] ({payload['mode']}) ──",
        f"Goal:     {goal['title']}" + (f" — {goal['line']}" if goal["line"] else ""),
        f"Source:   {ws_spec} (stack: {ws['stack']}, role: {ws['role']})",
        f"Target:   {tgt['repo']}" + (f"@{tgt['branch']}" if tgt["branch"] else "") + f" · skills={tgt['skills_count']}",
        f"Shield:   {shield_label} · secrets={shield['secrets_redacted']} · paths={shield['paths_anonymized']} · blocked={shield['blocked_refs']}",
    ]
    if payload["checks"]:
        chk_txt = ", ".join(f"{c['label']}={c['status']}" for c in payload["checks"])
        lines.append(f"Checks:   {chk_txt}")
    for warn in shield["warnings"][:3]:
        lines.append(f"Warn:     {warn}")
    for art in payload["artifacts"][:4]:
        lines.append(f"Artifact: {art['markdown']}")
    lines.append(f"CLI:      {payload['cli_command']}")
    return "\n".join(lines)


def render_onboard_widget(
    view_data: Mapping[str, Any],
    artifact_dir: Optional[Union[Path, str]] = None,
    *,
    surface: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Render the Onboarding Preflight Generative UI widget and return:
    `{html, json_payload, fallback_markdown, embed_hint, pill_strip, is_desktop, suggested_filename}`.
    """
    payload = normalize_onboard_view_data(view_data, surface=surface)
    template = load_ux_asset(ONBOARD_TEMPLATE_FILE)
    safe_json = _safe_json_for_html_script(payload)
    html = template.replace("__ONBOARD_VIEW_DATA__", safe_json, 1)

    desktop = is_desktop_surface(surface)
    fallback_md = render_onboard_cli_fallback(payload, surface=surface)
    pill_strip = render_pill_strip(item.get("markdown", "") for item in payload.get("links", [])[:4])

    embed_hint = ""
    if desktop:
        if artifact_dir is not None and str(artifact_dir).strip():
            target_uri = (Path(artifact_dir).expanduser().resolve() / ONBOARD_TEMPLATE_FILE).as_uri()
        else:
            target_uri = f"file:///<artifact_dir>/{ONBOARD_TEMPLATE_FILE}"
        embed_hint = f'<agent-embed src="{target_uri}"></agent-embed>'

    return {
        "html": html,
        "json_payload": payload,
        "fallback_markdown": fallback_md,
        "embed_hint": embed_hint,
        "pill_strip": pill_strip,
        "is_desktop": desktop,
        "suggested_filename": ONBOARD_TEMPLATE_FILE,
    }


def emit_onboard_widget(
    view_data: Mapping[str, Any],
    *,
    surface: Optional[str] = None,
    artifact_dir: Optional[Union[Path, str]] = None,
    write_output: bool = True,
) -> Dict[str, Any]:
    """Render onboard widget, write HTML if `--artifact-dir` is given, and optionally print it."""
    raw_surf = str(surface or "auto").strip().lower()
    eff_surface = None if raw_surf == "auto" else raw_surf
    eff_art = Path(artifact_dir).expanduser().resolve() if artifact_dir is not None else None
    rendered = render_onboard_widget(view_data, artifact_dir=eff_art, surface=eff_surface)
    written_path: Optional[str] = None
    if eff_art is not None:
        eff_art.mkdir(parents=True, exist_ok=True)
        out_file = eff_art / rendered["suggested_filename"]
        atomic_write_text(out_file, rendered["html"])
        written_path = str(out_file)
    rendered["written_path"] = written_path
    if write_output:
        if rendered["is_desktop"]:
            print(rendered["embed_hint"])
            if rendered["pill_strip"]:
                print(rendered["pill_strip"])
            if written_path:
                print(f"Widget HTML: {written_path}")
        else:
            print(rendered["fallback_markdown"])
    return rendered


__all__ = [
    "ONBOARD_TEMPLATE_FILE",
    "build_onboard_widget_data",
    "emit_onboard_widget",
    "normalize_onboard_view_data",
    "render_onboard_cli_fallback",
    "render_onboard_widget",
]
