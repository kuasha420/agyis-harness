#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness for Google Antigravity™
Taxonomy & Failure Classifier

Classifies workstation telemetry from data/telemetry.db into 4 buckets:
1. WHAT_WORKED (Clean trajectories, high tool success, fast convergence)
2. WHAT_FAILED (Errors, loops, exit codes, context cliff)
3. OPERATOR_GUIDANCE (Human-in-the-loop steering, rescue prompts)
4. HARNESS_OPPORTUNITY (Harness-level hooks, rules, and abstractions)

Generates data/reports/workstation-audit-report.md.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.telemetry.extractor import classify_intervention_category
from harness.telemetry.models import normalize_model
from harness.trajectory.health import get_scaled_step_horizon
from pipeline.audit_v2_helpers import (
    build_benign_exit_1_predicate,
    compute_lineage_split,
    get_table_columns,
    render_lineage_markdown_table,
)


_QUOTA_TOKS = (
    "resource_exhausted", "http 429", "code 429", "status 429",
    "quota exceeded", "individual quota", "exhausted your capacity", "rate limit",
)


def _compute_db_error_classification(c: sqlite3.Cursor) -> Dict[str, Any]:
    """Computes separated safety filter, 429 quota, and pre-tool hook denial metrics from telemetry.db."""
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps'")
    has_steps = c.fetchone() is not None

    safety_blocks = 0
    safety_episodes = 0
    safety_max_streak = 0
    safety_exhausted_episodes = 0
    quota_429_errors = 0
    quota_step_sids: set[str] = set()
    quota_step_turns: set[Tuple[str, int]] = set()

    if has_steps:
        c.execute("""
            SELECT session_id, step_index, step_type, status, COALESCE(content_snippet, '')
            FROM steps
            WHERE step_type = 'ERROR_MESSAGE'
               OR status = 'ERROR'
               OR step_type IN ('PLANNER_RESPONSE', 'USER_INPUT')
               OR COALESCE(tool_count, 0) > 0
            ORDER BY session_id, step_index
        """)
        cur_sid = None
        cur_streak = 0
        cur_saw_zero = False
        cur_exhausted = False
        pending_safety_planner = False
        cur_turn_idx = 0

        def _flush_ep(recovered: bool) -> None:
            nonlocal cur_streak, cur_saw_zero, cur_exhausted, safety_exhausted_episodes, pending_safety_planner
            if cur_streak > 0 and not recovered and (cur_exhausted or cur_saw_zero):
                safety_exhausted_episodes += 1
            cur_streak = 0
            cur_saw_zero = False
            cur_exhausted = False
            pending_safety_planner = False

        for sid, sidx, stype, status, snippet in c.fetchall():
            if sid != cur_sid:
                _flush_ep(recovered=False)
                cur_sid = sid
                cur_turn_idx = 0
            low = snippet.lower()
            stype_u = str(stype or "").upper()
            status_u = str(status or "").upper()
            if stype_u == "USER_INPUT":
                _flush_ep(recovered=False)
                cur_turn_idx = int(sidx or 0)
                continue
            if stype_u == "PLANNER_RESPONSE" and status_u != "ERROR":
                _flush_ep(recovered=True)
                continue
            if stype_u == "ERROR_MESSAGE" or status_u == "ERROR":
                if "content safety filter" in low:
                    if stype_u == "ERROR_MESSAGE" and pending_safety_planner:
                        pending_safety_planner = False
                    else:
                        if cur_streak == 0:
                            safety_episodes += 1
                        cur_streak += 1
                        safety_max_streak = max(safety_max_streak, cur_streak)
                        if cur_saw_zero:
                            cur_exhausted = True
                        safety_blocks += 1
                        pending_safety_planner = stype_u == "PLANNER_RESPONSE"
                    if "retries remaining: 0" in low:
                        cur_saw_zero = True
                    continue
                pending_safety_planner = False
                if any(tok in low for tok in _QUOTA_TOKS):
                    quota_429_errors += 1
                    quota_step_sids.add(str(sid))
                    quota_step_turns.add((str(sid), cur_turn_idx))
                    continue
                if cur_streak > 0 and cur_saw_zero:
                    cur_exhausted = True
            else:
                _flush_ep(recovered=True)
        _flush_ep(recovered=False)

    # Also capture HTTP 429 quota events surfaced via QUOTA_RECOVERY interventions when no
    # explicit 429 error step was recorded in that preceding turn.
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='user_interventions'")
    if c.fetchone() is not None:
        ui_cols = {r[1] for r in c.execute("PRAGMA table_info(user_interventions)").fetchall()}
        has_step = "step_index" in ui_cols
        step_expr = "step_index" if has_step else "0"
        order_expr = "step_index" if has_step else "rowid"
        c.execute(
            f"SELECT session_id, {step_expr} FROM user_interventions "
            f"WHERE intervention_type = 'QUOTA_RECOVERY' ORDER BY session_id, {order_expr}"
        )
        ui_rows = c.fetchall()
        if ui_rows:
            prev_ui_turn_by_sid: Dict[str, int] = {}
            for sid, ui_sidx in ui_rows:
                sid_s = str(sid)
                ui_step = int(ui_sidx or 0)
                prev_turn = prev_ui_turn_by_sid.get(sid_s, 0)
                has_step_429 = any(
                    t_sid == sid_s and prev_turn <= t_turn <= ui_step
                    for (t_sid, t_turn) in quota_step_turns
                )
                if not has_step_429 and (sid_s not in quota_step_sids or prev_turn > 0):
                    quota_429_errors += 1
                prev_ui_turn_by_sid[sid_s] = ui_step

    c.execute("""
        SELECT COUNT(*) FROM tool_calls
        WHERE LOWER(COALESCE(error_snippet, '')) LIKE '%tool call denied by pre-tool hook%'
    """)
    pre_tool_denials = c.fetchone()[0] or 0

    return {
        "safety_filter_blocks": safety_blocks,
        "safety_filter_episodes": safety_episodes,
        "safety_max_consecutive_streak": safety_max_streak,
        "safety_retries_exhausted_episodes": safety_exhausted_episodes,
        "quota_429_errors": quota_429_errors,
        "pre_tool_hook_denials": pre_tool_denials,
    }


def _compute_v2_breakdowns(
    c: sqlite3.Cursor,
    sess_cols: Set[str],
    interventions_breakdown: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """Computes scaled_horizon_stats, model_breakdown, intervention_breakdown, and lineage_split."""
    slug_expr = "COALESCE(s.model_slug, '')" if "model_slug" in sess_cols else "''"
    disp_expr = "COALESCE(s.model_display_name, '')" if "model_display_name" in sess_cols else "''"
    max_ctx_expr = "COALESCE(s.max_context_tokens, 256000)" if "max_context_tokens" in sess_cols else "256000"

    c.execute(f"""
        WITH sess_tc AS (
            SELECT session_id,
                   COUNT(*) as tc_total,
                   SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END) as tc_errors
            FROM tool_calls
            GROUP BY session_id
        ),
        sess_int AS (
            SELECT session_id, COUNT(*) as ui_cnt
            FROM user_interventions
            GROUP BY session_id
        )
        SELECT COALESCE(s.model, 'Unknown'), {slug_expr}, {disp_expr},
               COALESCE(s.total_steps, 0), {max_ctx_expr},
               COALESCE(st.tc_total, COALESCE(s.tool_call_count, 0)),
               COALESCE(st.tc_errors, 0),
               COALESCE(si.ui_cnt, 0)
        FROM sessions s
        LEFT JOIN sess_tc st ON s.session_id = st.session_id
        LEFT JOIN sess_int si ON s.session_id = si.session_id
    """)
    horizon_agg: Dict[str, Dict[str, Any]] = {}
    model_agg: Dict[str, Dict[str, Any]] = {}

    for raw_m, m_slug, m_disp, steps, max_ctx, tc_tot, tc_err, ui_cnt in c.fetchall():
        info = normalize_model(raw_m, model_slug=m_slug or None, model_display_name=m_disp or None)
        eff_ctx = int(max_ctx or 0) or info.context_window_tokens or 256_000
        tier = "1M" if eff_ctx >= 1_000_000 else ("512k" if eff_ctx == 512_000 else "256k")
        horizon = get_scaled_step_horizon(eff_ctx)

        hb = horizon_agg.setdefault(tier, {
            "tier": tier, "horizon": horizon, "sessions": 0,
            "exceeding_horizon_sessions": 0, "total_steps": 0,
            "total_errors": 0, "total_interventions": 0,
        })
        hb["sessions"] += 1
        if steps >= horizon:
            hb["exceeding_horizon_sessions"] += 1
        hb["total_steps"] += steps
        hb["total_errors"] += tc_err
        hb["total_interventions"] += ui_cnt

        mb = model_agg.setdefault(info.canonical_model, {
            "canonical_model": info.canonical_model,
            "family": info.family,
            "attribution_status": info.attribution_status,
            "context_window_tokens": info.context_window_tokens,
            "sessions": 0, "total_steps": 0, "total_tool_calls": 0,
            "total_errors": 0, "total_interventions": 0,
        })
        mb["sessions"] += 1
        mb["total_steps"] += steps
        mb["total_tool_calls"] += tc_tot
        mb["total_errors"] += tc_err
        mb["total_interventions"] += ui_cnt

    scaled_horizon_stats: List[Dict[str, Any]] = []
    for tier in ("256k", "512k", "1M"):
        if tier in horizon_agg:
            hb = horizon_agg[tier]
            sc = hb["sessions"] or 1
            scaled_horizon_stats.append({
                "tier": tier, "horizon": hb["horizon"], "sessions": hb["sessions"],
                "exceeding_horizon_sessions": hb["exceeding_horizon_sessions"],
                "exceeding_horizon_pct": round(hb["exceeding_horizon_sessions"] * 100.0 / sc, 2),
                "avg_steps": round(hb["total_steps"] / sc, 1),
                "avg_errors": round(hb["total_errors"] / sc, 2),
                "avg_interventions": round(hb["total_interventions"] / sc, 2),
            })

    model_breakdown: List[Dict[str, Any]] = []
    for mb in sorted(model_agg.values(), key=lambda x: x["sessions"], reverse=True):
        mb["error_rate_pct"] = round((mb["total_errors"] / (mb["total_tool_calls"] or 1)) * 100.0, 2)
        mb["intervention_rate_pct"] = round((mb["total_interventions"] / (mb["total_steps"] or 1)) * 100.0, 2)
        model_breakdown.append(mb)

    collab_cnt = sum(x["count"] for x in interventions_breakdown if classify_intervention_category(x["type"]) == "collaborative")
    corr_cnt = sum(x["count"] for x in interventions_breakdown if classify_intervention_category(x["type"]) == "corrective")
    tot_int = collab_cnt + corr_cnt
    intervention_breakdown = {
        "total": tot_int,
        "collaborative_count": collab_cnt,
        "collaborative_pct": round(collab_cnt * 100.0 / tot_int, 2) if tot_int else 0.0,
        "corrective_count": corr_cnt,
        "corrective_pct": round(corr_cnt * 100.0 / tot_int, 2) if tot_int else 0.0,
        "by_type": interventions_breakdown,
    }
    lineage_split = compute_lineage_split(c, sess_cols, include_median=True)
    return scaled_horizon_stats, model_breakdown, intervention_breakdown, lineage_split


def _compute_exit_code_1_breakdown(c: sqlite3.Cursor, has_cmd_cat: bool) -> Dict[str, Any]:
    """Computes forensic breakdown of run_command exit code 1 failures."""
    c.execute("SELECT COUNT(*) FROM tool_calls WHERE tool_name = 'run_command' AND exit_code = 1")
    total_ec1 = c.fetchone()[0] or 0

    benign_pred = build_benign_exit_1_predicate(has_cmd_cat)
    c.execute(f"""
        SELECT COUNT(*) FROM tool_calls
        WHERE tool_name = 'run_command' AND exit_code = 1
          AND COALESCE(error_snippet, '') NOT LIKE '%SyntaxError%'
          AND COALESCE(error_snippet, '') NOT LIKE '%Traceback%'
          AND {benign_pred}
    """)
    ec1_grep_diff = c.fetchone()[0] or 0

    c.execute("""
        SELECT COUNT(*) FROM tool_calls
        WHERE tool_name = 'run_command' AND exit_code = 1
          AND error_snippet LIKE '%f-string expression part cannot include a backslash%'
    """)
    ec1_fstring_bs = c.fetchone()[0] or 0

    c.execute("""
        SELECT COUNT(*) FROM tool_calls
        WHERE tool_name = 'run_command' AND exit_code = 1
          AND error_snippet LIKE '%SyntaxError%'
    """)
    ec1_syntax_total = c.fetchone()[0] or 0

    c.execute("""
        SELECT COUNT(*) FROM tool_calls
        WHERE tool_name = 'run_command' AND exit_code = 1
          AND (error_snippet LIKE '%Traceback%' AND error_snippet NOT LIKE '%SyntaxError%')
    """)
    ec1_traceback = c.fetchone()[0] or 0

    ec1_other = max(0, total_ec1 - (ec1_grep_diff + ec1_syntax_total + ec1_traceback))
    return {
        "total": total_ec1,
        "grep_diff_benign": ec1_grep_diff,
        "benign_exit_1_count": ec1_grep_diff,
        "grep_diff_pct": round(ec1_grep_diff * 100.0 / total_ec1, 2) if total_ec1 else 0,
        "python_syntax_total": ec1_syntax_total,
        "python_syntax_pct": round(ec1_syntax_total * 100.0 / total_ec1, 2) if total_ec1 else 0,
        "fstring_backslash": ec1_fstring_bs,
        "fstring_backslash_pct": round(ec1_fstring_bs * 100.0 / total_ec1, 2) if total_ec1 else 0,
        "python_traceback": ec1_traceback,
        "python_traceback_pct": round(ec1_traceback * 100.0 / total_ec1, 2) if total_ec1 else 0,
        "other_cli": ec1_other,
        "other_cli_pct": round(ec1_other * 100.0 / total_ec1, 2) if total_ec1 else 0,
    }


def run_classification_audit(db_path: Path) -> Dict[str, Any]:
    conn = sqlite3.connect(db_path)
    try:
        c = conn.cursor()
        sess_cols = get_table_columns(c, "sessions")
        tc_cols = get_table_columns(c, "tool_calls")
        has_cmd_cat = "command_category" in tc_cols

        # Reconciled high-level stats (compute tool counts/errors directly from tool_calls)
        c.execute("SELECT COUNT(*), COALESCE(SUM(total_steps), 0) FROM sessions")
        sess_cnt, total_steps = c.fetchone()
        c.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END), 0) FROM tool_calls")
        total_tools, total_errors = c.fetchone()
        c.execute("SELECT COUNT(*) FROM user_interventions")
        total_interventions = c.fetchone()[0] or 0

        # Tool stats
        c.execute("""
            SELECT tool_name, COUNT(*) as total,
                   SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END) as fails,
                   ROUND(SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1.0 ELSE 0 END) * 100.0 / COUNT(*), 2) as fail_pct
            FROM tool_calls
            GROUP BY tool_name
            ORDER BY fails DESC, total DESC
        """)
        tool_stats = [
            {"tool": r[0], "total": r[1], "fails": r[2], "fail_rate_pct": r[3]}
            for r in c.fetchall()
        ]

        # Command exit codes
        c.execute("""
            SELECT exit_code, COUNT(*) as cnt
            FROM tool_calls
            WHERE tool_name = 'run_command' AND (status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0))
            GROUP BY exit_code
            ORDER BY cnt DESC
            LIMIT 10
        """)
        exit_codes = [{"exit_code": r[0], "count": r[1]} for r in c.fetchall()]

        # Forensic breakdown of Exit Code 1
        exit_code_1_breakdown = _compute_exit_code_1_breakdown(c, has_cmd_cat)
        ec1_grep_diff = exit_code_1_breakdown["benign_exit_1_count"]

        # Keep truncated_output_false_errors strictly disjoint from benign_exit_1_count
        # so overlapping rows are never double-subtracted from adjusted_tool_errors.
        benign_pred = build_benign_exit_1_predicate(has_cmd_cat)
        c.execute(f"""
            SELECT COUNT(*) FROM tool_calls
            WHERE (status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0))
              AND error_snippet LIKE 'The tool''s output was truncated%'
              AND NOT (
                  tool_name = 'run_command' AND exit_code = 1
                  AND COALESCE(error_snippet, '') NOT LIKE '%SyntaxError%'
                  AND COALESCE(error_snippet, '') NOT LIKE '%Traceback%'
                  AND {benign_pred}
              )
        """)
        truncated_false_errors = c.fetchone()[0] or 0

        # Loop candidates by tool
        c.execute("""
            SELECT tool_name, COUNT(*) as cnt
            FROM tool_calls
            WHERE is_loop_candidate = 1
            GROUP BY tool_name
            ORDER BY cnt DESC
        """)
        loops_by_tool = [{"tool": r[0], "loop_calls": r[1]} for r in c.fetchall()]

        # Context cliff / session depth using reconciled tool_calls error counts
        c.execute("""
            WITH sess_err AS (
                SELECT session_id,
                       SUM(CASE WHEN status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END) as tc_errors
                FROM tool_calls
                GROUP BY session_id
            ),
            sess_int AS (
                SELECT session_id, COUNT(*) as ui_cnt
                FROM user_interventions
                GROUP BY session_id
            )
            SELECT
                CASE
                    WHEN COALESCE(s.total_steps, 0) BETWEEN 0 AND 10 THEN '1-10 steps'
                    WHEN s.total_steps BETWEEN 11 AND 50 THEN '11-50 steps'
                    WHEN s.total_steps BETWEEN 51 AND 200 THEN '51-200 steps'
                    WHEN s.total_steps BETWEEN 201 AND 499 THEN '201-499 steps'
                    WHEN s.total_steps BETWEEN 500 AND 999 THEN '500-999 steps'
                    ELSE '1000+ steps'
                END as step_bucket,
                COUNT(*) as session_count,
                ROUND(AVG(COALESCE(s.total_steps, 0)), 1) as avg_steps,
                ROUND(AVG(COALESCE(se.tc_errors, 0)), 2) as avg_errors,
                ROUND(AVG(COALESCE(si.ui_cnt, 0)), 2) as avg_interventions
            FROM sessions s
            LEFT JOIN sess_err se ON s.session_id = se.session_id
            LEFT JOIN sess_int si ON s.session_id = si.session_id
            GROUP BY step_bucket
            ORDER BY MIN(COALESCE(s.total_steps, 0)) ASC
        """)
        depth_stats = [
            {
                "bucket": r[0],
                "sessions": r[1],
                "avg_steps": r[2],
                "avg_errors": r[3],
                "avg_interventions": r[4],
            }
            for r in c.fetchall()
        ]

        # Clean sessions (>= 20 steps, <= 1 error, 0 interventions)
        c.execute("""
            SELECT session_id, total_steps, tool_call_count, model, workspace_path
            FROM sessions
            WHERE COALESCE(tool_error_count, 0) <= 1 AND COALESCE(intervention_count, 0) = 0 AND COALESCE(total_steps, 0) >= 20
            ORDER BY total_steps DESC
            LIMIT 10
        """)
        clean_sessions = [
            {"session_id": r[0], "steps": r[1], "tools": r[2], "model": r[3], "workspace": r[4]}
            for r in c.fetchall()
        ]

        # Interventions breakdown
        c.execute("""
            SELECT intervention_type, COUNT(*) as cnt
            FROM user_interventions
            GROUP BY intervention_type
            ORDER BY cnt DESC
        """)
        interventions_breakdown = [{"type": r[0], "count": r[1]} for r in c.fetchall()]

        # Frequent failing commands
        c.execute("""
            SELECT command_line, exit_code, COUNT(*) as cnt
            FROM tool_calls
            WHERE tool_name = 'run_command' AND (status != 'SUCCESS' OR (exit_code IS NOT NULL AND exit_code != 0))
              AND command_line IS NOT NULL
            GROUP BY command_line
            ORDER BY cnt DESC
            LIMIT 10
        """)
        failing_cmds = [{"command": r[0], "exit_code": r[1], "occurrences": r[2]} for r in c.fetchall()]
        error_classification = _compute_db_error_classification(c)
        scaled_horizon_stats, model_breakdown, intervention_breakdown, lineage_split = _compute_v2_breakdowns(
            c, sess_cols, interventions_breakdown,
        )
    finally:
        conn.close()

    adjusted_errors = max(0, total_errors - ec1_grep_diff - truncated_false_errors)
    return {
        "overview": {
            "total_sessions": sess_cnt,
            "total_steps": total_steps,
            "total_tool_calls": total_tools,
            "total_tool_errors": total_errors,
            "benign_exit_1_count": ec1_grep_diff,
            "truncated_output_false_errors": truncated_false_errors,
            "adjusted_tool_errors": adjusted_errors,
            "adjusted_fail_rate_pct": round((adjusted_errors / total_tools) * 100, 2) if total_tools else 0,
            "total_interventions": total_interventions,
            "overall_tool_error_rate_pct": round((total_errors / total_tools) * 100, 2) if total_tools else 0,
            "overall_session_intervention_rate": round(total_interventions / sess_cnt, 2) if sess_cnt else 0,
        },
        "tool_stats": tool_stats,
        "exit_codes": exit_codes,
        "loops_by_tool": loops_by_tool,
        "depth_stats": depth_stats,
        "scaled_horizon_stats": scaled_horizon_stats,
        "model_breakdown": model_breakdown,
        "intervention_breakdown": intervention_breakdown,
        "lineage_split": lineage_split,
        "clean_sessions": clean_sessions,
        "interventions": interventions_breakdown,
        "failing_commands": failing_cmds,
        "exit_code_1_breakdown": exit_code_1_breakdown,
        "error_classification": error_classification,
    }


def _render_v2_markdown_sections(audit: Dict[str, Any]) -> str:
    """Renders v2 intervention, scaled horizon, canonical model, and lineage sections."""
    md = ""
    ib = audit.get("intervention_breakdown") or {}
    if ib:
        md += (
            f"\n- **Collaborative HITL**: **{ib.get('collaborative_count', 0):,}** ({ib.get('collaborative_pct', 0)}%)"
            f" | **Corrective Interventions**: **{ib.get('corrective_count', 0):,}** ({ib.get('corrective_pct', 0)}%)\n"
        )

    sh_stats = audit.get("scaled_horizon_stats") or []
    if sh_stats:
        md += "\n#### Scaled Context Horizon (`256k` / `512k` / `1M`)\n"
        md += "| Window Tier | Step Horizon | Sessions | Exceeding Horizon | Avg Steps | Avg Errors | Avg Interventions |\n"
        md += "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
        for sh in sh_stats:
            md += (
                f"| `{sh['tier']}` | {sh['horizon']} | {sh['sessions']:,} | "
                f"{sh['exceeding_horizon_sessions']:,} ({sh['exceeding_horizon_pct']}%) | "
                f"{sh['avg_steps']} | {sh['avg_errors']} | {sh['avg_interventions']} |\n"
            )

    m_bd = audit.get("model_breakdown") or []
    if m_bd:
        md += "\n#### Canonical Model Breakdown\n"
        md += "| Canonical Model | Family | Sessions | Steps | Tool Calls | Errors | Error % | Interventions |\n"
        md += "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
        for mb in m_bd[:15]:
            md += (
                f"| `{mb['canonical_model']}` | `{mb['family']}` | {mb['sessions']:,} | {mb['total_steps']:,} | "
                f"{mb['total_tool_calls']:,} | {mb['total_errors']:,} | {mb['error_rate_pct']}% | {mb['total_interventions']:,} |\n"
            )

    lin = audit.get("lineage_split") or {}
    if lin:
        md += "\n#### Root vs. Subagent Lineage Split\n"
        md += "\n".join(render_lineage_markdown_table(lin, include_median=True)) + "\n"
    return md


def generate_markdown_report(audit: Dict[str, Any], output_path: Path) -> None:
    overview = audit["overview"]
    tool_stats = audit["tool_stats"]
    exit_codes = audit["exit_codes"]
    loops = audit["loops_by_tool"]
    depth_stats = audit["depth_stats"]
    interventions = audit["interventions"]
    clean_sessions = audit.get("clean_sessions", [])
    total_err = overview["total_tool_errors"] or 0
    total_int = overview["total_interventions"] or 0
    run_cmd_stat = next((t for t in tool_stats if t["tool"] == "run_command"), {"fails": 0})
    run_cmd_fails = run_cmd_stat["fails"]
    run_cmd_share = round(run_cmd_fails * 100.0 / total_err, 1) if total_err else 0.0
    by_bucket = {d["bucket"]: d for d in depth_stats}
    b_low = by_bucket.get("1-10 steps", {})
    high_buckets = [by_bucket[b] for b in ("201-499 steps", "500-999 steps", "1000+ steps") if b in by_bucket]
    if high_buckets:
        tot_hi_sess = sum(b.get("sessions", 0) for b in high_buckets)
        b_high = {
            "sessions": tot_hi_sess,
            "avg_errors": round(sum(b.get("avg_errors", 0) * b.get("sessions", 0) for b in high_buckets) / max(tot_hi_sess, 1), 2),
            "avg_interventions": round(sum(b.get("avg_interventions", 0) * b.get("sessions", 0) for b in high_buckets) / max(tot_hi_sess, 1), 2),
        }
    else:
        b_high = by_bucket.get("200+ steps", {})

    md = f"""<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# 📊 Workstation Empirical Telemetry & Audit Report
**Project**: Agyis Harness for Google Antigravity™ (`agyis-harness`)  
**Publisher**: Purrfect Software Limited (PSL)  
**License**: Apache-2.0  
**Generated At**: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}  
**Data Source**: Reconciled workstation telemetry in `data/telemetry.db`

---

## Executive Summary

An empirical audit of **{overview['total_sessions']:,} developer sessions** was conducted using `agyis-harness`.

| Metric | Empirical Value | Significance |
| :--- | :--- | :--- |
| **Total Sessions Audited** | **{overview['total_sessions']:,}** | Reconciled empirical baseline across IDE and CLI surfaces. |
| **Total Trajectory Steps** | **{overview['total_steps']:,}** | Deep step-by-step telemetry covering planning, coding, and debugging. |
| **Total Tool Executions** | **{overview['total_tool_calls']:,}** | Deduplicated tool executions across file systems, terminals, and MCP. |
| **Tool Failures Encountered** | **{total_err:,}** ({overview['overall_tool_error_rate_pct']}%) | Reconciled directly from `tool_calls` failure and exit-code status (Adjusted excluding {overview.get('benign_exit_1_count', 0):,} benign exit-1 and {overview.get('truncated_output_false_errors', 0):,} truncated-output false errors: **{overview.get('adjusted_tool_errors', total_err):,}** / {overview.get('adjusted_fail_rate_pct', overview['overall_tool_error_rate_pct'])}%). |
| **Human Operator Interventions** | **{total_int:,}** ({overview['overall_session_intervention_rate']} / session) | Direct steering, confirmations, corrections, or rescue prompts. |
| **Repeated Tool Loop Calls** | **{sum(l['loop_calls'] for l in loops):,}** | Redundant consecutive identical tool calls consuming context. |

---

## 🔬 The Empirical Taxonomy: 4 Operational Buckets

### 🟢 1. WHAT WORKED (High-Fidelity Autonomous Trajectories)
- **Clean Autonomous Sessions (`>= 20` steps, `<= 1` error, `0` interventions)**: **{len(clean_sessions)}** top-depth sample sessions tracked cleanly.
"""
    for t in [x for x in tool_stats if x["total"] >= 10 and x["fail_rate_pct"] <= 5.0][:4]:
        success_pct = round(100.0 - float(t["fail_rate_pct"] or 0.0), 1)
        md += f"- **`{t['tool']}`**: **{success_pct}% success rate** across **{t['total']:,}** calls ({t['fails']:,} failures).\n"

    md += f"""
---

### 🔴 2. WHAT FAILED (Mechanistic & Operational Breakdowns)

#### Top Failing Tools Breakdown
| Tool Name | Total Calls | Failures | Failure Rate (%) | Primary Failure Mode |
| :--- | :--- | :--- | :--- | :--- |
"""

    for t in tool_stats[:8]:
        primary_reason = "Exit code != 0, command not found, SSH timeout" if t['tool'] == "run_command" else (
            "Syntax / pattern mismatch" if t['tool'] in ("grep_search", "run_command") else (
                "Task ID invalid or expired" if t['tool'] == "manage_task" else "Schema / target error"
            )
        )
        md += f"| `{t['tool']}` | {t['total']:,} | {t['fails']:,} | {t['fail_rate_pct']}% | {primary_reason} |\n"

    md += f"""
#### Exit Code Distribution for `run_command` ({run_cmd_fails:,} Total Failures)
The terminal tool (`run_command`) accounts for **{run_cmd_share}%** of all reconciled tool failures ({run_cmd_fails:,} / {total_err:,}).
"""
    for ec in exit_codes[:7]:
        desc = "General error (test failure, git diff grep non-zero, process failure)" if ec['exit_code'] == 1 else (
            "Misuse of shell built-ins or CLI syntax" if ec['exit_code'] == 2 else (
                "Command not found (`PATH` issues, uninstalled binary)" if ec['exit_code'] == 127 else (
                    "SSH / remote node connection failure or remote host unreachable" if ec['exit_code'] == 255 else (
                        "Invalid git argument / fatal repository error" if ec['exit_code'] == 128 else f"Process exit code {ec['exit_code']}"
                    )
                )
            )
        )
        md += f"- **Exit Code {ec['exit_code']}** ({ec['count']:,} occurrences): {desc}\n"

    ec1 = audit.get("exit_code_1_breakdown", {})
    if ec1:
        md += f"""
##### Forensic Sub-Distribution of Exit Code 1 ({ec1.get('total', 0):,} Total Occurrences)
| Failure Sub-Category | Occurrences | % of Exit Code 1 | Root Cause & Mitigation |
| :--- | :--- | :--- | :--- |
| **Grep / Diff Pattern No-Match** | {ec1.get('grep_diff_benign', 0):,} | {ec1.get('grep_diff_pct', 0)}% | Benign zero-match exits; mitigated by PreToolUse `\\|\\| [ $? -eq 1 ]` sanitization |
| **Python Syntax Errors** | {ec1.get('python_syntax_total', 0):,} | {ec1.get('python_syntax_pct', 0)}% | Parsing failures in `python3 -c` (includes {ec1.get('fstring_backslash', 0)} f-string backslash errors); mitigated by CPython >= 3.12 |
| **Python Runtime Tracebacks** | {ec1.get('python_traceback', 0):,} | {ec1.get('python_traceback_pct', 0)}% | Unhandled exceptions and missing library imports in inline scripts |
| **Other CLI / Build Failures** | {ec1.get('other_cli', 0):,} | {ec1.get('other_cli_pct', 0)}% | Test suite failures, compile errors, linter violations |
"""

    err_cls = audit.get("error_classification") or {}
    if err_cls:
        md += f"""
#### Model Error & Output Safety Classifier Breakdown
- **Output Safety Classifier Blocks**: **{err_cls.get('safety_filter_blocks', 0):,}** ({err_cls.get('safety_filter_episodes', 0):,} episodes, max streak **{err_cls.get('safety_max_consecutive_streak', 0)}**, exhausted **{err_cls.get('safety_retries_exhausted_episodes', 0)}**)
- **Quota / HTTP 429 Errors**: **{err_cls.get('quota_429_errors', 0):,}**
- **Pre-Tool Hook Denials**: **{err_cls.get('pre_tool_hook_denials', 0):,}**
"""

    md += f"""
#### Tool Thrashing & Loop Traps ({sum(l['loop_calls'] for l in loops):,} Occurrences)
Redundant consecutive tool calls on identical arguments:
"""
    for l in loops[:6]:
        md += f"- **`{l['tool']}`**: **{l['loop_calls']:,} repeated calls**.\n"

    md += """
#### The Context Cliff: Trajectory Length vs Error Escalation
"""
    for d in depth_stats:
        md += f"- **{d['bucket']}** ({d['sessions']:,} sessions): Avg Errors = **{d['avg_errors']}**, Avg Operator Interventions = **{d['avg_interventions']}**\n"

    md += f"""
> [!CAUTION]
> **Measured 200+ Step Scaling**: At `200+ steps` ({b_high.get('sessions', 0):,} sessions), average errors reach **{b_high.get('avg_errors', 0)}/session** and operator interventions reach **{b_high.get('avg_interventions', 0)}/session** (compared to **{b_low.get('avg_errors', 0)}** errors and **{b_low.get('avg_interventions', 0)}** interventions in `1-10 steps`).

---

### 🟡 3. OPERATOR GUIDANCE (Human-in-the-Loop Interventions)

Across **{overview['total_sessions']:,} sessions**, human operators intervened **{total_int:,} times**:
"""
    for it in interventions:
        pct = round(it['count'] * 100.0 / total_int, 1) if total_int else 0.0
        md += f"- **`{it['type']}`**: **{it['count']:,}** occurrences ({pct}%)\n"

    md += _render_v2_markdown_sections(audit)

    md += """
---

### 🚀 4. HARNESS OPPORTUNITIES (Actionable Safeguards in `agyis-harness`)

1. **`PreToolUse` Anti-Loop Guard**: Intercept consecutive identical `read_file` or `run_command` thrashing before context is wasted.
2. **`PreToolUse` Pre-flight Command Validator**: Normalize benign non-zero probes (`grep`/`diff`) and guard missing toolchain binaries.
3. **`PostToolUse` Output Truncator**: Compact tool outputs exceeding 2KB (`run_command`) / 32KB (`read_file`) while preserving full failure diagnostics.
4. **Remote Execution Wrapper (`agyis remote`)**: ControlMaster SSH multiplexing and login-shell promotion.
"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(md, encoding="utf-8")
    print(f"[✓] Generated empirical audit report: {output_path}")


def main(argv: Optional[List[str]] = None) -> None:
    from harness.telemetry.config import resolve_db_path

    parser = argparse.ArgumentParser(description="Classify failure modes and generate audit report.")
    parser.add_argument("--db", default=str(resolve_db_path(must_exist=False)), help="Path to SQLite database")
    parser.add_argument("--output", "-o", default="data/reports/workstation-audit-report.md", help="Path to output markdown report")
    parser.add_argument("--json-out", default="data/classified_failures.json", help="Path to output structured JSON")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Error: Database {db_path} does not exist. Run extract_transcripts.py first.")
        return

    audit = run_classification_audit(db_path)

    # Save JSON
    json_path = Path(args.json_out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    # Save Markdown Report
    md_path = Path(args.output)
    generate_markdown_report(audit, md_path)

    print("=" * 70)
    print(" 🎯 AUDIT REPORT GENERATED SUCCESSFULLY")
    print("=" * 70)
    print(f"Total Sessions Audited:        {audit['overview']['total_sessions']}")
    print(f"Total Steps Audited:           {audit['overview']['total_steps']:,}")
    print(f"Total Tool Calls:              {audit['overview']['total_tool_calls']:,}")
    print(f"Top Failing Tool:              {audit['tool_stats'][0]['tool']} ({audit['tool_stats'][0]['fails']} failures)")
    print(f"Markdown Report:               {md_path}")
    print(f"Structured JSON:               {json_path}")
    print("=" * 70)


if __name__ == "__main__":
    main()
