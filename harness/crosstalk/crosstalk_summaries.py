# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Read-Only Crosstalk Summaries DB Query & Projection Helpers.

Leaf helper module extracted from `crosstalk_db.py` to keep complexity and
module line counts within AFF bounds.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

_DESIRED_SUMMARY_COLS: Tuple[str, ...] = (
    "conversation_id", "title", "preview", "step_count", "last_modified_time",
    "workspace_uris", "status", "source", "project_id", "agent_name",
    "parent_conversation_id", "nesting_depth", "not_fully_idle", "killed",
    "last_user_input_time", "last_user_input_step_index", "app_data_dir", "group_id",
)


def load_parents_map(conn: sqlite3.Connection, tables: Set[str]) -> Dict[str, str]:
    """Loads {conversation_id: parent_id} from conversation_parents if present."""
    parents_map: Dict[str, str] = {}
    if "conversation_parents" not in tables:
        return parents_map
    p_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_parents)").fetchall()}
    if "conversation_id" in p_cols and "parent_id" in p_cols:
        for cid_val, pid_val in conn.execute("SELECT conversation_id, parent_id FROM conversation_parents").fetchall():
            if cid_val and pid_val:
                parents_map[str(cid_val).strip()] = str(pid_val).strip()
    return parents_map


def query_fts_ids(
    conn: sqlite3.Connection,
    tables: Set[str],
    raw_query: Optional[str],
    q_lower: str,
    limit: int,
    build_fts5_fn: Callable[[str], Optional[str]],
) -> Set[str]:
    """Queries conversations_fts for matching conversation IDs when available."""
    if not q_lower or not raw_query or "conversations_fts" not in tables:
        return set()
    fts_expr = build_fts5_fn(raw_query.strip())
    if not fts_expr:
        return set()
    try:
        fts_rows = conn.execute(
            "SELECT DISTINCT conversation_id FROM conversations_fts WHERE conversations_fts MATCH ? LIMIT ?",
            (fts_expr, max(limit * 10, 1000)),
        ).fetchall()
        return {str(r[0]).strip() for r in fts_rows if r and r[0]}
    except sqlite3.OperationalError:
        return set()


def build_summaries_where(
    cols: Set[str],
    *,
    project_id: Optional[str],
    parent_conversation_id: Optional[str],
    include_children: bool,
    parents_map: Dict[str, str],
    q_lower: str,
    fts_ids: Set[str],
) -> Tuple[str, List[Any]]:
    """Builds parameterized SQLite WHERE clauses for conversation_summaries pushdown."""
    clauses: List[str] = []
    params: List[Any] = []

    if project_id and project_id.strip() and "project_id" in cols:
        clauses.append("LOWER(TRIM(COALESCE(project_id, ''))) = ?")
        params.append(project_id.strip().lower())

    if parent_conversation_id is not None and "parent_conversation_id" in cols:
        p_target = parent_conversation_id.strip()
        if not p_target:
            clauses.append("TRIM(COALESCE(parent_conversation_id, '')) = ''")
        else:
            map_children = sorted(c for c, pid in parents_map.items() if pid == p_target)
            if not map_children:
                clauses.append("TRIM(COALESCE(parent_conversation_id, '')) = ?")
                params.append(p_target)
            elif len(map_children) <= 400:
                ph = ", ".join("?" for _ in map_children)
                clauses.append(f"(TRIM(COALESCE(parent_conversation_id, '')) = ? OR conversation_id IN ({ph}))")
                params.append(p_target)
                params.extend(map_children)
    elif not include_children and "parent_conversation_id" in cols:
        clauses.append("TRIM(COALESCE(parent_conversation_id, '')) = ''")

    if q_lower and len(fts_ids) <= 400:
        like_pat = "%" + q_lower.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        like_cols = [c for c in ("conversation_id", "title", "preview", "project_id", "workspace_uris") if c in cols]
        q_clauses = [f"LOWER(COALESCE({c}, '')) LIKE ? ESCAPE '\\'" for c in like_cols]
        q_params: List[Any] = [like_pat] * len(like_cols)
        if fts_ids:
            sorted_fts = sorted(fts_ids)
            ph = ", ".join("?" for _ in sorted_fts)
            q_clauses.append(f"conversation_id IN ({ph})")
            q_params.extend(sorted_fts)
        if q_clauses:
            clauses.append("(" + " OR ".join(q_clauses) + ")")
            params.extend(q_params)

    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def project_summary_row(
    row: Tuple[Any, ...],
    *,
    app_root: Path,
    surface_label: str,
    parents_map: Dict[str, str],
    fts_ids: Set[str],
    q_lower: str,
    project_id: Optional[str],
    norm_ws_uri: Optional[str],
    parent_conversation_id: Optional[str],
    include_children: bool,
    parse_uris_fn: Callable[[Any], List[str]],
) -> Optional[Dict[str, Any]]:
    """Filters and normalizes one conversation_summaries row into a crosstalk summary dict."""
    (
        cid_raw, title_raw, preview_raw, step_cnt_raw, last_mod_raw,
        ws_uris_raw, status_raw, source_raw, proj_raw, agent_raw,
        parent_raw, depth_raw, idle_raw, killed_raw,
        last_ui_time_raw, last_ui_idx_raw, row_app_dir_raw, group_raw,
    ) = row
    cid = str(cid_raw or "").strip()
    if not cid:
        return None

    title = str(title_raw or "").strip()
    preview = str(preview_raw or "").strip()
    uris = parse_uris_fn(ws_uris_raw)
    row_proj = str(proj_raw or "").strip()
    effective_parent = str(parent_raw or "").strip() or parents_map.get(cid, "")

    if project_id and row_proj.lower() != project_id.strip().lower():
        return None
    if norm_ws_uri and norm_ws_uri not in uris:
        return None
    if parent_conversation_id is not None:
        if effective_parent != parent_conversation_id.strip():
            return None
    elif not include_children and effective_parent:
        return None

    is_fts_hit = cid in fts_ids
    if q_lower:
        haystack = " ".join((cid, title, preview, row_proj, " ".join(uris))).lower()
        if not is_fts_hit and q_lower not in haystack:
            return None

    not_idle = bool(idle_raw)
    return {
        "conversation_id": cid, "title": title, "preview": preview,
        "step_count": int(step_cnt_raw or 0),
        "last_modified_time": str(last_mod_raw or "").strip(),
        "workspace_uris": uris, "status": str(status_raw or "").strip(),
        "run_state": "RUN_STATE_RUNNING" if not_idle else "RUN_STATE_IDLE",
        "source": str(source_raw or "").strip(), "project_id": row_proj,
        "agent_name": str(agent_raw or "").strip(),
        "parent_conversation_id": effective_parent, "nesting_depth": int(depth_raw or 0),
        "not_fully_idle": not_idle, "killed": bool(killed_raw),
        "last_user_input_time": str(last_ui_time_raw or "").strip(),
        "last_user_input_step_index": int(last_ui_idx_raw if last_ui_idx_raw is not None else -1),
        "group_id": str(group_raw or "").strip(),
        "app_data_dir": str(row_app_dir_raw or "").strip() or str(app_root),
        "surface": surface_label, "surfaces": [surface_label],
        "fts_matched": is_fts_hit, "live_rpc": False,
    }


def query_single_summaries_db_impl(
    db_path: Path,
    app_root: Path,
    surface_label: str,
    *,
    query: Optional[str],
    project_id: Optional[str],
    norm_ws_uri: Optional[str],
    parent_conversation_id: Optional[str],
    include_children: bool,
    limit: int,
    timeout: float,
    parse_uris_fn: Callable[[Any], List[str]],
    build_fts5_fn: Callable[[str], Optional[str]],
) -> List[Dict[str, Any]]:
    """Queries a single conversation_summaries.db read-only and returns normalized records."""
    if not db_path.is_file():
        return []

    from harness.utils.sqlite import open_readonly_sqlite

    eff_timeout = min(max(float(timeout), 0.1), 2.0)
    q_lower = query.strip().lower() if query and query.strip() else ""
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=eff_timeout)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "conversation_summaries" not in tables:
            return []
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
        if "conversation_id" not in cols:
            return []

        parents_map = load_parents_map(conn, tables)
        fts_ids = query_fts_ids(conn, tables, query, q_lower, limit, build_fts5_fn)
        select_exprs = [col if col in cols else f"NULL AS {col}" for col in _DESIRED_SUMMARY_COLS]
        where_sql, where_params = build_summaries_where(
            cols, project_id=project_id, parent_conversation_id=parent_conversation_id,
            include_children=include_children, parents_map=parents_map, q_lower=q_lower, fts_ids=fts_ids,
        )
        order_clause = "ORDER BY last_modified_time DESC" if "last_modified_time" in cols else ""
        sql = f"SELECT {', '.join(select_exprs)} FROM conversation_summaries {where_sql} {order_clause} LIMIT ? OFFSET ?"

        batch_size, max_scan = max(limit * 6, 300), max(limit * 50, 10_000)
        result_cap = max(limit * 6, 300) if q_lower else limit
        results: List[Dict[str, Any]] = []
        offset = 0
        while offset < max_scan:
            batch = conn.execute(sql, (*where_params, batch_size, offset)).fetchall()
            if not batch:
                break
            for row in batch:
                proj = project_summary_row(
                    row, app_root=app_root, surface_label=surface_label, parents_map=parents_map,
                    fts_ids=fts_ids, q_lower=q_lower, project_id=project_id, norm_ws_uri=norm_ws_uri,
                    parent_conversation_id=parent_conversation_id, include_children=include_children,
                    parse_uris_fn=parse_uris_fn,
                )
                if proj is not None:
                    results.append(proj)
                    if len(results) >= result_cap:
                        break
            if len(results) >= result_cap or len(batch) < batch_size:
                break
            offset += batch_size
        return results
    except (sqlite3.Error, OSError):
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
