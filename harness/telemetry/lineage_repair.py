# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Parent-Edge Validation, Recursive Workspace Inheritance & Idempotent Lineage Repair (TEL-4).

Provides:
- Timestamp-inversion and cycle guards for parent_conversation_id edges
- Bounded-depth recursive workspace_path inheritance in ingestion and query paths
- Idempotent dry-run/apply repair helper and CLI entrypoint for telemetry DBs
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from harness.telemetry import config
from harness.telemetry.models import derive_workspace_slug, normalize_utc_iso, parse_iso_ts
from harness.utils.sqlite import get_db_connection

_DEFAULT_MAX_HOPS = 16


def _clean_text(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def is_parent_timestamp_inverted(child_start_time: Any, parent_start_time: Any) -> bool:
    """Returns True when parent_start_time is strictly newer than child_start_time."""
    c_dt = parse_iso_ts(normalize_utc_iso(child_start_time))
    p_dt = parse_iso_ts(normalize_utc_iso(parent_start_time))
    if c_dt is None or p_dt is None:
        return False
    return p_dt > c_dt


def _as_cursor(conn_or_cur: Union[sqlite3.Connection, sqlite3.Cursor]) -> sqlite3.Cursor:
    return conn_or_cur if isinstance(conn_or_cur, sqlite3.Cursor) else conn_or_cur.cursor()


def resolve_parent_workspace_path(
    conn_or_cur: Union[sqlite3.Connection, sqlite3.Cursor],
    parent_id: Optional[str],
    child_id: Optional[str] = None,
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> Optional[str]:
    """Walks up parent_conversation_id chain (bounded hops, cycle-safe) to inherit workspace_path."""
    curr = _clean_text(parent_id)
    if not curr:
        return None
    cur = _as_cursor(conn_or_cur)
    seen: set[str] = {child_id} if child_id else set()
    for _ in range(max_hops):
        if curr in seen:
            return None
        seen.add(curr)
        row = cur.execute(
            "SELECT workspace_path, parent_conversation_id FROM sessions WHERE session_id = ?",
            (curr,),
        ).fetchone()
        if not row:
            return None
        ws = _clean_text(row[0])
        if ws is not None:
            return ws
        curr = _clean_text(row[1])
        if not curr:
            return None
    return None


def resolve_effective_workspace_path(
    conn_or_cur: Union[sqlite3.Connection, sqlite3.Cursor],
    session_id: str,
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> Optional[str]:
    """Returns session's workspace_path or recursively inherits along parent_conversation_id."""
    cur = _as_cursor(conn_or_cur)
    row = cur.execute(
        "SELECT workspace_path, parent_conversation_id FROM sessions WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    if not row:
        return None
    own_ws = _clean_text(row[0])
    if own_ws is not None:
        return own_ws
    return resolve_parent_workspace_path(cur, row[1], child_id=session_id, max_hops=max_hops)


def propagate_workspace_to_descendants(
    cur: sqlite3.Cursor,
    root_session_id: str,
    workspace_path: Optional[str],
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> int:
    """Propagates a non-empty workspace_path down to descendants with NULL/blank workspace_path."""
    ws = _clean_text(workspace_path)
    if not ws:
        return 0
    cols = {r[1] for r in cur.execute("PRAGMA table_info(sessions)").fetchall()}
    if "parent_conversation_id" not in cols or "workspace_path" not in cols:
        return 0
    has_dirty = "local_dirty" in cols
    has_slug = "workspace_slug" in cols
    ws_slug = derive_workspace_slug(ws) if has_slug else None
    visited: set[str] = {root_session_id}
    frontier: List[str] = [root_session_id]
    updated = 0

    for _ in range(max_hops):
        if not frontier:
            break
        next_frontier: List[str] = []
        for i in range(0, len(frontier), 500):
            chunk = frontier[i : i + 500]
            ph = ",".join(["?"] * len(chunk))
            rows = cur.execute(
                f"SELECT session_id, workspace_path FROM sessions WHERE parent_conversation_id IN ({ph})",
                chunk,
            ).fetchall()
            to_update: List[str] = []
            for child_sid, child_ws in rows:
                if not child_sid or child_sid in visited:
                    continue
                visited.add(child_sid)
                if _clean_text(child_ws) is None:
                    to_update.append(child_sid)
                    next_frontier.append(child_sid)
            for j in range(0, len(to_update), 500):
                u_chunk = to_update[j : j + 500]
                u_ph = ",".join(["?"] * len(u_chunk))
                dirty_sql = ", local_dirty = 1" if has_dirty else ""
                slug_sql = ", workspace_slug = COALESCE(NULLIF(TRIM(workspace_slug), ''), ?)" if has_slug else ""
                params: List[Any] = [ws]
                if has_slug:
                    params.append(ws_slug)
                params.extend(u_chunk)
                cur.execute(
                    f"UPDATE sessions SET workspace_path = ?{slug_sql}{dirty_sql} WHERE session_id IN ({u_ph})",
                    params,
                )
                updated += len(u_chunk)
        frontier = next_frontier
    return updated


def query_session_with_inherited_workspace(
    conn_or_cur: Union[sqlite3.Connection, sqlite3.Cursor],
    session_id: str,
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> Optional[Dict[str, Any]]:
    """Queries a single session dict, resolving missing workspace_path along its parent chain."""
    cur = _as_cursor(conn_or_cur)
    cur.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
    row = cur.fetchone()
    if not row:
        return None
    cols = [d[0] for d in cur.description]
    rec = dict(zip(cols, row))
    if _clean_text(rec.get("workspace_path")) is None and _clean_text(rec.get("parent_conversation_id")):
        inherited = resolve_parent_workspace_path(
            cur, rec.get("parent_conversation_id"), child_id=session_id, max_hops=max_hops
        )
        if inherited is not None:
            rec["workspace_path"] = inherited
    return rec


_MAX_WS_CACHE = 4096


def list_sessions_with_inherited_workspaces(
    conn_or_cur: Union[sqlite3.Connection, sqlite3.Cursor],
    where_sql: str = "",
    params: Sequence[Any] = (),
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> List[Dict[str, Any]]:
    """Queries sessions matching where_sql and fills NULL/blank subagent workspace_path recursively."""
    cur = _as_cursor(conn_or_cur)
    sql = f"SELECT * FROM sessions {where_sql}".strip()
    cur.execute(sql, list(params))
    rows = cur.fetchall()
    if not rows:
        return []
    cols = [d[0] for d in cur.description]
    results = [dict(zip(cols, r)) for r in rows]
    ws_by_sid: Dict[str, Optional[str]] = {}
    for r in results:
        sid = r.get("session_id")
        if sid:
            if len(ws_by_sid) >= _MAX_WS_CACHE:
                ws_by_sid.pop(next(iter(ws_by_sid)), None)
            ws_by_sid[sid] = _clean_text(r.get("workspace_path"))
    for rec in results:
        sid = rec.get("session_id")
        if not sid or _clean_text(rec.get("workspace_path")) is not None:
            continue
        pcid = _clean_text(rec.get("parent_conversation_id"))
        if not pcid:
            continue
        if pcid in ws_by_sid and ws_by_sid[pcid] is not None:
            rec["workspace_path"] = ws_by_sid[pcid]
            continue
        inherited = resolve_parent_workspace_path(cur, pcid, child_id=sid, max_hops=max_hops)
        if inherited is not None:
            rec["workspace_path"] = inherited
            if len(ws_by_sid) >= _MAX_WS_CACHE:
                ws_by_sid.pop(next(iter(ws_by_sid)), None)
            ws_by_sid[sid] = inherited
    return results


def _load_lineage_nodes(cur: sqlite3.Cursor, cols: set[str]) -> Dict[str, Dict[str, Any]]:
    """Streams session lineage fields in bounded batches into a compact node map."""
    ws_expr = "workspace_path" if "workspace_path" in cols else "NULL"
    st_expr = "start_time" if "start_time" in cols else "NULL"
    sub_expr = "is_subagent" if "is_subagent" in cols else "0"
    dep_expr = "nesting_depth" if "nesting_depth" in cols else "0"
    cur.execute(
        f"SELECT session_id, parent_conversation_id, {st_expr}, {ws_expr}, {sub_expr}, {dep_expr} "
        "FROM sessions"
    )
    nodes: Dict[str, Dict[str, Any]] = {}
    while True:
        batch = cur.fetchmany(1000)
        if not batch:
            break
        for sid, raw_p, st, ws, sub, dep in batch:
            if not sid:
                continue
            nodes[sid] = {
                "raw_parent": raw_p,
                "parent": _clean_text(raw_p),
                "start_time": st,
                "ws": _clean_text(ws),
                "is_subagent": int(sub or 0),
                "nesting_depth": int(dep or 0),
            }
    return nodes


def _pick_cycle_victim(cycle_nodes: List[str], nodes: Dict[str, Dict[str, Any]]) -> str:
    """Deterministically picks the node in a cycle whose parent pointer should be cleared."""
    non_subagents = [sid for sid in cycle_nodes if nodes[sid]["is_subagent"] == 0]
    if non_subagents:
        return sorted(non_subagents)[0]
    return sorted(cycle_nodes)[0]


def _detect_corrupt_edges(
    nodes: Dict[str, Dict[str, Any]],
    max_hops: int,
) -> List[Dict[str, Any]]:
    """Detects self/blank, timestamp-inverted, and cyclic parent edges in memory."""
    fixes: List[Dict[str, Any]] = []

    def _clear_node(sid: str, reason: str) -> None:
        node = nodes[sid]
        fixes.append({
            "session_id": sid,
            "old_parent": node["raw_parent"],
            "reason": reason,
        })
        node["parent"] = None
        node["raw_parent"] = None
        node["is_subagent"] = 0
        node["nesting_depth"] = 0

    for sid in sorted(nodes):
        node = nodes[sid]
        raw_p = node["raw_parent"]
        clean_p = node["parent"]
        if raw_p is not None and (clean_p is None or clean_p == sid):
            _clear_node(sid, "self_or_blank")
            continue
        if clean_p and clean_p in nodes:
            if is_parent_timestamp_inverted(node["start_time"], nodes[clean_p]["start_time"]):
                _clear_node(sid, "timestamp_inverted")

    for sid in sorted(nodes):
        curr: Optional[str] = sid
        path: List[str] = []
        path_idx: Dict[str, int] = {}
        for _ in range(max_hops + 1):
            if not curr or curr not in nodes:
                break
            if curr in path_idx:
                victim = _pick_cycle_victim(path[path_idx[curr] :], nodes)
                _clear_node(victim, "cycle")
                break
            path_idx[curr] = len(path)
            path.append(curr)
            curr = nodes[curr]["parent"]
    return fixes


def _plan_workspace_backfills(
    nodes: Dict[str, Dict[str, Any]],
    max_hops: int,
) -> List[Tuple[str, str]]:
    """Finds subagents with missing workspace_path that can inherit from an ancestor."""
    backfills: List[Tuple[str, str]] = []
    for sid in sorted(nodes):
        node = nodes[sid]
        if node["ws"] is not None or node["parent"] is None:
            continue
        curr = node["parent"]
        seen: set[str] = {sid}
        for _ in range(max_hops):
            if not curr or curr in seen or curr not in nodes:
                break
            seen.add(curr)
            cand_ws = nodes[curr]["ws"]
            if cand_ws is not None:
                node["ws"] = cand_ws
                backfills.append((sid, cand_ws))
                break
            curr = nodes[curr]["parent"]
    return backfills


def repair_parent_lineage(
    db_target: Union[str, Path, sqlite3.Connection],
    *,
    dry_run: bool = True,
    max_hops: int = _DEFAULT_MAX_HOPS,
) -> Dict[str, Any]:
    """Detects/fixes inverted or cyclic parent edges and backfills NULL subagent workspace_path.

    Idempotent across repeated invocations. Supports both file paths and open sqlite3.Connection.
    """
    is_conn = isinstance(db_target, sqlite3.Connection)
    if is_conn:
        conn = db_target
    else:
        target = Path(db_target)
        if not target.is_file():
            raise FileNotFoundError(f"Telemetry database not found at {target}")
        conn = get_db_connection(target, row_factory=False, read_only=dry_run)

    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
        if not cur.fetchone():
            return {
                "dry_run": dry_run,
                "sessions_scanned": 0,
                "inverted_or_corrupt_edges_found": 0,
                "edges_cleared": 0,
                "edge_fixes": [],
                "workspace_backfills_found": 0,
                "workspace_backfills_applied": 0,
                "workspace_samples": [],
            }
        cols = {r[1] for r in cur.execute("PRAGMA table_info(sessions)").fetchall()}
        if "parent_conversation_id" not in cols:
            return {
                "dry_run": dry_run,
                "sessions_scanned": 0,
                "inverted_or_corrupt_edges_found": 0,
                "edges_cleared": 0,
                "edge_fixes": [],
                "workspace_backfills_found": 0,
                "workspace_backfills_applied": 0,
                "workspace_samples": [],
            }

        nodes = _load_lineage_nodes(cur, cols)
        edge_fixes = _detect_corrupt_edges(nodes, max_hops=max_hops)
        ws_backfills = _plan_workspace_backfills(nodes, max_hops=max_hops) if "workspace_path" in cols else []

        if not dry_run and (edge_fixes or ws_backfills):
            has_dirty = "local_dirty" in cols
            dirty_sql = ", local_dirty = 1" if has_dirty else ""
            if edge_fixes:
                set_parts = ["parent_conversation_id = NULL"]
                if "is_subagent" in cols:
                    set_parts.append("is_subagent = 0")
                if "nesting_depth" in cols:
                    set_parts.append("nesting_depth = 0")
                if has_dirty:
                    set_parts.append("local_dirty = 1")
                cur.executemany(
                    f"UPDATE sessions SET {', '.join(set_parts)} WHERE session_id = ?",
                    [(f["session_id"],) for f in edge_fixes],
                )
            if ws_backfills:
                cur.executemany(
                    f"UPDATE sessions SET workspace_path = ?{dirty_sql} WHERE session_id = ?",
                    [(ws, sid) for sid, ws in ws_backfills],
                )
            conn.commit()
    finally:
        if not is_conn:
            conn.close()

    return {
        "dry_run": dry_run,
        "sessions_scanned": len(nodes),
        "inverted_or_corrupt_edges_found": len(edge_fixes),
        "edges_cleared": 0 if dry_run else len(edge_fixes),
        "edge_fixes": edge_fixes[:50],
        "workspace_backfills_found": len(ws_backfills),
        "workspace_backfills_applied": 0 if dry_run else len(ws_backfills),
        "workspace_samples": [{"session_id": sid, "workspace_path": ws} for sid, ws in ws_backfills[:50]],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for inspecting and repairing parent lineage and subagent workspace paths."""
    parser = argparse.ArgumentParser(description="Audit and repair inverted parent edges and NULL subagent workspaces.")
    parser.add_argument("--db", default=None, help="Path to SQLite telemetry DB (default: resolved telemetry.db)")
    parser.add_argument("--dry-run", action="store_true", help="Preview repairs without mutating the database")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON summary")
    parser.add_argument("--max-hops", type=int, default=_DEFAULT_MAX_HOPS, help="Bounded parent hop limit (default: 16)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    db_path = config.resolve_db_path(args.db, must_exist=True)
    report = repair_parent_lineage(db_path, dry_run=bool(args.dry_run), max_hops=max(1, int(args.max_hops)))
    report["db_path"] = str(db_path)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "DRY RUN" if report["dry_run"] else "APPLIED"
        print(f"[lineage-repair:{mode}] DB={db_path} scanned={report['sessions_scanned']}")
        print(
            f"  inverted/corrupt edges: found={report['inverted_or_corrupt_edges_found']}, "
            f"cleared={report['edges_cleared']}"
        )
        print(
            f"  subagent workspace backfills: found={report['workspace_backfills_found']}, "
            f"applied={report['workspace_backfills_applied']}"
        )
    return 0


__all__ = [
    "is_parent_timestamp_inverted",
    "list_sessions_with_inherited_workspaces",
    "main",
    "propagate_workspace_to_descendants",
    "query_session_with_inherited_workspace",
    "repair_parent_lineage",
    "resolve_effective_workspace_path",
    "resolve_parent_workspace_path",
]


if __name__ == "__main__":
    raise SystemExit(main())
