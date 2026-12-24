# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Cohesive step-attribution, pricing accumulation, and CLI rendering helpers
extracted from `harness.trajectory.fleet_tokens`.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.trajectory.quota_pricing import (
    CARBON_SURCHARGE_FLAG,
    estimate_call_cost_usd,
    resolve_model_pricing,
)

IDLE_TTL_THRESHOLD_SECONDS: float = 240.0
MCP_EAGER_FALLBACK_THRESHOLD: int = 5000
SHORT_GAP_SUB_BUCKETS: Tuple[str, ...] = (
    "short_gap_swarm_message",
    "short_gap_hook",
    "short_gap_pure_tool",
)
COLD_CAUSES: Tuple[str, ...] = (
    "model_switch",
    "idle_ttl",
    "post_compaction",
    "short_gap",
)
_SWARM_STEP101_MARKERS: Tuple[str, ...] = ("[Message]", "swarm_wait")
_HOOK_STEP101_MARKERS: Tuple[str, ...] = (
    "[AGYIS ",
    "AGYIS ROLE",
    "AGYIS PAUSE GATE",
    "AGYIS COMPACTION",
)


def empty_cold_map() -> Dict[str, int]:
    return {k: 0 for k in COLD_CAUSES}


def empty_short_gap_map() -> Dict[str, int]:
    return {k: 0 for k in SHORT_GAP_SUB_BUCKETS}


def decode_step_text(val: Any) -> str:
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val).decode("utf-8", errors="ignore")
    if isinstance(val, str):
        return val
    return ""


def read_step_101_rows(
    conn: sqlite3.Connection,
    scols: Set[str],
    s_order: str,
) -> List[Tuple[int, str]]:
    if "step_type" not in scols:
        return []
    pay_cols = [c for c in ("step_payload", "step_data", "metadata") if c in scols]
    if not pay_cols:
        return []
    sql = f"SELECT {s_order}, {', '.join(pay_cols)} FROM steps WHERE step_type = 101 ORDER BY {s_order} ASC"
    out: List[Tuple[int, str]] = []
    for row in conn.execute(sql).fetchall():
        if row[0] is None:
            continue
        idx_val = int(row[0])
        parts = [decode_step_text(cell) for cell in row[1:] if cell is not None]
        combined = "\n".join(p for p in parts if p)
        if combined:
            out.append((idx_val, combined))
    return out


def read_step_23_indices(
    conn: sqlite3.Connection,
    scols: Set[str],
    s_order: str,
) -> List[int]:
    if "step_type" not in scols:
        return []
    rows = conn.execute(f"SELECT {s_order} FROM steps WHERE step_type = 23 ORDER BY {s_order} ASC").fetchall()
    return [int(r[0]) for r in rows if r[0] is not None]


def has_intervening_compaction(
    step_23_indices: List[int],
    prev_step_idx: Optional[int],
    cur_step_idx: Optional[int],
) -> bool:
    if prev_step_idx is None or cur_step_idx is None or not step_23_indices:
        return False
    return any(prev_step_idx < idx_val < cur_step_idx for idx_val in step_23_indices)


def classify_short_gap_subcause(
    step_101_rows: List[Tuple[int, str]],
    prev_step_idx: Optional[int],
    cur_step_idx: Optional[int],
) -> str:
    """Attributes a `<240s` same-model cold miss across swarm wakeups, hooks, and pure tool loops."""
    if prev_step_idx is None or cur_step_idx is None or not step_101_rows:
        return "short_gap_pure_tool"
    saw_hook = False
    for idx_val, text in step_101_rows:
        if idx_val <= prev_step_idx:
            continue
        if idx_val >= cur_step_idx:
            break
        if any(m in text for m in _SWARM_STEP101_MARKERS) or "swarm message board" in text.lower():
            return "short_gap_swarm_message"
        if any(m in text for m in _HOOK_STEP101_MARKERS):
            saw_hook = True
    return "short_gap_hook" if saw_hook else "short_gap_pure_tool"


def classify_cold_cause(
    prev_model: str,
    cur_model: str,
    prev_ts: Optional[float],
    cur_ts: Optional[float],
    *,
    has_compaction: bool = False,
) -> str:
    if prev_model and cur_model and prev_model != cur_model:
        return "model_switch"
    if prev_ts is not None and cur_ts is not None and (cur_ts - prev_ts) >= IDLE_TTL_THRESHOLD_SECONDS:
        return "idle_ttl"
    if has_compaction:
        return "post_compaction"
    return "short_gap"


def accumulate_call_pricing(
    model: str, inp: int, cache: int, out: int, thought: int,
) -> Tuple[float, float, bool]:
    pricing = resolve_model_pricing(model)
    cost = estimate_call_cost_usd(model, inp, cache, out, thought)
    is_carbon = pricing.surcharge_flag == CARBON_SURCHARGE_FLAG
    if pricing.pool == "3p":
        return 0.0, cost, is_carbon
    return cost, 0.0, is_carbon


def render_fleet_tokens_cli(report: Dict[str, Any], *, max_agents: int = 25) -> str:
    """Renders crisp plain-Unicode CLI summary of fleet token-ROI telemetry."""
    if not report.get("success"):
        return f"Fleet Token-ROI Error: {report.get('error') or 'unknown error'}"

    totals = report.get("totals") or {}
    causes = totals.get("cold_causes") or {}
    sg_bd = totals.get("short_gap_breakdown") or {}
    flags = report.get("flags") or []
    flagged = report.get("flagged_agents") or {}
    short_gap_count = int(causes.get("short_gap", 0) or 0)
    short_gap_detail = f"short_gap={short_gap_count}"
    if short_gap_count > 0:
        short_gap_detail += (
            f" (swarm_message={int(sg_bd.get('short_gap_swarm_message', 0))}, "
            f"hook={int(sg_bd.get('short_gap_hook', 0))}, "
            f"pure_tool={int(sg_bd.get('short_gap_pure_tool', 0))})"
        )

    lines = [
        f"── Fleet Token-ROI Audit ({report.get('root_cid', '')[:12]}) ──",
        f"Conversations: {totals.get('conversations', 0)} · Calls: {totals.get('calls', 0):,} · "
        f"Elapsed: {report.get('elapsed_ms', 0.0):.1f}ms"
        + (f" · Flags: {', '.join(flags)}" if flags else ""),
        f"Input Total:   {totals.get('input_total', 0):,} · Cache Read: {totals.get('cache_read', 0):,} "
        f"({totals.get('cache_hit_pct', 0.0):.1f}% hit) · Uncached: {totals.get('input_uncached', 0):,}",
        f"Non-Cached:    {totals.get('non_cached_total', 0):,} "
        f"(out={totals.get('output', 0):,}, think={totals.get('thinking', 0):,}, "
        f"think/out={totals.get('thinking_to_output_ratio', 0.0):.2f}x)",
        f"Mid-Cold c=0:  {totals.get('cold_cache_zero_events', 0)} events / "
        f"{totals.get('cold_cache_zero_reprefill', 0):,} tok ({totals.get('cold_cache_zero_pct', 0.0):.1f}% uncached) "
        f"[model_switch={causes.get('model_switch', 0)}, idle_ttl={causes.get('idle_ttl', 0)}, "
        f"post_compaction={causes.get('post_compaction', 0)}, {short_gap_detail}]",
    ]
    est_cost = float(totals.get("estimated_cost_usd") or 0.0)
    if est_cost > 0.0:
        tier_pcts = totals.get("est_tier_5h_pct")
        pcts = tier_pcts if isinstance(tier_pcts, dict) and tier_pcts else (totals.get("est_paid_pro_5h_pct") or {})
        tier_key = str(pcts.get("tier") or "paid_pro")
        tier_tag = f" {tier_key}" if tier_key != "paid_pro" else ""
        ratio = totals.get("est_to_actual_ratio")
        ratio_s = f" · est/actual={ratio:.2f}x" if isinstance(ratio, (int, float)) else ""
        lines.append(
            f"Est Quota $:   ${est_cost:.4f} (gemini=${float(totals.get('gemini_cost_usd') or 0.0):.4f} "
            f"[{float(pcts.get('gemini', 0.0)):.2f}%{tier_tag} 5h], "
            f"3p=${float(totals.get('third_party_cost_usd') or 0.0):.4f} "
            f"[{float(pcts.get('3p', 0.0)):.2f}%{tier_tag} 5h]){ratio_s}"
        )
    if report.get("mcp_eager_fallback_warning"):
        thr = int((report.get("thresholds") or {}).get("mcp_eager_fallback_threshold", MCP_EAGER_FALLBACK_THRESHOLD))
        mx = int(report.get("max_mcp_tool_tokens") or totals.get("max_mcp_tool_tokens") or 0)
        sessions = list(report.get("mcp_eager_fallback_sessions") or flagged.get("mcp_eager_fallback") or [])
        cids_preview = ", ".join(str(s)[:10] for s in sessions[:5])
        lines.append(
            f"WARNING:       MCP eager-fallback detected (max_mcp_tool_tokens={mx:,} > {thr:,}) "
            f"in {len(sessions)} session(s)" + (f": {cids_preview}" if cids_preview else "")
        )
    if flagged.get("cold_reprefill") or flagged.get("fixed_overhead") or flagged.get("mcp_eager_fallback"):
        lines.append(
            f"Flagged:       cold_reprefill={len(flagged.get('cold_reprefill') or [])} · "
            f"fixed_overhead={len(flagged.get('fixed_overhead') or [])} · "
            f"mcp_eager_fallback={len(flagged.get('mcp_eager_fallback') or [])}"
        )

    agents = list(report.get("agents") or [])[: max(1, int(max_agents))]
    if agents:
        lines.append("CID          Role                 Calls  NonCached  Hit%   Cold%  Fixed%  Flags")
        for a in agents:
            cid_s = str(a.get("conversation_id") or "")[:10]
            role_s = str(a.get("role") or "subagent")[:20]
            fl_s = ",".join(a.get("flags") or []) or "-"
            lines.append(
                f"{cid_s:<12} {role_s:<20} {int(a.get('calls', 0)):>5} "
                f"{int(a.get('non_cached_total', 0)):>10,} {float(a.get('cache_hit_pct', 0.0)):>5.1f} "
                f"{float(a.get('cold_cache_zero_pct', 0.0)):>6.1f} {float(a.get('fixed_overhead_pct', 0.0)):>7.1f}  {fl_s}"
            )
    return "\n".join(lines)


__all__ = [
    "COLD_CAUSES",
    "IDLE_TTL_THRESHOLD_SECONDS",
    "MCP_EAGER_FALLBACK_THRESHOLD",
    "SHORT_GAP_SUB_BUCKETS",
    "accumulate_call_pricing",
    "classify_cold_cause",
    "classify_short_gap_subcause",
    "decode_step_text",
    "empty_cold_map",
    "empty_short_gap_map",
    "has_intervening_compaction",
    "read_step_101_rows",
    "read_step_23_indices",
    "render_fleet_tokens_cli",
]
