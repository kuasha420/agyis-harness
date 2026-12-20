# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared Audit Pipeline v2 SQL and Markdown helpers for pipeline/ analyzers."""

from __future__ import annotations

import sqlite3
import statistics
from typing import Any, Dict, List, Set


def get_table_columns(cur: sqlite3.Cursor, table_name: str) -> Set[str]:
    """Returns the set of column names present on a SQLite table."""
    cur.execute(f"PRAGMA table_info({table_name})")
    return {r[1] for r in cur.fetchall()}


def build_benign_exit_1_predicate(has_cmd_cat: bool, table_alias: str = "") -> str:
    """Builds the SQL predicate matching benign grep/rg/diff/sanitized exit-1 commands."""
    p = f"{table_alias}." if table_alias else ""
    cat_clause = f"{p}command_category = 'grep_search' OR " if has_cmd_cat else ""
    cmd_raw = f"COALESCE({p}command_line, '')"
    # Normalize command boundaries to ';' so grep/rg/diff never match substrings
    # inside words (e.g., 'arg ', 'org ') or filenames (e.g., 'test_diff.py').
    cmd_norm = (
        "REPLACE(REPLACE(REPLACE("
        "';' || LOWER(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE("
        "REPLACE(REPLACE(REPLACE("
        f"{cmd_raw}, char(13), ' '), char(10), ';'), char(9), ' '), "
        "'&&', ';'), '||', ';'), '|', ';'), ';  ', ';'), '; ', ';'), '; ', ';')) || ';', "
        "';\"', ';'), \";'\", ';'), ';pager=cat ', ';')"
    )
    return (
        f"(({cat_clause}"
        f"{cmd_raw} LIKE '%|| [ $? -eq 1 ]%' "
        f"OR {cmd_norm} LIKE '%;grep %' OR {cmd_norm} LIKE '%;grep;%' OR {cmd_norm} LIKE '%/grep %' "
        f"OR {cmd_norm} LIKE '%;egrep %' OR {cmd_norm} LIKE '%;fgrep %' "
        f"OR {cmd_norm} LIKE '%;rg %' OR {cmd_norm} LIKE '%;rg;%' OR {cmd_norm} LIKE '%/rg %' "
        f"OR {cmd_norm} LIKE '%;diff %' OR {cmd_norm} LIKE '%/diff %' "
        f"OR {cmd_norm} LIKE '%;git diff %' OR {cmd_norm} LIKE '%/git diff %' "
        f"OR {cmd_norm} LIKE '%;git grep %' OR {cmd_norm} LIKE '%/git grep %') "
        f"AND LOWER({cmd_raw}) NOT LIKE '%--exit-code%')"
    )


def compute_lineage_split(
    cur: sqlite3.Cursor,
    sess_cols: Set[str],
    *,
    include_median: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Computes Root vs. Subagent session, step, tool-error, and intervention splits."""
    sub_expr = "COALESCE(s.is_subagent, 0)" if "is_subagent" in sess_cols else "0"
    parent_expr = "COALESCE(s.parent_conversation_id, '')" if "parent_conversation_id" in sess_cols else "''"
    depth_expr = "COALESCE(s.nesting_depth, 0)" if "nesting_depth" in sess_cols else "0"

    cur.execute(
        f"""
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
        SELECT CASE WHEN ({sub_expr} = 1 OR {parent_expr} != '' OR {depth_expr} > 0)
                    THEN 'subagent' ELSE 'root' END as ltype,
               COALESCE(s.total_steps, 0),
               COALESCE(st.tc_total, COALESCE(s.tool_call_count, 0)),
               COALESCE(st.tc_errors, COALESCE(s.tool_error_count, 0)),
               COALESCE(si.ui_cnt, COALESCE(s.intervention_count, 0))
        FROM sessions s
        LEFT JOIN sess_tc st ON s.session_id = st.session_id
        LEFT JOIN sess_int si ON s.session_id = si.session_id
        """
    )

    agg: Dict[str, Dict[str, Any]] = {
        k: {
            "sessions": 0, "steps_list": [], "total_steps": 0,
            "total_tool_calls": 0, "total_errors": 0, "total_interventions": 0,
        }
        for k in ("root", "subagent")
    }
    for ltype, steps, tc_tot, tc_err, ui_cnt in cur.fetchall():
        b = agg[ltype]
        b["sessions"] += 1
        if include_median:
            b["steps_list"].append(steps)
        b["total_steps"] += steps
        b["total_tool_calls"] += tc_tot
        b["total_errors"] += tc_err
        b["total_interventions"] += ui_cnt

    out: Dict[str, Dict[str, Any]] = {}
    for lkey, b in agg.items():
        sc = b["sessions"]
        tc = b["total_tool_calls"]
        entry: Dict[str, Any] = {
            "sessions": sc,
            "total_steps": b["total_steps"],
            "avg_steps": round(b["total_steps"] / sc, 1) if sc else 0.0,
            "total_tool_calls": tc,
            "total_errors": b["total_errors"],
            "error_rate_pct": round(b["total_errors"] * 100.0 / tc, 2) if tc else 0.0,
            "total_interventions": b["total_interventions"],
            "avg_interventions": round(b["total_interventions"] / sc, 2) if sc else 0.0,
        }
        if include_median:
            entry["median_steps"] = (
                round(float(statistics.median(b["steps_list"])), 1) if b["steps_list"] else 0.0
            )
        out[lkey] = entry
    return out


def render_lineage_markdown_table(
    lineage_split: Dict[str, Dict[str, Any]],
    *,
    include_median: bool = False,
) -> List[str]:
    """Renders a Markdown table summarizing Root vs. Subagent lineage metrics."""
    if include_median:
        lines = [
            "| Lineage | Sessions | Avg Steps | Median Steps | Tool Calls | Errors | Error % | Avg Interventions |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for lkey in ("root", "subagent"):
            lv = lineage_split.get(lkey, {})
            lines.append(
                f"| `{lkey}` | {lv.get('sessions', 0):,} | {lv.get('avg_steps', 0)} | {lv.get('median_steps', 0)} | "
                f"{lv.get('total_tool_calls', 0):,} | {lv.get('total_errors', 0):,} | "
                f"{lv.get('error_rate_pct', 0)}% | {lv.get('avg_interventions', 0)} |"
            )
        return lines

    lines = [
        "| Lineage | Sessions | Avg Steps | Tool Calls | Errors | Error % | Interventions |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for lkey in ("root", "subagent"):
        lv = lineage_split.get(lkey, {})
        lines.append(
            f"| `{lkey}` | {lv.get('sessions', 0):,} | {lv.get('avg_steps', 0)} | "
            f"{lv.get('total_tool_calls', 0):,} | {lv.get('total_errors', 0):,} | "
            f"{lv.get('error_rate_pct', 0)}% | {lv.get('total_interventions', 0):,} |"
        )
    return lines
