# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Generative UI Status Board Renderer & CLI Fallback for `agyis status --widget`.

Loads `harness/ux/assets/status_board.html` via `importlib.resources`, normalizes
live harness telemetry, token runway, hook blocks, active subagents, and living
artifacts into a validated JSON view model, escapes JSON safely against script
breakout, and emits `<agent-embed>` + `conversation://`/`file://` pills on Desktop
or crisp plain-Unicode summaries on CLI surfaces.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from harness.ux.pills import _validate_conversation_id, conversation_pill, is_desktop_surface
from harness.ux.widgets import (
    _clean_text,
    _coerce_int,
    _is_safe_link_uri,
    _safe_json_for_html_script,
    load_ux_asset,
)

_STATUS_TEMPLATE = "status_board.html"


def _coerce_float(value: Any, default: float = 0.0) -> float:
    """Safely converts numeric-like input to float without raising."""
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _subagent_field(item: Any, key: str, default: Any = None) -> Any:
    """Reads a field from either a Mapping or a SubagentContextStatus object."""
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def _normalize_subagent(raw: Any, *, desktop: bool) -> Dict[str, Any]:
    """Normalizes an active subagent entry and builds validated link metadata."""
    raw_id = _clean_text(
        _subagent_field(raw, "conversation_id") or _subagent_field(raw, "id"),
        128,
    )
    role = _clean_text(_subagent_field(raw, "role") or "self", 48) or "self"
    steps = max(0, _coerce_int(_subagent_field(raw, "step_count", _subagent_field(raw, "steps", 0)), 0))
    tokens = max(0, _coerce_int(_subagent_field(raw, "token_count", _subagent_field(raw, "tokens", 0)), 0))
    max_ctx = max(1, _coerce_int(_subagent_field(raw, "max_context_tokens", 512_000), 512_000))
    health_zone = _clean_text(_subagent_field(raw, "health_zone") or "HEALTHY", 24).upper()
    recommendation = _clean_text(_subagent_field(raw, "recommendation") or "REUSE", 24).upper()
    latency_ms = max(0.0, _coerce_float(_subagent_field(raw, "latency_ms", 0.0), 0.0))

    safe_cid = ""
    short_id = ""
    cli_command = ""
    pill = role
    if raw_id:
        try:
            safe_cid = _validate_conversation_id(raw_id)
            short_id = safe_cid[:12] if len(safe_cid) > 12 else safe_cid
            cli_command = f"agy --conversation {safe_cid}"
            pill = conversation_pill(safe_cid, f"{role} ({short_id})", surface="desktop" if desktop else "cli")
        except ValueError:
            safe_cid = ""

    return {
        "id": safe_cid,
        "short_id": short_id,
        "role": role,
        "steps": steps,
        "tokens": tokens,
        "max_context_tokens": max_ctx,
        "health_zone": health_zone,
        "recommendation": recommendation,
        "latency_ms": round(latency_ms, 1),
        "cli_command": cli_command,
        "pill": pill,
    }


def _safe_file_uri(raw_path: str, raw_uri: str = "") -> str:
    """Builds or validates a safe `file://` URI for an artifact entry."""
    if raw_uri and _is_safe_link_uri(raw_uri):
        return raw_uri
    if not raw_path or ".." in raw_path.split("/") or ".." in raw_path.split("\\"):
        return ""
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        uri = candidate.resolve().as_uri()
        return uri if _is_safe_link_uri(uri) else ""
    return ""


def _normalize_artifacts(raw_artifacts: Any, *, desktop: bool) -> List[Dict[str, str]]:
    """Normalizes living artifact references into validated `file://` pills."""
    if not isinstance(raw_artifacts, list):
        return []
    artifacts: List[Dict[str, str]] = []
    for item in raw_artifacts:
        if not isinstance(item, Mapping):
            continue
        raw_path = _clean_text(item.get("path"), 240)
        label = _clean_text(item.get("label") or Path(raw_path).name or raw_path, 120)
        kind = _clean_text(item.get("kind") or "artifact", 32) or "artifact"
        raw_uri = _clean_text(item.get("uri"), 256)
        uri = _safe_file_uri(raw_path, raw_uri)
        if not label and not raw_path:
            continue
        if desktop and uri:
            markdown = f"[{label}]({uri})"
        elif raw_path:
            markdown = f"{label} (`{raw_path}`)"
        else:
            markdown = label
        artifacts.append({
            "label": label,
            "path": raw_path,
            "kind": kind,
            "uri": uri,
            "markdown": markdown,
        })
    return artifacts


def normalize_status_view_data(
    view_data: Mapping[str, Any],
    *,
    surface: Optional[str] = None,
) -> Dict[str, Any]:
    """Validates and normalizes `agyis status` telemetry into the status board view schema."""
    if not isinstance(view_data, Mapping):
        raise TypeError("view_data must be a mapping")

    desktop = is_desktop_surface(surface)
    tm_raw = view_data.get("token_metrics") if isinstance(view_data.get("token_metrics"), Mapping) else {}
    active_tokens = max(0, _coerce_int(tm_raw.get("active_tokens", view_data.get("tokens", 0)), 0))
    max_ctx = max(1, _coerce_int(tm_raw.get("max_context_tokens", view_data.get("max_context_tokens", 512_000)), 512_000))
    amber_t = max(1, _coerce_int(tm_raw.get("amber_threshold", 360_000), 360_000))
    red_t = max(amber_t, _coerce_int(tm_raw.get("red_threshold", 460_000), 460_000))
    comp_t = max(red_t, _coerce_int(tm_raw.get("compaction_threshold", red_t), red_t))
    burn_rate = max(0.0, _coerce_float(tm_raw.get("burn_rate_tokens_per_min", 0.0), 0.0))
    raw_eta = tm_raw.get("mins_to_compaction")
    mins_to_comp = None if raw_eta is None else max(0.0, _coerce_float(raw_eta, 0.0))
    vel_tier = _clean_text(tm_raw.get("velocity_tier") or "SAFE", 24).upper()

    raw_cid = _clean_text(tm_raw.get("conversation_id"), 128)
    safe_cid = ""
    if raw_cid:
        try:
            safe_cid = _validate_conversation_id(raw_cid)
        except ValueError:
            safe_cid = ""

    pct = round(min(100.0, (active_tokens / float(max_ctx)) * 100.0), 1)
    if active_tokens >= red_t:
        zone = "RED_ALERT"
    elif active_tokens >= amber_t:
        zone = "AMBER"
    else:
        zone = "HEALTHY"

    token_metrics = {
        "active_tokens": active_tokens,
        "max_context_tokens": max_ctx,
        "amber_threshold": amber_t,
        "red_threshold": red_t,
        "compaction_threshold": comp_t,
        "burn_rate_tokens_per_min": round(burn_rate, 1),
        "mins_to_compaction": round(mins_to_comp, 1) if mins_to_comp is not None else None,
        "velocity_tier": vel_tier,
        "conversation_id": safe_cid,
        "pct": pct,
        "zone": zone,
    }

    sync_raw = view_data.get("telemetry_sync") if isinstance(view_data.get("telemetry_sync"), Mapping) else {}
    telemetry_sync = {
        "status": _clean_text(sync_raw.get("status") or "not_initialized", 32),
        "db_present": bool(sync_raw.get("db_present", False)),
        "sessions_count": max(0, _coerce_int(sync_raw.get("sessions_count"), 0)),
        "steps_count": max(0, _coerce_int(sync_raw.get("steps_count"), 0)),
        "tool_calls_count": max(0, _coerce_int(sync_raw.get("tool_calls_count"), 0)),
        "unsynced_local": max(0, _coerce_int(sync_raw.get("unsynced_local"), 0)),
        "stale_local": max(0, _coerce_int(sync_raw.get("stale_local"), 0)),
        "total_transcripts": max(0, _coerce_int(sync_raw.get("total_transcripts"), 0)),
        "consecutive_failures": max(0, _coerce_int(sync_raw.get("consecutive_failures"), 0)),
        "last_harvest_at": _clean_text(sync_raw.get("last_harvest_at"), 64),
        "last_error": _clean_text(sync_raw.get("last_error"), 120),
    }

    raw_hooks = view_data.get("active_hooks") if isinstance(view_data.get("active_hooks"), list) else []
    active_hooks = [_clean_text(h, 64) for h in raw_hooks if _clean_text(h, 64)]

    raw_blocks = view_data.get("hook_blocks") if isinstance(view_data.get("hook_blocks"), list) else []
    hook_blocks: List[Dict[str, Any]] = []
    for blk in raw_blocks:
        if not isinstance(blk, Mapping):
            continue
        events = [_clean_text(e, 32) for e in (blk.get("events") or []) if _clean_text(e, 32)]
        checks = [_clean_text(c, 64) for c in (blk.get("checks") or []) if _clean_text(c, 64)]
        hook_blocks.append({
            "name": _clean_text(blk.get("name") or "hook-block", 80),
            "events": events,
            "checks": checks,
            "description": _clean_text(blk.get("description"), 180),
        })

    raw_subs = view_data.get("active_subagents") if isinstance(view_data.get("active_subagents"), list) else []
    active_subagents = [_normalize_subagent(item, desktop=desktop) for item in raw_subs]

    hb_raw = view_data.get("heartbeat") if isinstance(view_data.get("heartbeat"), Mapping) else None
    heartbeat: Optional[Dict[str, Any]] = None
    if hb_raw is not None:
        heartbeat = {
            "stage": _clean_text(hb_raw.get("stage"), 48),
            "task_id": _clean_text(hb_raw.get("task_id"), 80),
            "step_count": max(0, _coerce_int(hb_raw.get("step_count"), 0)),
            "elapsed_s": max(0.0, _coerce_float(hb_raw.get("elapsed_s"), 0.0)),
            "last_action": _clean_text(hb_raw.get("last_action"), 120),
            "status": _clean_text(hb_raw.get("status"), 32),
            "heartbeat_age_s": max(0.0, _coerce_float(hb_raw.get("heartbeat_age_s"), 0.0)),
            "is_stale": bool(hb_raw.get("is_stale", False)),
        }

    artifacts = _normalize_artifacts(view_data.get("artifacts"), desktop=desktop)

    links: List[Dict[str, str]] = []
    seen_uris = set()
    for sub in active_subagents:
        cid = sub["id"]
        if not cid:
            continue
        uri = f"conversation://{cid}"
        if uri in seen_uris:
            continue
        seen_uris.add(uri)
        links.append({
            "kind": "conversation",
            "id": cid,
            "label": f"{sub['role']} ({sub['short_id']})",
            "uri": uri,
            "markdown": sub["pill"],
            "cli_command": sub["cli_command"],
        })
    if safe_cid:
        uri = f"conversation://{safe_cid}"
        if uri not in seen_uris:
            seen_uris.add(uri)
            short = safe_cid[:12] if len(safe_cid) > 12 else safe_cid
            links.append({
                "kind": "conversation",
                "id": safe_cid,
                "label": f"Session {short}",
                "uri": uri,
                "markdown": conversation_pill(safe_cid, f"Session {short}", surface="desktop" if desktop else "cli"),
                "cli_command": f"agy --conversation {safe_cid}",
            })
    for art in artifacts:
        if art["uri"] and art["uri"] not in seen_uris:
            seen_uris.add(art["uri"])
            links.append({
                "kind": "artifact",
                "id": art["label"],
                "label": art["label"],
                "uri": art["uri"],
                "markdown": art["markdown"],
                "cli_command": art["path"],
            })

    return {
        "schema_version": _clean_text(view_data.get("schema_version") or "1.0", 16),
        "version": _clean_text(view_data.get("version") or "0.0.0", 32),
        "repository_root": _clean_text(view_data.get("repository_root"), 240),
        "platform": _clean_text(view_data.get("platform"), 80),
        "hermetic_python": _clean_text(view_data.get("hermetic_python"), 240),
        "skills_count": max(0, _coerce_int(view_data.get("skills_count"), 0)),
        "subagents_count": max(0, _coerce_int(view_data.get("subagents_count"), 0)),
        "custom_agent_files_count": max(0, _coerce_int(view_data.get("custom_agent_files_count"), 0)),
        "roles_dispatch_mode": _clean_text(view_data.get("roles_dispatch_mode") or "builtin-role-pinned", 32),
        "telemetry_sync": telemetry_sync,
        "active_hooks": active_hooks,
        "hook_blocks": hook_blocks,
        "token_metrics": token_metrics,
        "active_subagents_count": max(len(active_subagents), _coerce_int(view_data.get("active_subagents_count"), 0)),
        "active_subagents": active_subagents,
        "heartbeat": heartbeat,
        "artifacts": artifacts,
        "links": links,
    }


def render_status_cli_fallback(
    view_data: Mapping[str, Any],
    *,
    surface: Optional[str] = None,
) -> str:
    """Renders a crisp plain-Unicode/Markdown status summary for terminal and Desktop surfaces."""
    payload = normalize_status_view_data(view_data, surface=surface)
    desktop = is_desktop_surface(surface)
    tm = payload["token_metrics"]
    sync = payload["telemetry_sync"]
    lines: List[str] = [f"── Agyis Harness Status (v{payload['version']}) ──"]

    cid = tm["conversation_id"]
    if cid:
        sess_ref = conversation_pill(cid, cid[:12], surface="desktop" if desktop else "cli")
    else:
        sess_ref = "none"
    burn = tm["burn_rate_tokens_per_min"]
    burn_txt = f" · +{int(round(burn)):,} tok/min" if burn > 0 else ""
    lines.append(
        f"Runway:    {tm['active_tokens']:,} / {tm['max_context_tokens']:,} "
        f"({tm['pct']:.1f}%) [{tm['zone']} | {tm['velocity_tier']}]{burn_txt} · {sess_ref}"
    )
    lines.append(
        f"Runtime:   {payload['platform']} · {payload['skills_count']} skills · "
        f"{payload['subagents_count']} playbooks ({payload['roles_dispatch_mode']})"
    )
    lines.append(
        f"Telemetry: state={sync['status']} · {sync['sessions_count']:,} sessions · "
        f"{sync['steps_count']:,} steps · lag={sync['unsynced_local']}/{sync['stale_local']}"
    )
    lines.append(
        f"Hooks:     {len(payload['hook_blocks'])} blocks / {len(payload['active_hooks'])} checks"
    )

    subs = payload["active_subagents"]
    if subs:
        lines.append(f"Active Subagents ({len(subs)}):")
        for sub in subs:
            nav = sub["pill"] if (desktop and sub["id"]) else (
                f"{sub['role']} · `{sub['cli_command']}`" if sub["cli_command"] else sub["role"]
            )
            lines.append(
                f"  ● [{sub['health_zone']}] {nav} · {sub['steps']} steps · "
                f"{sub['tokens']:,} tok · {sub['recommendation']}"
            )
    else:
        lines.append("Active Subagents: (none discovered)")

    if payload["artifacts"]:
        lines.append("Artifacts:")
        for art in payload["artifacts"][:4]:
            lines.append(f"  • {art['markdown']}")

    return "\n".join(lines)


def render_status_widget(
    view_data: Mapping[str, Any],
    artifact_dir: Optional[Union[Path, str]] = None,
    *,
    surface: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Renders the Generative UI Status Board widget (`status_board.html`) and returns
    `{html, json_payload, fallback_markdown, embed_hint, is_desktop, suggested_filename}`.
    """
    payload = normalize_status_view_data(view_data, surface=surface)
    template = load_ux_asset(_STATUS_TEMPLATE)
    safe_json = _safe_json_for_html_script(payload)
    html = template.replace("__STATUS_VIEW_DATA__", safe_json, 1)

    desktop = is_desktop_surface(surface)
    fallback_md = render_status_cli_fallback(payload, surface=surface)

    embed_hint = ""
    if desktop:
        if artifact_dir is not None and str(artifact_dir).strip():
            target_uri = (Path(artifact_dir).expanduser().resolve() / _STATUS_TEMPLATE).as_uri()
        else:
            target_uri = f"file:///<artifact_dir>/{_STATUS_TEMPLATE}"
        embed_hint = f'<agent-embed src="{target_uri}"></agent-embed>'

    return {
        "html": html,
        "json_payload": payload,
        "fallback_markdown": fallback_md,
        "embed_hint": embed_hint,
        "is_desktop": desktop,
        "suggested_filename": _STATUS_TEMPLATE,
    }


__all__ = [
    "normalize_status_view_data",
    "render_status_cli_fallback",
    "render_status_widget",
]
