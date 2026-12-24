# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Fleet Token-ROI & Prompt-Cache Telemetry Analyzer (Issue #171).

Pure-stdlib, read-only (`?mode=ro`) analyzer over Antigravity conversation
SQLite DBs (`gen_metadata` + `steps`) and lineage metadata (`conversation_summaries.db`
+ transcripts). Computes per-agent and fleet-wide prompt-cache hit rates,
mid-session cold `cache=0` re-prefill waste with cause attribution, and
`TokenBreakdown` fixed-overhead percentages.
"""

from __future__ import annotations

from collections import deque
from pathlib import Path
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.trajectory.fleet_tokens_helpers import (
    COLD_CAUSES,
    IDLE_TTL_THRESHOLD_SECONDS,
    MCP_EAGER_FALLBACK_THRESHOLD,
    SHORT_GAP_SUB_BUCKETS,
    accumulate_call_pricing as _accumulate_call_pricing,
    classify_cold_cause as _classify_cold_cause,
    classify_short_gap_subcause as _classify_short_gap_subcause,
    empty_cold_map as _empty_cold_map,
    empty_short_gap_map as _empty_short_gap_map,
    has_intervening_compaction as _has_intervening_compaction,
    read_step_101_rows as _read_step_101_rows,
    read_step_23_indices as _read_step_23_indices,
    render_fleet_tokens_cli,
)
from harness.trajectory.protobuf import (
    extract_timestamp_from_protobuf,
    extract_token_breakdown_from_protobuf,
    extract_usage_from_protobuf,
)
from harness.trajectory.quota_pricing import (
    CARBON_SURCHARGE_FLAG,
    compute_est_to_actual_ratio,
    compute_paid_pro_5h_pct,
    compute_tier_5h_pct,
    summarize_fleet_quota_burn,
)
from harness.trajectory.sqlite_reader import get_conversations_dir
from harness.trajectory.transcript_reader import (
    _query_conversation_summaries_children,
    extract_spawned_subagents,
    find_transcript_path,
    load_transcript_steps,
)
from harness.utils.context import get_active_conversation_id, get_app_data_dir_candidates
from harness.utils.sqlite import open_readonly_sqlite

MAX_FLEET_CONVERSATIONS: int = 256
MAX_FLEET_DEPTH: int = 6
COLD_REPREFILL_FLAG_PCT: float = 30.0
FIXED_OVERHEAD_FLAG_PCT: float = 50.0


def _resolve_db_dir(
    db_dir: Optional[Path] = None,
    app_data_dir: Optional[Path] = None,
) -> Path:
    if db_dir is not None:
        return Path(db_dir).expanduser()
    if app_data_dir is not None:
        return Path(app_data_dir).expanduser() / "conversations"
    return get_conversations_dir()


def _resolve_app_dirs(
    db_dir: Optional[Path] = None,
    app_data_dir: Optional[Path] = None,
) -> List[Path]:
    dirs: List[Path] = []
    if app_data_dir is not None:
        dirs.append(Path(app_data_dir).expanduser())
    if db_dir is not None:
        dirs.append(Path(db_dir).expanduser().parent)
    for cand in get_app_data_dir_candidates():
        if cand not in dirs:
            dirs.append(cand)
    return dirs


def _cache_timestamp(cache: Dict[str, Optional[float]], cid: str, value: Optional[float]) -> Optional[float]:
    if len(cache) >= MAX_FLEET_CONVERSATIONS:
        cache.pop(next(iter(cache)), None)
    cache[cid] = value
    return value


def _get_earliest_timestamp(
    cid: str,
    db_dir: Path,
    cache: Dict[str, Optional[float]],
    timeout: float = 0.3,
) -> Optional[float]:
    if cid in cache:
        return cache[cid]
    db_path = db_dir / f"{cid}.db"
    if not db_path.is_file():
        return _cache_timestamp(cache, cid, None)
    ts: Optional[float] = None
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=timeout)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "steps" in tables:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(steps)").fetchall()}
            order_col = "idx" if "idx" in cols else "rowid"
            if "metadata" in cols:
                where = "WHERE step_type = 15 AND metadata IS NOT NULL" if "step_type" in cols else "WHERE metadata IS NOT NULL"
                rows = conn.execute(f"SELECT metadata FROM steps {where} ORDER BY {order_col} ASC LIMIT 10").fetchall()
                for (meta,) in rows:
                    if isinstance(meta, (bytes, bytearray, memoryview)):
                        val = extract_timestamp_from_protobuf(bytes(meta))
                        if val is not None:
                            ts = val
                            break
    except (sqlite3.Error, OSError):
        ts = None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return _cache_timestamp(cache, cid, ts)


def _collect_child_edges(
    cid: str,
    app_dirs: List[Path],
    brain_dir: Optional[Path],
) -> Dict[str, Tuple[str, str]]:
    """Returns {child_cid: (role_hint, agent_name)} preferring conversation_summaries.db + transcripts."""
    edges: Dict[str, Tuple[str, str]] = {}
    for app_dir in app_dirs:
        if not (app_dir / "conversation_summaries.db").is_file():
            continue
        sc_map = _query_conversation_summaries_children(app_dir, cid)
        for child_id, info in sc_map.items():
            if child_id and child_id != cid:
                aname = str(info.get("agent_name") or "").strip()
                edges.setdefault(child_id, (aname, aname))

    t_path: Optional[Path] = None
    if brain_dir is not None:
        t_path, _ = find_transcript_path(cid, brain_dir=brain_dir)
    else:
        for app_dir in app_dirs:
            cand_brain = app_dir / "brain"
            if cand_brain.is_dir():
                t_path, _ = find_transcript_path(cid, brain_dir=cand_brain)
                if t_path is not None:
                    break
        if t_path is None:
            t_path, _ = find_transcript_path(cid)
    if t_path is not None:
        steps, _, _ = load_transcript_steps(t_path)
        for child_id, role in extract_spawned_subagents(steps, parent_cid=cid).items():
            if child_id and child_id != cid:
                prev_role, prev_name = edges.get(child_id, ("", ""))
                edges[child_id] = (prev_role or str(role or "").strip(), prev_name)
    return edges


def discover_fleet_conversations(
    root_cid: str,
    *,
    db_dir: Optional[Path] = None,
    app_data_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Cycle-safe BFS discovering root + child conversations up to MAX_FLEET_DEPTH / MAX_FLEET_CONVERSATIONS."""
    norm_root = str(root_cid or "").strip()
    if not norm_root:
        return []
    eff_db_dir = _resolve_db_dir(db_dir=db_dir, app_data_dir=app_data_dir)
    app_dirs = _resolve_app_dirs(db_dir=db_dir, app_data_dir=app_data_dir)

    visited: Set[str] = {norm_root}
    ts_cache: Dict[str, Optional[float]] = {}
    results: List[Dict[str, Any]] = [
        {
            "conversation_id": norm_root,
            "parent_cid": "",
            "depth": 0,
            "role_hint": "root",
            "agent_name": "root",
        }
    ]
    queue: deque[Tuple[str, int]] = deque([(norm_root, 0)])

    while queue and len(results) < MAX_FLEET_CONVERSATIONS:
        cur_cid, cur_depth = queue.popleft()
        if cur_depth >= MAX_FLEET_DEPTH:
            continue
        parent_ts = _get_earliest_timestamp(cur_cid, eff_db_dir, ts_cache)
        children = _collect_child_edges(cur_cid, app_dirs, brain_dir)
        for child_id in sorted(children.keys()):
            if child_id in visited:
                continue
            child_ts = _get_earliest_timestamp(child_id, eff_db_dir, ts_cache)
            if parent_ts is not None and child_ts is not None and child_ts < parent_ts:
                continue
            visited.add(child_id)
            role_hint, agent_name = children[child_id]
            results.append(
                {
                    "conversation_id": child_id,
                    "parent_cid": cur_cid,
                    "depth": cur_depth + 1,
                    "role_hint": role_hint,
                    "agent_name": agent_name,
                }
            )
            if len(results) >= MAX_FLEET_CONVERSATIONS:
                break
            queue.append((child_id, cur_depth + 1))

    return results


def _read_gen_and_step_rows(
    db_path: Path,
    timeout: float,
) -> Tuple[List[Any], List[float], List[int], List[Tuple[int, str]], List[int]]:
    gen_rows: List[Any] = []
    step_timestamps: List[float] = []
    step_indices: List[int] = []
    step_101_rows: List[Tuple[int, str]] = []
    step_23_indices: List[int] = []
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=timeout)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "gen_metadata" in tables:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(gen_metadata)").fetchall()}
            if "data" in cols:
                order_col = "idx" if "idx" in cols else "rowid"
                gen_rows = [r[0] for r in conn.execute(f"SELECT data FROM gen_metadata ORDER BY {order_col} ASC").fetchall()]
        if "steps" in tables:
            scols = {r[1] for r in conn.execute("PRAGMA table_info(steps)").fetchall()}
            s_order = "idx" if "idx" in scols else "rowid"
            if "metadata" in scols:
                where = "WHERE step_type = 15 AND metadata IS NOT NULL" if "step_type" in scols else "WHERE metadata IS NOT NULL"
                for idx_val, meta in conn.execute(f"SELECT {s_order}, metadata FROM steps {where} ORDER BY {s_order} ASC").fetchall():
                    if idx_val is None:
                        continue
                    if isinstance(meta, (bytes, bytearray, memoryview)):
                        ts = extract_timestamp_from_protobuf(bytes(meta))
                        if ts is not None:
                            step_timestamps.append(ts)
                            step_indices.append(int(idx_val))
            step_101_rows = _read_step_101_rows(conn, scols, s_order)
            step_23_indices = _read_step_23_indices(conn, scols, s_order)
    except (sqlite3.Error, OSError):
        return [], [], [], [], []
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return gen_rows, step_timestamps, step_indices, step_101_rows, step_23_indices


def _empty_token_report(
    cid: str,
    parent_cid: str,
    depth: int,
    role_hint: str,
    agent_name: str,
    *,
    db_found: bool,
) -> Dict[str, Any]:
    role = role_hint or agent_name or ("root" if depth == 0 else "subagent")
    return {
        "conversation_id": cid,
        "parent_cid": parent_cid,
        "depth": depth,
        "agent_type": "root" if depth == 0 else (agent_name or "subagent"),
        "role": role,
        "model": "",
        "db_found": db_found,
        "calls": 0,
        "input_total": 0,
        "cache_read": 0,
        "cache_hit_pct": 0.0,
        "input_uncached": 0,
        "turn0_cold_calls": 0,
        "turn0_cold_tokens": 0,
        "turn0_cache_hits": 0,
        "turn0_cache_read_tokens": 0,
        "cold_cache_zero_events": 0,
        "cold_cache_zero_reprefill": 0,
        "cold_cache_zero_pct": 0.0,
        "cold_causes": _empty_cold_map(),
        "cold_cause_tokens": _empty_cold_map(),
        "short_gap_breakdown": _empty_short_gap_map(),
        "short_gap_token_breakdown": _empty_short_gap_map(),
        "estimated_cost_usd": 0.0,
        "gemini_cost_usd": 0.0,
        "third_party_cost_usd": 0.0,
        "est_paid_pro_5h_pct": {"gemini": 0.0, "3p": 0.0, "max_pool_pct": 0.0},
        "est_tier_5h_pct": compute_tier_5h_pct(0.0, 0.0),
        "est_ultra_20x_5h_pct": compute_tier_5h_pct(0.0, 0.0, tier="ultra_20x"),
        "est_to_actual_ratio": None,
        "estimated_tokens_sum": 0,
        "estimated_actual_prompt_sum": 0,
        "output": 0,
        "thinking": 0,
        "non_cached_total": 0,
        "thinking_to_output_ratio": 0.0,
        "peak_context_tokens": 0,
        "fixed_overhead_tokens": 0,
        "mcp_tool_tokens": 0,
        "mcp_eager_fallback_warning": False,
        "chat_message_tokens": 0,
        "tb_total_tokens": 0,
        "fixed_overhead_pct": 0.0,
        "fixed_breakdown": {},
        "flags": [],
    }


def analyze_conversation_tokens(
    cid: str,
    *,
    db_dir: Optional[Path] = None,
    parent_cid: str = "",
    depth: int = 0,
    role_hint: str = "",
    agent_name: str = "",
    timeout: float = 0.5,
) -> Dict[str, Any]:
    """Analyzes a single conversation DB in one read-only SQLite pass."""
    eff_db_dir = _resolve_db_dir(db_dir=db_dir)
    db_path = eff_db_dir / f"{cid}.db"
    if not db_path.is_file():
        return _empty_token_report(cid, parent_cid, depth, role_hint, agent_name, db_found=False)

    gen_rows, step_timestamps, step_indices, step_101_rows, step_23_indices = _read_gen_and_step_rows(db_path, timeout=timeout)
    usage_rows: List[Tuple[int, int, int, int, str, int]] = []
    latest_tb = None

    for raw in gen_rows:
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            continue
        blob = bytes(raw)
        gm = extract_usage_from_protobuf(blob)
        if gm.input_tokens + gm.cache_read_tokens + gm.output_tokens + gm.thought_tokens > 0:
            model = gm.model_slug or gm.model_display_name or gm.model_name or ""
            usage_rows.append((
                gm.input_tokens,
                gm.cache_read_tokens,
                gm.output_tokens,
                gm.thought_tokens,
                model,
                int(gm.estimated_tokens or 0),
            ))
        tb = extract_token_breakdown_from_protobuf(blob)
        if tb is not None and (tb.total_tokens > 0 or tb.system_tokens > 0 or tb.chat_message_tokens > 0):
            latest_tb = tb

    report = _empty_token_report(cid, parent_cid, depth, role_hint, agent_name, db_found=True)
    if not usage_rows and latest_tb is None:
        return report

    aligned_ts: Optional[List[float]] = step_timestamps if len(step_timestamps) == len(usage_rows) and usage_rows else None
    aligned_idx: Optional[List[int]] = step_indices if len(step_indices) == len(usage_rows) and usage_rows else None
    input_uncached = cache_read = output = thinking = peak_ctx = 0
    cold_events = cold_reprefill = 0
    cold_causes = _empty_cold_map()
    cold_cause_tokens = _empty_cold_map()
    short_gap_breakdown = _empty_short_gap_map()
    short_gap_token_breakdown = _empty_short_gap_map()
    gemini_cost_usd = 0.0
    tp_cost_usd = 0.0
    est_tokens_sum = 0
    est_actual_sum = 0
    carbon_detected = False
    prev_model = ""
    last_model = ""

    for idx, (inp, cache, out, thought, model, est_tok) in enumerate(usage_rows):
        input_uncached += inp
        cache_read += cache
        output += out
        thinking += thought
        gem_c, tp_c, is_carbon = _accumulate_call_pricing(model, inp, cache, out, thought)
        gemini_cost_usd += gem_c
        tp_cost_usd += tp_c
        if is_carbon:
            carbon_detected = True
        if est_tok > 0 and (inp + cache) > 0:
            est_tokens_sum += est_tok
            est_actual_sum += inp + cache
        if inp + cache > peak_ctx:
            peak_ctx = inp + cache
        if model:
            last_model = model
        if idx == 0:
            if cache == 0 and inp > 0:
                report["turn0_cold_calls"] = 1
                report["turn0_cold_tokens"] = inp
            elif cache > 0:
                report["turn0_cache_hits"] = 1
                report["turn0_cache_read_tokens"] = cache
        elif cache == 0 and inp > 0:
            cold_events += 1
            cold_reprefill += inp
            prev_ts = aligned_ts[idx - 1] if aligned_ts is not None else None
            cur_ts = aligned_ts[idx] if aligned_ts is not None else None
            prev_sidx = aligned_idx[idx - 1] if aligned_idx is not None else None
            cur_sidx = aligned_idx[idx] if aligned_idx is not None else None
            has_comp = _has_intervening_compaction(step_23_indices, prev_sidx, cur_sidx)
            cause = _classify_cold_cause(prev_model, model, prev_ts, cur_ts, has_compaction=has_comp)
            cold_causes[cause] += 1
            cold_cause_tokens[cause] += inp
            if cause == "short_gap":
                subcause = _classify_short_gap_subcause(step_101_rows, prev_sidx, cur_sidx)
                short_gap_breakdown[subcause] += 1
                short_gap_token_breakdown[subcause] += inp
        if model:
            prev_model = model

    input_total = input_uncached + cache_read
    non_cached_total = input_uncached + output + thinking
    cold_pct = round((cold_reprefill / input_uncached) * 100.0, 2) if input_uncached > 0 else 0.0

    report.update({
        "model": last_model,
        "calls": len(usage_rows),
        "input_total": input_total,
        "cache_read": cache_read,
        "cache_hit_pct": round((cache_read / input_total) * 100.0, 2) if input_total > 0 else 0.0,
        "input_uncached": input_uncached,
        "cold_cache_zero_events": cold_events,
        "cold_cache_zero_reprefill": cold_reprefill,
        "cold_cache_zero_pct": cold_pct,
        "cold_causes": cold_causes,
        "cold_cause_tokens": cold_cause_tokens,
        "short_gap_breakdown": short_gap_breakdown,
        "short_gap_token_breakdown": short_gap_token_breakdown,
        "output": output,
        "thinking": thinking,
        "non_cached_total": non_cached_total,
        "thinking_to_output_ratio": round(thinking / output, 2) if output > 0 else 0.0,
        "peak_context_tokens": peak_ctx,
        "estimated_cost_usd": round(gemini_cost_usd + tp_cost_usd, 6),
        "gemini_cost_usd": round(gemini_cost_usd, 6),
        "third_party_cost_usd": round(tp_cost_usd, 6),
        "est_paid_pro_5h_pct": compute_paid_pro_5h_pct(gemini_cost_usd, tp_cost_usd),
        "est_tier_5h_pct": compute_tier_5h_pct(gemini_cost_usd, tp_cost_usd),
        "est_ultra_20x_5h_pct": compute_tier_5h_pct(gemini_cost_usd, tp_cost_usd, tier="ultra_20x"),
        "est_to_actual_ratio": compute_est_to_actual_ratio(est_tokens_sum, est_actual_sum),
        "estimated_tokens_sum": est_tokens_sum,
        "estimated_actual_prompt_sum": est_actual_sum,
    })

    if latest_tb is not None:
        mcp_tok = int(latest_tb.mcp_tool_tokens or 0)
        fixed_bd = {
            "system": latest_tb.system_tokens,
            "tool": latest_tb.tool_tokens,
            "mcp_tool": mcp_tok,
            "rules": latest_tb.rules_tokens,
            "skills": latest_tb.skills_tokens,
            "subagents": latest_tb.subagents_tokens,
            "workflows": latest_tb.workflows_tokens,
            "plugins": latest_tb.plugins_tokens,
            "flows": latest_tb.flows_tokens,
        }
        fixed_sum = sum(fixed_bd.values())
        tb_total = latest_tb.total_tokens or (fixed_sum + latest_tb.chat_message_tokens)
        fixed_pct = round((fixed_sum / tb_total) * 100.0, 2) if tb_total > 0 else 0.0
        report.update({
            "fixed_overhead_tokens": fixed_sum,
            "mcp_tool_tokens": mcp_tok,
            "mcp_eager_fallback_warning": mcp_tok > MCP_EAGER_FALLBACK_THRESHOLD,
            "chat_message_tokens": latest_tb.chat_message_tokens,
            "tb_total_tokens": tb_total,
            "fixed_overhead_pct": fixed_pct,
            "fixed_breakdown": fixed_bd,
        })

    flags: List[str] = []
    if report["cold_cache_zero_pct"] > COLD_REPREFILL_FLAG_PCT:
        flags.append("COLD_REPREFILL_HIGH")
    if report["fixed_overhead_pct"] > FIXED_OVERHEAD_FLAG_PCT:
        flags.append("FIXED_OVERHEAD_HIGH")
    if report["mcp_eager_fallback_warning"]:
        flags.append("MCP_EAGER_FALLBACK")
    if carbon_detected:
        flags.append(CARBON_SURCHARGE_FLAG)
    report["flags"] = flags
    return report


def _resolve_root_cid(
    cid: Optional[str],
    eff_db_dir: Path,
    *,
    has_overrides: bool,
) -> str:
    if cid and str(cid).strip():
        norm = str(cid).strip()
        return norm[:-3] if norm.endswith(".db") else norm
    if not has_overrides:
        active = get_active_conversation_id(check_presence=True)
        if active:
            return active
    else:
        active = get_active_conversation_id(check_presence=False)
        if active and (eff_db_dir / f"{active}.db").is_file():
            return active
    if eff_db_dir.is_dir():
        cands = sorted(
            (f for f in eff_db_dir.iterdir() if f.is_file() and f.suffix == ".db"),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        if cands:
            return cands[0].stem
    return ""


def _aggregate_fleet_totals(agents: List[Dict[str, Any]]) -> Dict[str, Any]:
    causes = _empty_cold_map()
    cause_tokens = _empty_cold_map()
    short_gap_bd = _empty_short_gap_map()
    short_gap_tok_bd = _empty_short_gap_map()
    max_mcp_tool_tokens = 0
    for a in agents:
        for k in causes:
            causes[k] += int((a.get("cold_causes") or {}).get(k, 0))
            cause_tokens[k] += int((a.get("cold_cause_tokens") or {}).get(k, 0))
        for sk in SHORT_GAP_SUB_BUCKETS:
            short_gap_bd[sk] += int((a.get("short_gap_breakdown") or {}).get(sk, 0))
            short_gap_tok_bd[sk] += int((a.get("short_gap_token_breakdown") or {}).get(sk, 0))
        mcp_tok = int(a.get("mcp_tool_tokens") or 0)
        if mcp_tok > max_mcp_tool_tokens:
            max_mcp_tool_tokens = mcp_tok

    quota_burn = summarize_fleet_quota_burn(agents)

    calls = sum(int(a["calls"]) for a in agents)
    input_total = sum(int(a["input_total"]) for a in agents)
    cache_read = sum(int(a["cache_read"]) for a in agents)
    input_uncached = sum(int(a["input_uncached"]) for a in agents)
    output = sum(int(a["output"]) for a in agents)
    thinking = sum(int(a["thinking"]) for a in agents)
    non_cached_total = sum(int(a["non_cached_total"]) for a in agents)
    cold_events = sum(int(a["cold_cache_zero_events"]) for a in agents)
    cold_reprefill = sum(int(a["cold_cache_zero_reprefill"]) for a in agents)

    return {
        "conversations": len(agents),
        "calls": calls,
        "input_total": input_total,
        "cache_read": cache_read,
        "cache_hit_pct": round((cache_read / input_total) * 100.0, 2) if input_total > 0 else 0.0,
        "input_uncached": input_uncached,
        "output": output,
        "thinking": thinking,
        "non_cached_total": non_cached_total,
        "thinking_to_output_ratio": round(thinking / output, 2) if output > 0 else 0.0,
        "cold_cache_zero_events": cold_events,
        "cold_cache_zero_reprefill": cold_reprefill,
        "cold_cache_zero_pct": round((cold_reprefill / input_uncached) * 100.0, 2) if input_uncached > 0 else 0.0,
        "turn0_cold_calls": sum(int(a["turn0_cold_calls"]) for a in agents),
        "turn0_cold_tokens": sum(int(a["turn0_cold_tokens"]) for a in agents),
        "turn0_cache_hits": sum(int(a["turn0_cache_hits"]) for a in agents),
        "turn0_cache_read_tokens": sum(int(a["turn0_cache_read_tokens"]) for a in agents),
        "cold_causes": causes,
        "cold_cause_tokens": cause_tokens,
        "short_gap_breakdown": short_gap_bd,
        "short_gap_token_breakdown": short_gap_tok_bd,
        "max_mcp_tool_tokens": max_mcp_tool_tokens,
        "mcp_eager_fallback_warning": max_mcp_tool_tokens > MCP_EAGER_FALLBACK_THRESHOLD,
        "estimated_cost_usd": quota_burn["estimated_cost_usd"],
        "gemini_cost_usd": quota_burn["gemini_cost_usd"],
        "third_party_cost_usd": quota_burn["third_party_cost_usd"],
        "est_paid_pro_5h_pct": quota_burn["est_paid_pro_5h_pct"],
        "est_tier_5h_pct": quota_burn["est_tier_5h_pct"],
        "est_ultra_20x_5h_pct": quota_burn["est_ultra_20x_5h_pct"],
        "est_to_actual_ratio": quota_burn["est_to_actual_ratio"],
        "carbon_3x_surcharge_detected": quota_burn["carbon_3x_surcharge_detected"],
    }


def collect_cache_health_summary(
    conv_id: Optional[str],
    *,
    db_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Collects lightweight single-session cache-health & MCP eager-fallback metrics for `agyis status`."""
    norm_cid = str(conv_id or "").strip()
    if not norm_cid:
        return None
    rep = analyze_conversation_tokens(norm_cid, db_dir=db_dir, timeout=0.3)
    if not rep.get("db_found"):
        return None
    mcp_tok = int(rep.get("mcp_tool_tokens") or 0)
    warn = bool(rep.get("mcp_eager_fallback_warning"))
    return {
        "conversation_id": norm_cid,
        "mcp_tool_tokens": mcp_tok,
        "max_mcp_tool_tokens": mcp_tok,
        "mcp_eager_fallback_threshold": MCP_EAGER_FALLBACK_THRESHOLD,
        "mcp_eager_fallback_warning": warn,
        "mcp_eager_fallback_sessions": [norm_cid] if warn else [],
        "cache_hit_pct": float(rep.get("cache_hit_pct") or 0.0),
        "cold_causes": dict(rep.get("cold_causes") or {}),
        "cold_cause_tokens": dict(rep.get("cold_cause_tokens") or {}),
        "short_gap_breakdown": dict(rep.get("short_gap_breakdown") or _empty_short_gap_map()),
        "short_gap_token_breakdown": dict(rep.get("short_gap_token_breakdown") or _empty_short_gap_map()),
        "estimated_cost_usd": float(rep.get("estimated_cost_usd") or 0.0),
        "gemini_cost_usd": float(rep.get("gemini_cost_usd") or 0.0),
        "third_party_cost_usd": float(rep.get("third_party_cost_usd") or 0.0),
        "est_paid_pro_5h_pct": dict(rep.get("est_paid_pro_5h_pct") or {"gemini": 0.0, "3p": 0.0, "max_pool_pct": 0.0}),
        "est_tier_5h_pct": dict(rep.get("est_tier_5h_pct") or compute_tier_5h_pct(0.0, 0.0)),
        "est_ultra_20x_5h_pct": dict(rep.get("est_ultra_20x_5h_pct") or compute_tier_5h_pct(0.0, 0.0, tier="ultra_20x")),
        "est_to_actual_ratio": rep.get("est_to_actual_ratio"),
        "flags": list(rep.get("flags") or []),
    }


def analyze_fleet_tokens(
    cid: Optional[str] = None,
    *,
    db_dir: Optional[Path] = None,
    app_data_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Analyzes prompt-cache ROI, cold re-prefill waste, and fixed role overhead across a fleet."""
    t0 = time.perf_counter()
    eff_db_dir = _resolve_db_dir(db_dir=db_dir, app_data_dir=app_data_dir)
    has_overrides = any(x is not None for x in (db_dir, app_data_dir, brain_dir))
    root_cid = _resolve_root_cid(cid, eff_db_dir, has_overrides=has_overrides)
    if not root_cid:
        return {"success": False, "root_cid": "", "error": "Unable to resolve root conversation ID."}

    root_db = eff_db_dir / f"{root_cid}.db"
    if not root_db.is_file():
        return {"success": False, "root_cid": root_cid, "error": f"Conversation DB not found: {root_db}"}

    discovered = discover_fleet_conversations(
        root_cid, db_dir=eff_db_dir, app_data_dir=app_data_dir, brain_dir=brain_dir,
    )
    agents = [
        analyze_conversation_tokens(
            entry["conversation_id"],
            db_dir=eff_db_dir,
            parent_cid=entry["parent_cid"],
            depth=entry["depth"],
            role_hint=entry["role_hint"],
            agent_name=entry["agent_name"],
        )
        for entry in discovered
    ]
    agents.sort(key=lambda item: (item["non_cached_total"], item["input_total"]), reverse=True)

    totals = _aggregate_fleet_totals(agents)
    mcp_eager_sessions = [a["conversation_id"] for a in agents if a.get("mcp_eager_fallback_warning")]
    mcp_eager_warning = bool(mcp_eager_sessions)
    fleet_flags: List[str] = []
    if totals["cold_cache_zero_pct"] > COLD_REPREFILL_FLAG_PCT:
        fleet_flags.append("COLD_REPREFILL_HIGH")
    if mcp_eager_warning:
        fleet_flags.append("MCP_EAGER_FALLBACK")
    if totals.get("carbon_3x_surcharge_detected"):
        fleet_flags.append(CARBON_SURCHARGE_FLAG)

    flagged_agents = {
        "cold_reprefill": [a["conversation_id"] for a in agents if "COLD_REPREFILL_HIGH" in a["flags"]],
        "fixed_overhead": [a["conversation_id"] for a in agents if "FIXED_OVERHEAD_HIGH" in a["flags"]],
        "mcp_eager_fallback": mcp_eager_sessions,
    }

    return {
        "success": True,
        "root_cid": root_cid,
        "db_dir": str(eff_db_dir),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "totals": totals,
        "mcp_eager_fallback_warning": mcp_eager_warning,
        "mcp_eager_fallback_sessions": mcp_eager_sessions,
        "max_mcp_tool_tokens": totals["max_mcp_tool_tokens"],
        "flags": fleet_flags,
        "flagged_agents": flagged_agents,
        "thresholds": {
            "cold_reprefill_flag_pct": COLD_REPREFILL_FLAG_PCT,
            "fixed_overhead_flag_pct": FIXED_OVERHEAD_FLAG_PCT,
            "idle_ttl_threshold_seconds": IDLE_TTL_THRESHOLD_SECONDS,
            "mcp_eager_fallback_threshold": MCP_EAGER_FALLBACK_THRESHOLD,
            "max_fleet_conversations": MAX_FLEET_CONVERSATIONS,
            "max_fleet_depth": MAX_FLEET_DEPTH,
        },
        "agents": agents,
    }


__all__ = [
    "COLD_CAUSES",
    "COLD_REPREFILL_FLAG_PCT",
    "FIXED_OVERHEAD_FLAG_PCT",
    "IDLE_TTL_THRESHOLD_SECONDS",
    "MAX_FLEET_CONVERSATIONS",
    "MAX_FLEET_DEPTH",
    "MCP_EAGER_FALLBACK_THRESHOLD",
    "SHORT_GAP_SUB_BUCKETS",
    "analyze_conversation_tokens",
    "analyze_fleet_tokens",
    "collect_cache_health_summary",
    "discover_fleet_conversations",
    "render_fleet_tokens_cli",
]
