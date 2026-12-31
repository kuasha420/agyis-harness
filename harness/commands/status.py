# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
High-level system and harness status CLI command (ADR-014).
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time
from typing import Any, Dict, List, Optional

import harness
from harness.commands.subagents import format_subagents_table
from harness.runtime import doctor
from harness.trajectory.health import resolve_display_velocity_tier
from harness.utils import theme
from harness.watchtower.metrics import compute_3p_cache_ttl, estimate_fork_cold_prefill

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB: Optional[Path] = None
_logger = logging.getLogger(__name__)

_HOOK_DESCRIPTIONS: Dict[str, str] = {
    "pre-tool-use": "composite PreToolUse dispatch (command-safety, anti-drift, anti-loop, verification-fence, token-proximity)",
    "post-tool-use": "composite PostToolUse dispatch (compactor, post-verification-fence)",
    "command-safety": "CPython 3.12, pager, grep/diff sanitization",
    "anti-loop": "repetitive tool call & polling breaker",
    "compactor": "deterministic 2KB command / 32KB file compaction",
    "verification-fence": "unverified code/spec edit completion guard",
    "post-verification-fence": "verification command pass/fail state updater",
    "anti-drift": "plan boundary, flight-director & auditor write guard",
    "token-proximity": "proactive token horizon urgency monitor",
    "pre-invocation": "PreInvocation compaction & role-pinning advisory + SessionStart crosstalk baton boot",
}


def _extract_hook_check_name(cmd: str, event_name: str, block_name: str) -> str:
    """Extracts canonical hook check slug from a hooks.json command entry."""
    try:
        tokens = shlex.split(cmd.strip())
    except ValueError:
        tokens = cmd.strip().split()
    for i, tok in enumerate(tokens):
        if tok in ("harness.hooks.runner", "runner") and i + 1 < len(tokens):
            return tokens[i + 1]
        if tok == "hook" and i > 0 and "cli" in tokens[i - 1] and i + 1 < len(tokens):
            return tokens[i + 1]
    for i, tok in enumerate(tokens):
        if tok == "-m" and i + 1 < len(tokens):
            return tokens[i + 1].rsplit(".", 1)[-1].replace("_", "-")
    if tokens:
        last = tokens[-1]
        return Path(last).stem.replace("_", "-") if last.endswith(".py") else last
    slug = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", event_name).lower()
    return slug or block_name


def _load_live_hooks_summary(hooks_path: Optional[Path] = None) -> tuple[List[str], List[Dict[str, Any]]]:
    """Reads live lifecycle hooks dynamically from harness/hooks/hooks.json (PSL-INV-007)."""
    if hooks_path is not None:
        candidates = [Path(hooks_path)]
    else:
        candidates = [
            Path(__file__).resolve().parent.parent / "hooks" / "hooks.json",
            REPO_ROOT / "hooks.json",
        ]
    hooks_file = next((p for p in candidates if p.is_file()), None)
    if hooks_file is None:
        return [], []

    try:
        raw = json.loads(hooks_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _logger.debug("Failed to parse hooks.json at %s: %s", hooks_file, exc)
        return [], []

    if not isinstance(raw, dict):
        return [], []

    checks: List[str] = []
    blocks: List[Dict[str, Any]] = []
    seen_checks: set[str] = set()

    for block_name, events_map in raw.items():
        if not isinstance(events_map, dict):
            continue
        block_events: List[str] = []
        block_checks: List[str] = []
        for event_name, entries in events_map.items():
            if not isinstance(entries, list):
                continue
            block_events.append(str(event_name))
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                nested = entry.get("hooks")
                hook_defs = (
                    nested
                    if isinstance(nested, list)
                    else ([entry] if ("command" in entry or "type" in entry) else [])
                )
                for hook_def in hook_defs:
                    if not isinstance(hook_def, dict):
                        continue
                    cmd = str(hook_def.get("command", "")).strip()
                    if not cmd:
                        continue
                    check_name = _extract_hook_check_name(cmd, str(event_name), str(block_name))
                    if check_name not in block_checks:
                        block_checks.append(check_name)
                    if check_name not in seen_checks:
                        seen_checks.add(check_name)
                        checks.append(check_name)
        blocks.append({
            "name": str(block_name),
            "events": block_events,
            "checks": block_checks,
        })
    return checks, blocks


def _discover_status_artifacts(workspace_dir: Optional[Path] = None) -> List[Dict[str, str]]:
    """Discovers existing living continuity artifacts inside workspace `.agents/artifacts`."""
    ws = Path(workspace_dir).expanduser().resolve() if workspace_dir else REPO_ROOT
    art_dir = ws / ".agents" / "artifacts"
    candidates = (
        ("Compaction Checkpoint", "checkpoint", art_dir / "compaction_checkpoint_latest.md"),
        ("Parked State Ledger", "parked", art_dir / "PARKED_STATE.md"),
        ("Pause Gate", "gate", art_dir / "pause_gate.json"),
    )
    found: List[Dict[str, str]] = []
    for label, kind, path in candidates:
        if path.is_file():
            found.append({"label": label, "path": str(path), "kind": kind})
    return found


def _resolve_session_cache_context(conv_id: Optional[str], db_dir: Path) -> tuple[str, Optional[float]]:
    """Read active session model ID and latest step epoch timestamp strictly read-only."""
    norm_cid = str(conv_id or "").strip()
    if not norm_cid:
        return "", None
    db_path = db_dir / f"{norm_cid}.db"
    model_name = ""
    last_epoch_s: Optional[float] = None
    try:
        from harness.trajectory.sqlite_reader import read_db_trajectory_state

        metrics = read_db_trajectory_state(norm_cid, db_dir=db_dir)
        model_name = str(metrics.model_name or "").strip()
    except (OSError, ValueError, RuntimeError):
        model_name = ""
    if db_path.is_file():
        try:
            import sqlite3
            from harness.trajectory.protobuf import extract_timestamp_from_protobuf
            from harness.utils.sqlite import open_readonly_sqlite

            conn = open_readonly_sqlite(db_path, timeout=0.25)
            try:
                rows = conn.execute(
                    "SELECT metadata FROM steps WHERE metadata IS NOT NULL ORDER BY rowid DESC LIMIT 3"
                ).fetchall()
                for (meta,) in rows:
                    if isinstance(meta, (bytes, bytearray, memoryview)):
                        ts = extract_timestamp_from_protobuf(bytes(meta))
                        if ts is not None:
                            last_epoch_s = float(ts)
                            break
            finally:
                conn.close()
        except (OSError, sqlite3.Error, ValueError):
            last_epoch_s = None
        if last_epoch_s is None:
            try:
                last_epoch_s = float(db_path.stat().st_mtime)
            except OSError:
                last_epoch_s = None
    return model_name, last_epoch_s


def _collect_status_report(args: argparse.Namespace) -> tuple[Dict[str, Any], List[Any]]:
    """Collects live harness status metrics and active subagent objects."""
    herm_py = doctor.find_hermetic_uv_python()
    from harness.skills import list_skills
    from harness.subagents import list_active_subagent_statuses, list_agent_specs, list_role_playbooks

    skills = list_skills()
    agents = list_agent_specs()
    playbooks = list_role_playbooks()
    active_subagents = list_active_subagent_statuses()

    from harness.telemetry.config import resolve_db_path
    from harness.telemetry.sync.daemon import compute_telemetry_lag, read_sync_status

    db_target = DEFAULT_DB if (DEFAULT_DB is not None and DEFAULT_DB.exists()) else resolve_db_path(must_exist=False)
    sync_payload: Dict[str, Any] = {
        "status": "not_initialized",
        "db_present": db_target.exists(),
    }
    if db_target.exists():
        import sqlite3
        from harness.telemetry.db import get_db_connection

        sync_payload["db_path"] = str(db_target)
        try:
            conn = get_db_connection(db_target)
            try:
                c = conn.cursor()
                c.execute("SELECT COUNT(*), MAX(end_time) FROM sessions")
                sess_row = c.fetchone()
                sess_cnt, last_end = (sess_row[0], sess_row[1]) if sess_row else (0, None)
                c.execute("SELECT COUNT(*) FROM steps")
                step_cnt = c.fetchone()[0]
                try:
                    c.execute("SELECT COUNT(*) FROM tool_calls")
                    tc_cnt = c.fetchone()[0]
                except sqlite3.Error:
                    tc_cnt = 0
            finally:
                conn.close()
            sync_payload["sessions_count"] = sess_cnt
            sync_payload["steps_count"] = step_cnt
            sync_payload["tool_calls_count"] = tc_cnt
            sync_payload["last_session_end"] = str(last_end) if last_end else None
        except (sqlite3.Error, OSError):
            pass

    try:
        sync_st = read_sync_status()
        lag = compute_telemetry_lag(db_path=db_target)
        sync_payload["status"] = sync_st.get("status", "idle")
        sync_payload["last_harvest_at"] = str(sync_st.get("last_harvest_at")) if sync_st.get("last_harvest_at") else None
        sync_payload["consecutive_failures"] = sync_st.get("consecutive_failures", 0)
        sync_payload["unsynced_local"] = lag.get("unsynced_local", 0)
        sync_payload["stale_local"] = lag.get("stale_local", 0)
        sync_payload["total_transcripts"] = lag.get("total_transcripts", 0)
        sync_payload["last_error"] = sync_st.get("last_error")
    except (OSError, ValueError, RuntimeError) as exc:
        _logger.debug("Telemetry sync lag status unavailable: %s", exc)

    import os
    from harness.hooks.token_proximity_guard import (
        AMBER_THRESHOLD,
        COMPACTION_THRESHOLD,
        CONTEXT_WINDOW_TOKENS,
        RED_THRESHOLD,
        get_active_conversation_context_window,
        get_active_conversation_token_velocity,
        get_active_conversation_tokens,
        get_conversations_dir,
    )
    from harness.utils.context import get_active_conversation_id

    conv_id = get_active_conversation_id(check_presence=True) or os.environ.get("CONVERSATION_ID")
    if not conv_id:
        conv_dir = get_conversations_dir()
        if conv_dir.is_dir():
            dbs = sorted(
                [f for f in conv_dir.glob("*.db") if not f.name.endswith(".tmp")],
                key=lambda f: f.stat().st_mtime,
                reverse=True,
            )
            if dbs:
                conv_id = dbs[0].stem

    ctx_win = get_active_conversation_context_window(conv_id) if conv_id else {
        "tokens": 0,
        "max_context_tokens": CONTEXT_WINDOW_TOKENS,
        "amber_threshold": AMBER_THRESHOLD,
        "red_threshold": RED_THRESHOLD,
        "compaction_threshold": COMPACTION_THRESHOLD,
    }
    max_ctx = int(ctx_win.get("max_context_tokens") or CONTEXT_WINDOW_TOKENS)
    amber_t = int(ctx_win.get("amber_threshold") or AMBER_THRESHOLD)
    red_t = int(ctx_win.get("red_threshold") or RED_THRESHOLD)
    comp_t = int(ctx_win.get("compaction_threshold") or COMPACTION_THRESHOLD)

    vel = get_active_conversation_token_velocity(conv_id) if conv_id else {}
    tokens = vel.get("tokens", 0) or ctx_win.get("tokens", 0)
    if tokens <= 0 and conv_id:
        tokens = get_active_conversation_tokens(conv_id)
    burn_rate = vel.get("burn_rate_tokens_per_min", 0.0)
    mins_to_comp = (
        vel.get("mins_to_compaction")
        if vel.get("mins_to_compaction") is not None
        else vel.get("mins_to_50k")
    )
    raw_vel_tier = vel.get("velocity_tier", "SAFE")
    vel_tier = resolve_display_velocity_tier(tokens, max_ctx, raw_vel_tier, mins_to_comp)

    token_metrics = {
        "active_tokens": tokens,
        "max_context_tokens": max_ctx,
        "amber_threshold": amber_t,
        "red_threshold": red_t,
        "compaction_threshold": comp_t,
        "burn_rate_tokens_per_min": burn_rate,
        "mins_to_compaction": mins_to_comp,
        "velocity_tier": vel_tier,
        "conversation_id": conv_id,
    }

    try:
        from harness.trajectory.fleet_tokens import collect_cache_health_summary

        cache_health = collect_cache_health_summary(conv_id, db_dir=get_conversations_dir())
    except (OSError, ValueError, RuntimeError) as exc:
        _logger.debug("Cache-health summary unavailable: %s", exc)
        cache_health = None

    active_model, last_step_epoch_s = _resolve_session_cache_context(conv_id, get_conversations_dir())
    cache_ttl_3p = compute_3p_cache_ttl(active_model, last_step_epoch_s, time.time(), int(tokens or 0))
    fork_cold_prefill = estimate_fork_cold_prefill(active_model, int(tokens or 0)) if conv_id else None

    try:
        from harness.subagents.heartbeat import read_stage_heartbeat
        workspace_dir = getattr(args, "workspace_dir", None)
        heartbeat = read_stage_heartbeat(workspace_dir=workspace_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        _logger.debug("Stage heartbeat unavailable: %s", exc)
        heartbeat = None

    live_hook_checks, live_hook_blocks = _load_live_hooks_summary()

    from harness.delivery.upgrade_notifier import check_for_update_cached

    update_notice = check_for_update_cached()

    report = {
        "version": harness.__version__,
        "repository_root": str(REPO_ROOT),
        "platform": f"{sys.platform} (Python {sys.version.split()[0]})",
        "hermetic_python": str(herm_py) if herm_py else None,
        "skills_count": len(skills),
        "subagents_count": len(playbooks),
        "custom_agent_files_count": len(agents),
        "roles_dispatch_mode": "builtin-role-pinned",
        "telemetry_sync": sync_payload,
        "active_hooks": live_hook_checks,
        "hook_blocks": live_hook_blocks,
        "token_metrics": token_metrics,
        "cache_health": cache_health,
        "cache_ttl_3p": cache_ttl_3p,
        "fork_cold_prefill": fork_cold_prefill,
        "tokens": tokens,
        "max_context_tokens": max_ctx,
        "active_subagents_count": len(active_subagents),
        "heartbeat": heartbeat,
        "update_notice": update_notice,
    }
    return report, active_subagents


def _handle_status_widget(args: argparse.Namespace) -> int:
    """Renders `agyis status --widget` via `harness.ux.status_widget`."""
    from harness.utils.state import atomic_write_text
    from harness.ux import render_pill_strip, render_status_widget

    report, active_subagents = _collect_status_report(args)
    workspace_dir = getattr(args, "workspace_dir", None)
    ws = Path(workspace_dir).expanduser().resolve() if workspace_dir else REPO_ROOT

    enriched_blocks = [
        {
            **blk,
            "description": "; ".join(
                _HOOK_DESCRIPTIONS[c] for c in blk.get("checks", []) if c in _HOOK_DESCRIPTIONS
            ),
        }
        for blk in report.get("hook_blocks", [])
    ]
    artifacts = _discover_status_artifacts(workspace_dir=ws)

    artifact_dir_arg = getattr(args, "artifact_dir", None)
    write_flag = bool(getattr(args, "write", False))
    eff_artifact_dir: Optional[Path] = None
    if artifact_dir_arg is not None:
        eff_artifact_dir = Path(artifact_dir_arg).expanduser().resolve()
    elif write_flag:
        eff_artifact_dir = ws / ".agents" / "artifacts"

    if eff_artifact_dir is not None:
        out_path = eff_artifact_dir / "status_board.html"
        artifacts.append({"label": "Status Board", "path": str(out_path), "kind": "widget"})

    raw_surface = str(getattr(args, "surface", "auto") or "auto").strip().lower()
    eff_surface = None if raw_surface == "auto" else raw_surface

    widget_input = {
        **report,
        "hook_blocks": enriched_blocks,
        "active_subagents": active_subagents,
        "artifacts": artifacts,
    }
    rendered = render_status_widget(
        widget_input,
        artifact_dir=eff_artifact_dir,
        surface=eff_surface,
    )

    written_path: Optional[str] = None
    if eff_artifact_dir is not None:
        eff_artifact_dir.mkdir(parents=True, exist_ok=True)
        out_path = eff_artifact_dir / rendered["suggested_filename"]
        atomic_write_text(out_path, rendered["html"])
        written_path = str(out_path)

    if getattr(args, "json", False):
        out_payload = {
            "success": True,
            "status": "ok",
            "written_path": written_path,
            **rendered,
        }
        print(json.dumps(out_payload, indent=2))
        return 0

    if rendered["is_desktop"]:
        print(rendered["embed_hint"])
        links = rendered.get("json_payload", {}).get("links") or []
        strip = render_pill_strip(item.get("markdown", "") for item in links[:6])
        if strip:
            print(strip)
        if written_path:
            print(f"Widget HTML: {written_path}")
    else:
        print(rendered["fallback_markdown"])
    return 0


def _print_telemetry_summary(sync_payload: Dict[str, Any]) -> None:
    """Print Telemetry DB and Telemetry Sync header lines."""
    if sync_payload.get("db_present"):
        db_name = Path(str(sync_payload.get("db_path") or "telemetry.db")).name
        if "sessions_count" in sync_payload:
            sess_cnt = int(sync_payload.get("sessions_count") or 0)
            step_cnt = int(sync_payload.get("steps_count") or 0)
            tc_cnt = int(sync_payload.get("tool_calls_count") or 0)
            last_end = sync_payload.get("last_session_end")
            end_part = f", last={str(last_end)[:19]}" if last_end else ""
            print(
                f" {theme.pad_display('Telemetry DB:', 17)} {db_name} "
                f"({sess_cnt:,} sessions, {step_cnt:,} steps, {tc_cnt:,} tools{end_part})"
            )
        else:
            print(f" {theme.pad_display('Telemetry DB:', 17)} {db_name} (present)")
    else:
        print(f" {theme.pad_display('Telemetry DB:', 17)} Not initialized")

    lag_parts = []
    if sync_payload.get("status") and sync_payload.get("status") != "not_initialized":
        lag_parts.append(f"state={sync_payload['status']}")
    if sync_payload.get("last_harvest_at"):
        lag_parts.append(f"last_harvest={str(sync_payload['last_harvest_at'])[:19]}")
    if sync_payload.get("consecutive_failures"):
        lag_parts.append(f"failures={sync_payload['consecutive_failures']}")
    unsynced = int(sync_payload.get("unsynced_local") or 0)
    stale = int(sync_payload.get("stale_local") or 0)
    if unsynced or stale:
        lag_parts.append(f"lag={unsynced} unsynced / {stale} stale")
    elif sync_payload.get("total_transcripts"):
        lag_parts.append("lag=0 (up-to-date)")
    if sync_payload.get("last_error"):
        lag_parts.append(f"last_err={str(sync_payload['last_error'])[:60]}")
    if lag_parts:
        print(f" {theme.pad_display('Telemetry Sync:', 17)} {', '.join(lag_parts)}")


def _print_status_header(report: Dict[str, Any]) -> None:
    """Print status banner and aligned column-19 summary header rows."""
    print(theme.banner(f"Agyis Harness for Google Antigravity™ (v{report.get('version', harness.__version__)})"))
    print(f" {theme.pad_display('Repository Root:', 17)} {report.get('repository_root', REPO_ROOT)}")
    print(f" {theme.pad_display('Platform:', 17)} {report.get('platform', '')}")
    herm_py = report.get("hermetic_python")
    if herm_py:
        print(f" {theme.pad_display('Hermetic Python:', 17)} {herm_py} (Ready)")
    else:
        print(f" {theme.pad_display('Hermetic Python:', 17)} Not found in uv cache")
    print(f" {theme.pad_display('Modular Skills:', 17)} {report.get('skills_count', 0)} installed")
    print(
        f" {theme.pad_display('Subagents:', 17)} {report.get('subagents_count', 0)} role playbooks "
        f"(built-in role-pinned dispatch; {report.get('custom_agent_files_count', 0)} custom .md files)"
    )
    _print_telemetry_summary(report.get("telemetry_sync") or {})
    notice = report.get("update_notice")
    if isinstance(notice, dict) and notice.get("update_available"):
        latest = notice.get("latest_version")
        chan = notice.get("channel", "auto")
        print(f" {theme.pad_display('Update:', 17)} v{latest} available (channel={chan}; run 'agyis upgrade')")


def _print_hooks_section(live_hook_checks: List[str], live_hook_blocks: List[Dict[str, Any]]) -> None:
    """Print active lifecycle hooks section."""
    print(theme.rule())
    print(f" Active Lifecycle Hooks ({len(live_hook_blocks)} blocks / {len(live_hook_checks)} checks from hooks.json):")
    if live_hook_blocks:
        hook_check_w = max(
            43,
            max(
                (
                    theme.display_width(", ".join(blk["checks"]) or "/".join(blk["events"]) or blk["name"])
                    for blk in live_hook_blocks
                ),
                default=43,
            ),
        )
        for blk in live_hook_blocks:
            events_str = "/".join(blk["events"]) or "unknown"
            checks_str = ", ".join(blk["checks"]) or events_str or blk["name"]
            desc = "; ".join(_HOOK_DESCRIPTIONS[c] for c in blk["checks"] if c in _HOOK_DESCRIPTIONS)
            detail = f"{events_str}: {desc}" if desc else events_str
            print(f"   {theme.badge('PASS')} {theme.pad_display(checks_str, hook_check_w)} ({detail})")
    else:
        print(f"   {theme.badge('WARN', 'No hooks loaded from hooks.json')}")


def _print_cache_health_diagnostics(
    cache_health: Optional[Dict[str, Any]],
    *,
    cache_ttl_3p: Optional[Dict[str, Any]] = None,
    fork_cold_prefill: Optional[Dict[str, Any]] = None,
) -> None:
    """Print MCP eager-fallback warning, short_gap split, 3P 300s-TTL, and fork cold-prefill estimate."""
    if isinstance(cache_health, dict):
        if cache_health.get("mcp_eager_fallback_warning"):
            mx = int(cache_health.get("max_mcp_tool_tokens") or cache_health.get("mcp_tool_tokens") or 0)
            thr = int(cache_health.get("mcp_eager_fallback_threshold") or 5000)
            print(
                f"   {theme.badge('WARN')} MCP Eager Fallback: mcp_tool_tokens={mx:,} (>{thr:,}) "
                "— verify lazy MCP schema caching in mcp_config.json"
            )
        sg_total = int((cache_health.get("cold_causes") or {}).get("short_gap") or 0)
        if sg_total > 0:
            sg_bd = cache_health.get("short_gap_breakdown") or {}
            print(
                f"   {theme.badge('BRAND')} Cache Health: hit={float(cache_health.get('cache_hit_pct') or 0.0):.1f}% · "
                f"short_gap={sg_total} "
                f"(swarm_message={int(sg_bd.get('short_gap_swarm_message', 0))}, "
                f"hook={int(sg_bd.get('short_gap_hook', 0))}, "
                f"pure_tool={int(sg_bd.get('short_gap_pure_tool', 0))})"
            )
        est_cost = float(cache_health.get("estimated_cost_usd") or 0.0)
        if est_cost > 0.0:
            tier_pcts = cache_health.get("est_tier_5h_pct")
            pcts = tier_pcts if isinstance(tier_pcts, dict) and tier_pcts else (cache_health.get("est_paid_pro_5h_pct") or {})
            tier_key = str(pcts.get("tier") or "paid_pro")
            tier_tag = f" {tier_key}" if tier_key != "paid_pro" else ""
            ratio = cache_health.get("est_to_actual_ratio")
            ratio_part = f" · est/act={ratio:.2f}x" if isinstance(ratio, (int, float)) else ""
            flags = cache_health.get("flags") or []
            surcharge_part = " [CARBON_3X_SURCHARGE]" if "CARBON_3X_SURCHARGE" in flags else ""
            print(
                f"   {theme.badge('BRAND')} Quota Burn:   ${est_cost:.4f} "
                f"(gem={float(pcts.get('gemini', 0.0)):.2f}%{tier_tag} 5h, 3p={float(pcts.get('3p', 0.0)):.2f}%{tier_tag} 5h)"
                f"{ratio_part}{surcharge_part}"
            )
    if isinstance(cache_ttl_3p, dict) and cache_ttl_3p.get("active"):
        ttl_state = str(cache_ttl_3p.get("state") or "warm")
        ttl_badge = "FAIL" if ttl_state == "cold" else ("WARN" if ttl_state == "warning" else "PASS")
        print(
            f"   {theme.badge(ttl_badge)} 3P Cache TTL: {cache_ttl_3p.get('label', '')} "
            f"(model={cache_ttl_3p.get('model', 'claude')}, ctx={int(cache_ttl_3p.get('context_tokens') or 0):,} tok)"
        )
    if isinstance(fork_cold_prefill, dict) and int(fork_cold_prefill.get("context_tokens") or 0) > 0:
        print(
            f"   {theme.badge('BRAND')} Fork Cold Est: {fork_cold_prefill.get('label', '')} "
            "(0% KV cache inherited on fork)"
        )


def _print_attention_gauge(
    cache_health: Optional[Dict[str, Any]] = None,
    *,
    cache_ttl_3p: Optional[Dict[str, Any]] = None,
    fork_cold_prefill: Optional[Dict[str, Any]] = None,
) -> None:
    """Print cognitive attention horizon gauge and active session telemetry."""
    print(theme.rule())
    try:
        import os
        from harness.hooks.token_proximity_guard import (
            AMBER_THRESHOLD,
            COMPACTION_THRESHOLD,
            CONTEXT_WINDOW_TOKENS,
            MAX_SAFE_BURN_RATE_PER_MIN,
            RED_THRESHOLD,
            format_terminal_gauge,
            get_active_conversation_context_window,
            get_active_conversation_token_velocity,
            get_active_conversation_tokens,
            get_conversations_dir,
        )
        from harness.utils.context import detect_presence_conversation_id, get_active_conversation_id

        conv_id = get_active_conversation_id() or os.environ.get("CONVERSATION_ID")
        conv_source = "env" if conv_id else ""
        conv_dir = get_conversations_dir()
        if not conv_id:
            presence_cid = detect_presence_conversation_id()
            if presence_cid and (conv_dir / f"{presence_cid}.db").is_file():
                conv_id = presence_cid
                conv_source = "presence"
        if not conv_id and conv_dir.is_dir():
            dbs = sorted([f for f in conv_dir.glob("*.db") if not f.name.endswith(".tmp")], key=lambda f: f.stat().st_mtime, reverse=True)
            if dbs:
                conv_id = dbs[0].stem
                conv_source = "fallback: newest mtime"
        ctx_win = get_active_conversation_context_window(conv_id) if conv_id else {
            "tokens": 0,
            "max_context_tokens": CONTEXT_WINDOW_TOKENS,
            "amber_threshold": AMBER_THRESHOLD,
            "red_threshold": RED_THRESHOLD,
            "compaction_threshold": COMPACTION_THRESHOLD,
        }
        max_ctx = int(ctx_win.get("max_context_tokens") or CONTEXT_WINDOW_TOKENS)
        amber_t = int(ctx_win.get("amber_threshold") or AMBER_THRESHOLD)
        red_t = int(ctx_win.get("red_threshold") or RED_THRESHOLD)
        comp_t = int(ctx_win.get("compaction_threshold") or COMPACTION_THRESHOLD)
        win_label = f"{max_ctx // 1_000_000}M" if (max_ctx >= 1_000_000 and max_ctx % 1_000_000 == 0) else f"{int(round(max_ctx / 1000))}k"
        amber_k = int(round(amber_t / 1000))
        red_k = int(round(red_t / 1000))

        print(f" Cognitive Attention Horizon Gauge ({win_label} Model Context Window):")
        print(f"   {theme.badge('HEALTHY')} {theme.pad_display('Healthy Zone:', 13)} <{amber_k}k tokens (Nominal / High Attention Aperture)")
        print(f"   {theme.badge('AMBER')} {theme.pad_display('Amber Zone:', 13)} {amber_k}k–{red_k}k tokens (Attention Compaction Advised)")
        print(f"   {theme.badge('RED_ALERT')} {theme.pad_display('Red Alert:', 13)} >={red_k}k tokens (Compaction Imminent, {win_label} Context Window)")

        if conv_id:
            vel = get_active_conversation_token_velocity(conv_id)
            tokens = vel.get("tokens", 0) or ctx_win.get("tokens", 0)
            if tokens <= 0:
                tokens = get_active_conversation_tokens(conv_id)
            burn_rate = vel.get("burn_rate_tokens_per_min", 0.0)
            mins_to_comp = vel.get("mins_to_compaction") if vel.get("mins_to_compaction") is not None else vel.get("mins_to_50k")
            vel_tier = resolve_display_velocity_tier(tokens, max_ctx, vel.get("velocity_tier", "SAFE"), mins_to_comp)
            if tokens > 0 or burn_rate > 0:
                gauge = format_terminal_gauge(
                    tokens, threshold=max_ctx, burn_rate=burn_rate, mins_to_compaction=mins_to_comp,
                    velocity_tier=vel_tier if burn_rate >= MAX_SAFE_BURN_RATE_PER_MIN else None,
                    amber_threshold=amber_t, red_threshold=red_t, compaction_threshold=comp_t,
                )
                conv_label = f"{conv_id} | {conv_source}" if conv_source == "fallback: newest mtime" else conv_id
                print(f"   {theme.badge('BRAND')} Active Session ({conv_label}): {gauge}")
    except Exception:
        from harness.trajectory.health import AMBER_THRESHOLD, CONTEXT_WINDOW_TOKENS, RED_THRESHOLD

        win_k, amber_k, red_k = int(round(CONTEXT_WINDOW_TOKENS / 1000)), int(round(AMBER_THRESHOLD / 1000)), int(round(RED_THRESHOLD / 1000))
        print(f" Cognitive Attention Horizon Gauge ({win_k}k Default / 512k-1M Model-Scaled Context Window):")
        print(f"   {theme.badge('HEALTHY')} {theme.pad_display('Healthy Zone:', 13)} <{amber_k}k tokens (Nominal / High Attention Aperture)")
        print(f"   {theme.badge('AMBER')} {theme.pad_display('Amber Zone:', 13)} {amber_k}k–{red_k}k tokens (Attention Compaction Advised)")
        print(f"   {theme.badge('RED_ALERT')} {theme.pad_display('Red Alert:', 13)} >={red_k}k tokens (Compaction Imminent, {win_k}k Default Window)")
    _print_cache_health_diagnostics(
        cache_health,
        cache_ttl_3p=cache_ttl_3p,
        fork_cold_prefill=fork_cold_prefill,
    )


def _print_subagents_and_skills(
    playbooks: List[Any],
    skills: List[Any],
    active_subagents: List[Any],
    heartbeat: Optional[Dict[str, Any]],
) -> None:
    """Print specialist subagent playbooks, modular skills, and live active subagents."""
    print(theme.rule())
    print(" Specialist Subagents:")
    stage_w = max((theme.display_width(f"({pb.stage})") for pb in playbooks), default=26)
    for pb in playbooks:
        print(f"   {theme.badge('PASS')} {theme.pad_display(pb.role, 18)} {theme.pad_display(f'({pb.stage})', stage_w)} [TypeName={pb.default_typename}]")
    print(theme.rule())
    print(" Modular Skills:")
    for sk in skills:
        print(f"   {theme.badge('PASS')} {theme.pad_display(sk.name, 22)} - {sk.description[:42]}...")
    if active_subagents:
        print(theme.rule())
        print(f" Live Active Subagents ({len(active_subagents)} active):")
        for line in format_subagents_table(active_subagents, heartbeat=heartbeat).splitlines():
            print(f"   {line}")


def _print_active_stage_heartbeat(heartbeat: Optional[Dict[str, Any]]) -> None:
    """Print active subagent ladder stage heartbeat block when live."""
    if not (heartbeat and not heartbeat.get("is_stale", False) and heartbeat.get("status") in {"dispatched", "in_progress", "verifying"}):
        return
    print(theme.rule())
    print(" Active Subagent Ladder Stage:")
    stage_val = heartbeat.get("stage", "executioner")
    active_id = heartbeat.get("active_agent_id", "")
    subagent_role = heartbeat.get("subagent_role", "")
    stage_map = {
        "coordinator": "Stage 0: Coordinator",
        "executioner": "Stage 1: Implementation Builder",
        "hammer": "Stage 2: Independent Reviewer",
        "custodian": "Stage 3: Workspace Custodian",
        "auditor": "Stage 4: Victory Auditor",
    }
    if subagent_role and "Stage " in subagent_role:
        stage_display = f"{subagent_role} ({active_id})" if (active_id and active_id not in subagent_role) else subagent_role
    else:
        base_stage = stage_map.get(stage_val.lower(), f"Stage: {stage_val.title()}")
        stage_display = f"{base_stage} ({active_id})" if active_id else base_stage

    elapsed_s = float(heartbeat.get("elapsed_s", 0.0))
    elapsed_str = f"{elapsed_s:.1f}s ({int(elapsed_s // 60)}m {int(elapsed_s % 60)}s)" if elapsed_s >= 60 else f"{elapsed_s:.1f}s"
    status_name = heartbeat.get("status", "in_progress").upper()
    age_s = int(round(heartbeat.get("heartbeat_age_s", 0.0)))
    print(f"   Stage:         {stage_display}")
    print(f"   Task ID:       {heartbeat.get('task_id', 'N/A')}")
    print(f"   Step Count:    {heartbeat.get('step_count', 0)} steps")
    print(f"   Elapsed Time:  {elapsed_str}")
    print(f"   Last Action:   {heartbeat.get('last_action', 'N/A')}")
    print(f"   Status:        {theme.badge('ACTIVE')} {status_name} (Heartbeat {age_s}s ago)")
    print(theme.rule())


def cmd_status(args: argparse.Namespace) -> int:
    """Prints a high-level status summary of the Agyis Harness."""
    if getattr(args, "widget", False):
        return _handle_status_widget(args)

    report, active_subagents = _collect_status_report(args)
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
        return 0

    from harness.skills import list_skills
    from harness.subagents import list_role_playbooks

    _print_status_header(report)
    _print_hooks_section(report.get("active_hooks") or [], report.get("hook_blocks") or [])
    _print_attention_gauge(
        report.get("cache_health"),
        cache_ttl_3p=report.get("cache_ttl_3p"),
        fork_cold_prefill=report.get("fork_cold_prefill"),
    )
    _print_subagents_and_skills(
        list_role_playbooks(),
        list_skills(),
        active_subagents,
        report.get("heartbeat"),
    )
    _print_active_stage_heartbeat(report.get("heartbeat"))
    print(theme.rule("━"))
    return 0
