# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Watchtower v2 & Observatory MCP App Tool Definitions and Dispatchers.

Decomposed from `harness.gui.mcp_app` to keep the JSON-RPC stdio server
concise and modular while maintaining an acyclic import DAG (PSL-INV-008).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List
from urllib.parse import urlparse

from harness.crosstalk.autoheal import run_dispatch_cycle, update_policy
from harness.runtime.feature_flags import is_feature_enabled
from harness.gui.watchtower_data import (
    ALLOWED_RE_ARTIFACT_EXTS,
    load_fleet_and_dag_snapshot,
    load_mcp_pruning_telemetry,
    load_obligation_coverage,
    load_policy_and_automations,
    load_re_overlay_snapshot,
    mutate_re_overlay,
    parse_re_artifact_file,
    save_cockpit_prefs,
)
from harness.watchtower.engine import get_default_engine
from harness.watchtower.local_intel import generate_personalized_fleet_brief

MkToolFn = Callable[..., Dict[str, Any]]
ToolErrorFn = Callable[[str], Dict[str, Any]]


def build_watchtower_tool_definitions(
    app_meta: Dict[str, Any],
    vis_both: Dict[str, Any],
    mk_tool: MkToolFn,
) -> List[Dict[str, Any]]:
    """Return the watchtower_v2-gated Observatory, Watchtower, and Regent MCP tools."""
    tools = [
        mk_tool(
            "app_load_re_overlay",
            "Load read-only RE overlay v2 annotations, structs, unknowns, and working set.",
            {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100}, "query": {"type": "string"}},
            app_meta,
        ),
        mk_tool(
            "app_load_mcp_telemetry",
            "Load live MCP output pruning telemetry and empirical quota pricing refs.",
            {"cid": {"type": "string"}},
            app_meta,
        ),
        mk_tool(
            "app_load_observatory",
            "Load fleet/DAG, obligation coverage, or policy/automations observatory section.",
            {"section": {"type": "string", "enum": ["fleet", "obligations", "policy"]}, "cid": {"type": "string"}},
            app_meta,
            required=["section"],
        ),
        mk_tool(
            "app_re_overlay_mutate",
            "Persist an RE overlay annotation or unknown update into .dirtyroom/.",
            {
                "action": {"type": "string", "enum": ["upsert_annotation", "add_unknown", "resolve_unknown"]},
                "binary_name": {"type": "string"}, "va": {"type": "string"}, "symbol_name": {"type": "string"},
                "signature": {"type": "string"}, "summary": {"type": "string"}, "confidence": {"type": "string"},
                "question": {"type": "string"}, "unknown_id": {"type": "string"}, "resolution": {"type": "string"},
                "status": {"type": "string"}, "evidence_ref": {"type": "string"},
            },
            app_meta,
            required=["action"],
            read_only=False,
        ),
        mk_tool(
            "get_watchtower_state",
            "Load unified Watchtower v2 fleet state, 24h metrics, vibe/psychosis gauges, and sidecars.",
            {"refresh": {"type": "boolean", "default": False}},
            vis_both,
        ),
        mk_tool(
            "app_watchtower_autoheal",
            "Configure Watchtower auto-heal circuit breaker or run D6-guarded dispatch for health/env P0s.",
            {
                "action": {"type": "string", "enum": ["dry_run", "send", "arm", "disarm", "pause", "resume"]},
                "item_id": {"type": "string"},
            },
            app_meta,
            required=["action"],
            read_only=False,
        ),
        mk_tool(
            "run_watchtower_brief",
            "Generate and persist a $0-cost personalized Watchtower fleet brief via Local Gemma LiteRT, local OpenAI-compat LLM, opt-in Gemini API Free Tier Gemma 4, or heuristic fallback.",
            {
                "refresh": {"type": "boolean", "default": False},
                "backend": {"type": "string", "enum": ["auto", "litert", "local_openai", "gemini_api", "heuristic"], "default": "auto"},
                "model": {"type": "string"},
            },
            vis_both,
            read_only=False,
        ),
    ]
    if is_feature_enabled("regent_governor"):
        tools.append(
            mk_tool(
                "app_regent_control",
                "Apply explicit operator control (arm, disarm, pause, resume, retire) to a Regent watch.",
                {
                    "target_cid": {"type": "string"},
                    "action": {"type": "string", "enum": ["arm", "disarm", "pause", "resume", "retire"]},
                    "note": {"type": "string"},
                },
                app_meta,
                required=["target_cid", "action"],
                read_only=False,
            )
        )
    return tools


def _get_engine(server: Any) -> Any:
    return server._watchtower_engine or get_default_engine(
        brain_dir=server._effective_brain_dir(),
        state_dir=server.state_dir,
        workspace_root=server.workspace_root,
    )


def _handle_regent_control(
    server: Any,
    args: Dict[str, Any],
    *,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    target_cid = str(args.get("target_cid") or "").strip()
    action = str(args.get("action") or "").strip().lower()
    note = str(args.get("note") or "").strip()
    if not target_cid:
        return tool_error("target_cid must not be empty")
    if action not in ("arm", "disarm", "pause", "resume", "retire"):
        return tool_error(f"Invalid regent control action: {action!r}")
    from harness.regent.steer import set_regent_control
    from harness.watchtower.engine import _collect_regent_watches

    engine = _get_engine(server)
    eff_state_dir = getattr(engine, "_state_dir", None) or server.state_dir
    try:
        updated = set_regent_control(target_cid, action, note=note, state_dir=eff_state_dir)
    except (ValueError, OSError) as exc:
        return tool_error(str(exc))
    watches = _collect_regent_watches(eff_state_dir)
    return server._build_result(
        f"Regent control '{action}' applied to {target_cid}.",
        {
            "ok": True,
            "action": action,
            "target_cid": target_cid,
            "state": updated,
            "regent_watches": watches,
        },
    )


def _handle_autoheal(
    server: Any,
    args: Dict[str, Any],
    *,
    max_tool_result_bytes: int,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    action = str(args.get("action") or "").strip()
    if action not in ("dry_run", "send", "arm", "disarm", "pause", "resume"):
        return tool_error(f"Invalid autoheal action: {action!r}")
    raw_item_id = args.get("item_id")
    if raw_item_id is not None and not isinstance(raw_item_id, str):
        return tool_error(f"Invalid item_id: {raw_item_id!r}")
    item_id = raw_item_id.strip() if isinstance(raw_item_id, str) and raw_item_id.strip() else None

    engine = _get_engine(server)
    eff_state_dir = getattr(engine, "_state_dir", None) or server.state_dir
    if action in ("arm", "disarm", "pause", "resume"):
        policy = update_policy(
            arm=(action == "arm"),
            disarm=(action == "disarm"),
            pause=(action == "pause"),
            resume=(action == "resume"),
            state_dir=eff_state_dir,
        )
        wt_state = engine.get_bounded_mcp_state(force_slow=False, max_bytes=max_tool_result_bytes - 32768)
        return server._build_result(
            f"Watchtower auto-heal policy updated ({action}: armed={policy['armed']}, paused={policy['paused']}).",
            {"ok": True, "action": action, "policy": policy, "watchtower": wt_state},
        )

    report = run_dispatch_cycle(engine.get_state(force_slow=False), mode=action, state_dir=eff_state_dir, item_id=item_id)
    if report.get("ok") is False:
        return tool_error(str(report.get("error") or "Item is not eligible for D6 auto-heal."))
    wt_state = engine.get_bounded_mcp_state(force_slow=False, max_bytes=max_tool_result_bytes - 32768)
    proc_cnt = len(report.get("results") or ())
    res_cnt = len(report.get("resolved") or ())
    return server._build_result(
        f"Watchtower auto-heal {action} complete ({proc_cnt} processed, {res_cnt} resolved).",
        {"ok": True, "action": action, "item_id": item_id, "report": report, "watchtower": wt_state},
    )


def _fmt_tok_short(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _format_fleet_nodes_md(nodes: List[Dict[str, Any]], summary: Dict[str, Any], stale: bool, limit: int) -> List[str]:
    stale_note = " [stale]" if stale else ""
    lines = [f"- **Ring 3 Fleet**: {summary.get('reachable_nodes', 0)}/{summary.get('total_nodes', len(nodes))} reachable{stale_note}"]
    for n in nodes[:limit]:
        alias = str(n.get("alias") or "node")
        if not n.get("reachable"):
            lines.append(f"  - `{alias}` [OFFLINE] {str(n.get('error') or 'unreachable')[:60]}")
            continue
        bits: List[str] = []
        if n.get("cpu_cores"):
            bits.append(f"{n['cpu_cores']}c" + (f" load={n['cpu_load']}" if n.get("cpu_load") else ""))
        if n.get("ram_used_mb") is not None and n.get("ram_total_mb"):
            bits.append(f"RAM {n['ram_used_mb'] / 1024:.0f}/{n['ram_total_mb'] / 1024:.0f}G")
        gpu = str(n.get("gpu") or "none")
        if gpu.lower() != "none":
            bits.append(f"GPU:{gpu.split(',')[0][:24]}")
        if n.get("disk_root") and n["disk_root"] != "unknown":
            bits.append(f"Disk:{n['disk_root']}")
        bits.extend([f"rc:{n.get('remote_control_daemon', 'unknown')}", f"LS:{int(n.get('active_ls_count') or 0)}"])
        repos = [r for r in (n.get("git_repos") or ()) if isinstance(r, dict)]
        if repos:
            r0 = repos[0]
            dirty_tag = f"{r0.get('dirty_count', 0)} dirty" if r0.get("dirty") else "clean"
            bits.append(f"{r0.get('branch', '?')}@{r0.get('head', '')} ({dirty_tag})")
        lines.append(f"  - `{alias}` [ONLINE] " + " · ".join(bits))
    return lines


def _format_cloud_jobs_md(
    jobs: List[Dict[str, Any]],
    r4a_sessions: List[Dict[str, Any]],
    summary: Dict[str, Any],
    limit: int,
) -> List[str]:
    lines = [
        f"- **Ring 4 Cloud**: {summary.get('active_jobs', 0)} active / {summary.get('total_jobs', len(jobs))} jobs "
        f"(R4B={summary.get('ring4b_jobs', 0)}, R3={summary.get('ring3_jobs', 0)}, "
        f"R4A={len(r4a_sessions)} sessions, {_fmt_tok_short(int(summary.get('tokens_used_total') or 0))} tok)"
    ]
    for j in jobs[:limit]:
        used = int(j.get("tokens_used") or 0)
        budget = j.get("token_budget")
        tok_str = f"{_fmt_tok_short(used)}/{_fmt_tok_short(int(budget))} tok" if budget else f"{_fmt_tok_short(used)} tok"
        pr_str = f", {j['branch_or_pr']}" if j.get("branch_or_pr") else ""
        harv = j.get("harvest") if isinstance(j.get("harvest"), dict) else {}
        h_st = str(harv.get("status") or "none")
        g2_str = f", Gate2:{h_st.upper()}" if h_st != "none" else ""
        lines.append(
            f"  - `{j.get('job_id', '-')}` [{j.get('ring', '?')}] {j.get('status', '?')} -> "
            f"{str(j.get('target') or '')[:32]} ({tok_str}{pr_str}{g2_str})"
        )
    for sess in r4a_sessions[:2]:
        pr_s = f" · {sess['branch_or_pr']}" if sess.get("branch_or_pr") else ""
        lines.append(f"  - [ring4a] {str(sess.get('title') or 'Remote Agent')[:48]} ({sess.get('status', 'running')}{pr_s})")
    return lines


def _format_hive_summary_md(fc: Dict[str, Any], *, compact: bool = False) -> List[str]:
    """Render concise Fleet-of-Swarms (board.db + nested local sub-swarms) Markdown lines."""
    bs = fc.get("board_summary") if isinstance(fc.get("board_summary"), dict) else {}
    sw = fc.get("sub_swarms") if isinstance(fc.get("sub_swarms"), dict) else {}
    af, tf = int(bs.get("active_fleets") or 0), int(bs.get("total_fleets") or 0)
    wm, tm = int(bs.get("working_members") or 0), int(bs.get("total_members") or 0)
    asw, tsw, aswk = int(sw.get("active_subswarms") or 0), int(sw.get("total_subswarms") or 0), int(sw.get("active_subworkers") or 0)
    if not (bs.get("available") or sw.get("available") or af or tf or tsw):
        return []
    latest_title = str(bs.get("latest_fleet_title") or "").strip()
    title_note = f" | latest: {latest_title[:48]}" if latest_title else ""
    out = [
        f"- **Fleet-of-Swarms**: {af} active/{tf} fleets ({wm}/{tm} working) · "
        f"{asw} active/{tsw} sub-swarms ({aswk} active workers){title_note}"
    ]
    if not compact:
        for item in (sw.get("swarms") or ())[:3]:
            if not isinstance(item, dict):
                continue
            out.append(
                f"  - `{str(item.get('swarm_id') or '')[:12]}` [{str(item.get('surface') or 'desktop')}] "
                f"{str(item.get('title') or 'swarm')[:44]} "
                f"({int(item.get('active_count') or 0)}/{int(item.get('total_count') or 0)} active, #{int(item.get('head') or 0)})"
            )
    return out


def _format_fleet_cloud_markdown(state: Dict[str, Any], *, compact: bool = False) -> List[str]:
    """Render concise, scannable Markdown Fleet & Cloud summary for Mobile Remote Control & CLI."""
    fc = state.get("fleet_cloud") if isinstance(state.get("fleet_cloud"), dict) else None
    if not fc:
        return []

    lines: List[str] = ["### Fleet & Cloud"]
    configured = bool(fc.get("configured"))
    summary = fc.get("summary") if isinstance(fc.get("summary"), dict) else {}
    quota = fc.get("quota") if isinstance(fc.get("quota"), dict) else {}
    cache_ttl = fc.get("cache_ttl") if isinstance(fc.get("cache_ttl"), dict) else {}
    ledger = fc.get("anchor_ledger") if isinstance(fc.get("anchor_ledger"), dict) else {}

    lines.extend(_format_hive_summary_md(fc, compact=compact))

    if not configured:
        guidance = str(fc.get("empty_guidance") or "agyis fleet init && agyis fleet status")
        lines.append(f"- **Fleet**: Unconfigured — run `{guidance}`")
    else:
        limit = 3 if compact else 6
        nodes = [n for n in (fc.get("nodes") or ()) if isinstance(n, dict)]
        jobs = [j for j in (fc.get("jobs") or ()) if isinstance(j, dict)]
        r4a = fc.get("ring4a") if isinstance(fc.get("ring4a"), dict) else {}
        r4a_sessions = [s for s in (r4a.get("sessions") or ()) if isinstance(s, dict)]
        lines.extend(_format_fleet_nodes_md(nodes, summary, bool(fc.get("snapshot_stale")), limit))
        lines.extend(_format_cloud_jobs_md(jobs, r4a_sessions, summary, limit))

    rem_pct = quota.get("remaining_pct")
    if quota.get("available") and rem_pct is not None:
        dec = str(quota.get("decision") or "allow")
        eff = f" -> effort:{quota['recommended_effort']}" if quota.get("downgraded") and quota.get("recommended_effort") else ""
        lines.append(
            f"- **Shared Quota**: {float(rem_pct):.1f}% remaining ({dec}{eff}; "
            f"soft<{float(quota.get('soft_warn_pct') or 20.0):.0f}%, floor<{float(quota.get('hard_floor_pct') or 5.0):.0f}%)"
        )

    tp_ttl = cache_ttl.get("third_party_ttl") if isinstance(cache_ttl.get("third_party_ttl"), dict) else None
    if tp_ttl:
        lines.append(f"- **3P Cache TTL**: {tp_ttl.get('label', '')} ({tp_ttl.get('model', 'claude')}, {int(tp_ttl.get('context_tokens') or 0):,} tok)")
    fork_est = cache_ttl.get("fork_cold_prefill") if isinstance(cache_ttl.get("fork_cold_prefill"), dict) else None
    if fork_est and int(fork_est.get("context_tokens") or 0) > 0:
        lines.append(f"- **Fork Warning**: {fork_est.get('label', '')}")

    tot_h = int(ledger.get("total_harvests") or 0)
    pend_h = int(ledger.get("pending_harvest") or 0)
    if configured or tot_h > 0 or pend_h > 0:
        latest = ledger.get("latest") if isinstance(ledger.get("latest"), dict) else None
        latest_note = ""
        if latest:
            v_str = "PASS" if latest.get("gate2_passed") else "FAIL"
            l_path = f" ({latest['ledger_path']})" if latest.get("ledger_path") else ""
            latest_note = f" | latest: `{latest.get('job_id', '')}` {v_str}{l_path}"
        lines.append(
            f"- **Anchor Operator Ledger**: {int(ledger.get('gate2_passed') or 0)} Gate 2 PASS, "
            f"{int(ledger.get('gate2_failed') or 0)} FAIL, {pend_h} pending harvest{latest_note}"
        )
    return lines


def _format_watchtower_state_text(state: Dict[str, Any]) -> str:
    """Format a compact, bounded, agent/mobile-readable Watchtower v2 summary for MCP content[0].text."""
    cnt = state.get("counts") or {}
    items = [it for it in (state.get("items") or ()) if isinstance(it, dict)]
    lines = [
        f"Watchtower v2 state ({cnt.get('p0', 0)} P0, {cnt.get('p1', 0)} P1, "
        f"{cnt.get('p2', 0)} P2, {cnt.get('retired', 0)} retired; {len(items)} visible)."
    ]
    p0s = [it for it in items if it.get("tier") == "p0"]
    p1s = [it for it in items if it.get("tier") == "p1"]
    if p0s:
        lines.append("P0 Blockers:")
        for it in p0s[:6]:
            rem = it.get("remediation")
            heal_tag = " [AUTO-HEAL]" if (
                it.get("kind") in ("health", "env") and isinstance(rem, dict) and rem.get("eligible") is True
            ) else ""
            lines.append(
                f"  - [{it.get('badge', 'P0')}] {it.get('title', it.get('id', ''))} "
                f"({it.get('age', '')}) — {str(it.get('sub') or '')[:90]}{heal_tag}"
            )
    if p1s:
        lines.append("Active P1:")
        for it in p1s[:6]:
            lines.append(
                f"  - [{it.get('badge', 'P1')}] {it.get('title', it.get('id', ''))} "
                f"({it.get('age', '')}) — {str(it.get('sub') or '')[:80]}"
            )
    health = state.get("health") if isinstance(state.get("health"), dict) else {}
    m24 = state.get("metrics_24h") if isinstance(state.get("metrics_24h"), dict) else {}
    vibe = state.get("vibe") if isinstance(state.get("vibe"), dict) else {}
    psy = state.get("psychosis") if isinstance(state.get("psychosis"), dict) else {}
    health_bits: List[str] = []
    if health.get("disk_free_gb") is not None:
        health_bits.append(f"disk={health['disk_free_gb']}GB ({health.get('disk_free_pct', 0)}%)")
    if health.get("telemetry_db_lag_s") is not None:
        health_bits.append(f"telemetry_lag={health['telemetry_db_lag_s']}s")
    failed_units = health.get("failed_critical_units") or []
    health_bits.append(f"failed_units={len(failed_units)}")
    if health.get("last_scan_ms") is not None:
        health_bits.append(f"scan={health['last_scan_ms']}ms")
    if health_bits:
        lines.append("Health: " + ", ".join(health_bits))
    if m24:
        sb = int(m24.get("safety_blocks_24h") or 0)
        sb_str = f", safety_blocks={sb}" if sb else ""
        lines.append(
            f"24h: {m24.get('total_tokens_display', '--')} tok ({m24.get('cache_hit_pct', 0)}% cache), "
            f"{m24.get('commits_24h', 0)} commits, {m24.get('steps_24h', 0)} steps, "
            f"Vibe {vibe.get('score', '--')}/100 ({vibe.get('sleep_hours', 0)}h rest), "
            f"Psychosis {psy.get('score', '--')}/100 ({psy.get('short_tier', '')}){sb_str}"
        )
    macro = state.get("macro") if isinstance(state.get("macro"), dict) else {}
    if macro.get("verdict"):
        stale_tag = " [stale]" if macro.get("stale") else ""
        lines.append(f"Macro #{macro.get('tick', 0)}{stale_tag}: {str(macro.get('verdict'))[:180]}")
        if macro.get("focus"):
            lines.append(f"Focus: {str(macro.get('focus'))[:100]}")
    lines.extend(_format_fleet_cloud_markdown(state, compact=False))
    return "\n".join(lines)[:4000]


def _format_watchtower_brief_text(brief: Dict[str, Any], state: Dict[str, Any] | None = None) -> str:
    """Format a compact, mobile/CLI-readable Watchtower brief summary for MCP content[0].text."""
    lines = [
        f"Watchtower brief tick #{brief.get('tick', 0)} ({brief.get('backend', '')}/{brief.get('model', '')}): "
        f"{brief.get('verdict', '')}"
    ]
    if brief.get("focus"):
        lines.append(f"Focus: {brief['focus']}")
    if brief.get("operator_coaching"):
        lines.append(f"Coaching: {brief['operator_coaching']}")
    recs = brief.get("recommendations") or []
    if recs:
        lines.append("Recommendations:")
        for rec in recs[:3]:
            if not isinstance(rec, dict):
                continue
            tag = " [AUTO-HEAL]" if rec.get("auto_heal_eligible") else ""
            lines.append(f"  - [{str(rec.get('priority') or 'p1').upper()}] {rec.get('action', '')}{tag}")
    if isinstance(state, dict):
        lines.extend(_format_fleet_cloud_markdown(state, compact=True))
    return "\n".join(lines)[:2600]


def _handle_run_brief(
    server: Any,
    args: Dict[str, Any],
    *,
    max_tool_result_bytes: int,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    refresh = args.get("refresh", False)
    if not isinstance(refresh, bool):
        return tool_error(f"Invalid refresh: {refresh!r}")
    backend = str(args.get("backend") or "auto").strip().lower()
    if backend not in ("auto", "litert", "local_openai", "gemini_api", "heuristic"):
        return tool_error(f"Invalid backend: {backend!r}")
    raw_model = args.get("model")
    if raw_model is not None and not isinstance(raw_model, str):
        return tool_error(f"Invalid model: {raw_model!r}")
    model_override = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None

    engine = _get_engine(server)
    eff_state_dir = getattr(engine, "_state_dir", None) or server.state_dir
    brief = generate_personalized_fleet_brief(
        engine.get_state(force_slow=refresh),
        state_dir=eff_state_dir,
        workspace_root=server.workspace_root,
        prefer_backend=backend,
        model=model_override,
        persist=True,
        home_dir=getattr(engine, "_home_dir", None),
    )
    wt_state = engine.get_bounded_mcp_state(force_slow=False, max_bytes=max_tool_result_bytes - 65536)
    return server._build_result(
        _format_watchtower_brief_text(brief, state=wt_state),
        {"ok": True, "brief": brief, "watchtower": wt_state},
    )


def _handle_view_re_artifact(
    server: Any,
    args: Dict[str, Any],
    *,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    """Validate and dispatch view_re_artifact for host antigravity-file:// or local paths."""
    raw_file = args.get("file")
    if isinstance(raw_file, dict):
        fname = str(raw_file.get("name") or "").strip()
        ruri = str(raw_file.get("resourceUri") or "").strip()
        parsed = urlparse(ruri) if ruri else None
        if parsed is not None and parsed.scheme == "antigravity-file":
            if not ruri.lower().startswith("antigravity-file://") or not (parsed.netloc or parsed.path):
                return tool_error(f"Invalid antigravity-file resourceUri: {ruri!r}")
            if not parsed.path or parsed.path.endswith("/"):
                return tool_error(f"Missing filename in antigravity-file resourceUri: {ruri!r}")
            uri_name = Path(parsed.path).name
            if not uri_name:
                return tool_error(f"Missing filename in antigravity-file resourceUri: {ruri!r}")
            uri_suffix = Path(parsed.path).suffix.lower()
            if uri_suffix not in ALLOWED_RE_ARTIFACT_EXTS:
                return tool_error(
                    f"Unsupported RE artifact extension {uri_suffix!r} in resourceUri. Allowed: .rekb, .ghidramap"
                )
            if fname:
                fname_suffix = Path(fname).suffix.lower()
                if fname_suffix not in ALLOWED_RE_ARTIFACT_EXTS:
                    return tool_error(
                        f"Unsupported RE artifact extension {fname_suffix!r} in file name. Allowed: .rekb, .ghidramap"
                    )
                if fname_suffix != uri_suffix:
                    return tool_error(
                        f"Mismatched RE artifact extension: file name {fname_suffix!r} != resourceUri {uri_suffix!r}."
                    )
            display_name = fname or uri_name
            fmt = "rekb" if uri_suffix == ".rekb" else "ghidramap"
            return server._build_result(
                f"Opened RE artifact host resource ({display_name}, {fmt}); viewer will load via resources/read.",
                {
                    "active_tab": "re_artifact",
                    "artifact_source": "host_resource",
                    "format": fmt,
                    "file": {"name": display_name, "resourceUri": ruri},
                },
            )
        raw_path = ruri or fname
    else:
        raw_path = args.get("path") or args.get("uri") or ""
    try:
        artifact = parse_re_artifact_file(raw_path, workspace_root=server.workspace_root)
    except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError) as exc:
        return tool_error(str(exc))
    return server._build_result(
        f"Loaded RE artifact ({artifact['format']}, {artifact['symbol_count']} symbols).",
        {"active_tab": "re_artifact", "artifact": artifact},
    )


def dispatch_watchtower_tool(
    server: Any,
    name: str,
    args: Dict[str, Any],
    *,
    max_tool_result_bytes: int,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    """Execute Regent card, Observatory, RE overlay, and Watchtower v2 MCP tools."""
    if name == "show_mcp_savings_card":
        cid = str(args.get("cid") or "").strip() or None
        snap = load_mcp_pruning_telemetry(server.state_dir, cid=cid)
        card = {
            "card_type": "mcp_savings", "saved_bytes": snap["saved_bytes"], "saved_pct": snap["saved_pct"],
            "est_tokens_saved": snap["est_tokens_saved"], "spills_prevented": snap["spills_prevented"],
            "top_tools": snap["by_tool"][:6], "pricing_ref": snap["pricing_ref"],
        }
        return server._build_result(f"MCP pruning saved {snap['saved_bytes']} bytes ({snap['saved_pct']}%).", card)

    if name == "show_obligation_card":
        ws_arg = str(args.get("workspace") or "").strip() or server.workspace_root
        ob = load_obligation_coverage(ws_arg)
        card = {
            "card_type": "obligation_verdict", "verified": ob["verified"], "partial": ob["partial"], "open": ob["open"],
            "total_obligations": ob["total_obligations"], "coverage_pct": ob["coverage_pct"],
            "vectors": ob["vectors"], "top_gaps": [i for i in ob["items"] if i.get("status") != "verified"][:5],
        }
        return server._build_result(f"Obligation coverage: {ob['verified']}/{ob['total_obligations']} ({ob['coverage_pct']}%).", card)

    if name == "view_re_artifact":
        return _handle_view_re_artifact(server, args, tool_error=tool_error)

    if name == "app_load_re_overlay":
        try:
            limit = int(args.get("limit", 100))
        except (TypeError, ValueError):
            return tool_error("Invalid limit")
        snap = load_re_overlay_snapshot(server.workspace_root, limit=limit, query=args.get("query"))
        return server._build_result(f"Loaded RE overlay ({snap['counts']['annotations']} annotations).", snap)

    if name == "app_load_mcp_telemetry":
        snap = load_mcp_pruning_telemetry(server.state_dir, cid=args.get("cid"))
        return server._build_result(f"MCP pruning: {snap['saved_pct']}% saved ({snap['total_calls']} calls).", snap)

    if name == "app_load_observatory":
        section = str(args.get("section") or "").strip()
        if section == "fleet":
            data = load_fleet_and_dag_snapshot(server.workspace_root, brain_dir=server._effective_brain_dir(), cid=args.get("cid"))
        elif section == "obligations":
            data = load_obligation_coverage(server.workspace_root)
        elif section == "policy":
            data = load_policy_and_automations(server.workspace_root)
        else:
            return tool_error(f"Invalid observatory section: {section!r}")
        return server._build_result(f"Loaded observatory section '{section}'.", {"section": section, **data})

    if name == "app_save_cockpit_prefs":
        try:
            saved = save_cockpit_prefs(server.state_dir, args)
        except (ValueError, OSError) as exc:
            return tool_error(str(exc))
        return server._build_result("Cockpit preferences saved.", {"saved": True, "prefs": saved})

    if name == "app_re_overlay_mutate":
        try:
            res = mutate_re_overlay(server.workspace_root, str(args.get("action") or ""), args)
        except (ValueError, OSError) as exc:
            return tool_error(str(exc))
        return server._build_result(f"RE overlay updated ({res['action']}).", res)

    if name == "get_watchtower_state":
        engine = _get_engine(server)
        state = engine.get_bounded_mcp_state(force_slow=bool(args.get("refresh")), max_bytes=max_tool_result_bytes - 16384)
        text = _format_watchtower_state_text(state)
        return server._build_result(text, state)

    if name == "app_watchtower_autoheal":
        return _handle_autoheal(server, args, max_tool_result_bytes=max_tool_result_bytes, tool_error=tool_error)

    if name == "app_regent_control":
        return _handle_regent_control(server, args, tool_error=tool_error)

    if name == "run_watchtower_brief":
        return _handle_run_brief(server, args, max_tool_result_bytes=max_tool_result_bytes, tool_error=tool_error)

    return tool_error(f"Unknown tool: {name!r}")


__all__ = ["build_watchtower_tool_definitions", "dispatch_watchtower_tool"]
