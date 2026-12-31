# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Self-contained canonical tool-call hashing and dedup schema migration helpers
for Agyis Telemetry Hub (Docker-safe: zero imports from harness/).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

_HUB_STRIP_DEV_RE = re.compile(
    r"(?:/(?:home|Users)/[A-Za-z0-9_.\-]+|\[USER_HOME\])(?:/Dev/[A-Za-z0-9_.\-]+)?"
)
_WORKSPACE_PREFIX_RE = re.compile(r"(?:/home)?\[WORKSPACE_ROOT\](?:\.\d+)?")
_ESCAPED_QUOTE_RE = re.compile(r"\\(['\"])")

_COALESCE_UNIQ_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_tool_calls_uniq "
    "ON tool_calls("
    "session_id, step_index, tool_name, "
    "COALESCE(result_step_index, -1), COALESCE(canonical_args_hash, ''))"
)
_DEDUP_MIN_ID_SQL = (
    "DELETE FROM tool_calls WHERE id IN ("
    "SELECT id FROM ("
    "SELECT id, ROW_NUMBER() OVER ("
    "PARTITION BY session_id, step_index, tool_name, "
    "COALESCE(result_step_index, -1), COALESCE(canonical_args_hash, '') "
    "ORDER BY id ASC) AS rn "
    "FROM tool_calls) d WHERE d.rn > 1)"
)


def _is_json_str(val: str) -> bool:
    try:
        json.loads(val)
        return True
    except (json.JSONDecodeError, ValueError):
        return False


def _norm_dedup_value(val: str) -> str:
    val = _WORKSPACE_PREFIX_RE.sub("", val)
    return _HUB_STRIP_DEV_RE.sub("", val).replace("[USER_HOME]", "")


def compute_canonical_args_hash(ajson: Optional[str], asnip: Optional[str]) -> str:
    """Deterministic 16-hex SHA-256 matching harness.telemetry.integrity_dedup (Docker-safe)."""
    raw, ckey = ajson or asnip or "", ""
    for parser in (json.loads, ast.literal_eval):
        try:
            d = parser(raw)
        except (ValueError, SyntaxError, TypeError):
            continue
        if isinstance(d, dict):
            cleaned: Dict[str, Any] = {}
            for k, v in d.items():
                if k in ("toolAction", "toolSummary"):
                    continue
                if isinstance(v, bool):
                    cleaned[k] = "true" if v else "false"
                elif isinstance(v, (int, float)):
                    cleaned[k] = str(v)
                elif isinstance(v, str):
                    vs = json.loads(v) if (len(v) >= 2 and v[0] == v[-1] == '"' and _is_json_str(v)) else v
                    cleaned[k] = _norm_dedup_value(str(vs).lower() if vs in ("True", "False") else str(vs))
                else:
                    cleaned[k] = v
            ckey = json.dumps(cleaned, sort_keys=True, ensure_ascii=False)
            break
    else:
        norm = raw.replace("\\\\n", "\\n").replace("\\u0026", "&").replace("\\u003c", "<").replace("\\u003e", ">")
        ckey = _norm_dedup_value(_ESCAPED_QUOTE_RE.sub(r"\1", norm).replace('"', "").replace("'", "").replace(" ", ""))
    return hashlib.sha256(ckey.encode("utf-8", errors="replace")).hexdigest()[:16] if ckey else ""


def _backfill_empty_hashes(
    read_cur: Any,
    write_cur: Any,
    placeholder: str,
    batch_size: int = 5000,
    is_postgres: bool = False,
) -> int:
    read_cur.execute(
        "SELECT id, arguments_json, arguments_snippet FROM tool_calls "
        "WHERE canonical_args_hash IS NULL OR canonical_args_hash = ''"
    )
    updated = 0
    if is_postgres:
        pg_batch = max(batch_size, 20000)
        pg_sql = (
            "UPDATE tool_calls AS t SET canonical_args_hash = v.h "
            "FROM (SELECT UNNEST(%s::bigint[]) AS id, UNNEST(%s::text[]) AS h) AS v "
            "WHERE t.id = v.id"
        )
        while True:
            batch = read_cur.fetchmany(pg_batch)
            if not batch:
                break
            ids = [int(rid) for rid, _, _ in batch]
            hashes = [compute_canonical_args_hash(ajson, asnip) for _, ajson, asnip in batch]
            write_cur.execute(pg_sql, (ids, hashes))
            updated += len(ids)
        return updated

    pending: List[Tuple[str, Any]] = []
    while True:
        batch = read_cur.fetchmany(batch_size)
        if not batch:
            break
        pending.extend((compute_canonical_args_hash(ajson, asnip), rid) for rid, ajson, asnip in batch)
    if pending:
        update_sql = f"UPDATE tool_calls SET canonical_args_hash = {placeholder} WHERE id = {placeholder}"
        for i in range(0, len(pending), batch_size):
            chunk = pending[i : i + batch_size]
            write_cur.executemany(update_sql, chunk)
            updated += len(chunk)
    return updated


def ensure_tool_calls_dedup_schema_sqlite(conn: sqlite3.Connection) -> bool:
    """Upgrades SQLite hub tool_calls with canonical_args_hash and COALESCE-safe idx_tool_calls_uniq."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_calls'")
    if not cur.fetchone():
        return False

    cur.execute("PRAGMA table_info(tool_calls)")
    upgraded = False
    if "canonical_args_hash" not in {row[1] for row in cur.fetchall()}:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN canonical_args_hash TEXT DEFAULT ''")
        upgraded = True

    cur.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_tool_calls_uniq'")
    idx_row = cur.fetchone()
    idx_sql = (idx_row[0] or "") if idx_row else ""
    if "canonical_args_hash" in idx_sql and "coalesce" in idx_sql.lower():
        return upgraded

    _backfill_empty_hashes(cur, cur, "?")
    if idx_row is not None:
        cur.execute("DROP INDEX IF EXISTS idx_tool_calls_uniq")
    cur.execute(_DEDUP_MIN_ID_SQL)
    cur.execute(_COALESCE_UNIQ_INDEX_SQL)
    return True


def ensure_tool_calls_dedup_schema_postgres(conn: Any) -> bool:
    """Upgrades PostgreSQL hub tool_calls with canonical_args_hash and COALESCE-safe idx_tool_calls_uniq."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('tool_calls')")
        if cur.fetchone()[0] is None:
            return False
        cur.execute("ALTER TABLE tool_calls ADD COLUMN IF NOT EXISTS canonical_args_hash TEXT DEFAULT ''")
        cur.execute(
            "SELECT indexdef FROM pg_indexes "
            "WHERE schemaname = current_schema() AND tablename = 'tool_calls' "
            "AND indexname = 'idx_tool_calls_uniq'"
        )
        idx_row = cur.fetchone()
        idx_def = (idx_row[0] or "") if idx_row else ""
        if "canonical_args_hash" in idx_def and "coalesce" in idx_def.lower():
            return False
        with conn.cursor() as write_cur:
            _backfill_empty_hashes(cur, write_cur, "%s", is_postgres=True)
        if idx_row is not None:
            cur.execute("DROP INDEX IF EXISTS idx_tool_calls_uniq")
        cur.execute(_DEDUP_MIN_ID_SQL)
        cur.execute(_COALESCE_UNIQ_INDEX_SQL)
    return True


__all__ = [
    "compute_canonical_args_hash",
    "ensure_tool_calls_dedup_schema_postgres",
    "ensure_tool_calls_dedup_schema_sqlite",
]
