# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic SQLite Database Schema Definition for PSL Telemetry (ADR-014 / ADR-030).

Provides self-contained table and index DDL for sessions, steps,
tool_calls, and user_interventions without any dependencies on pipeline/.
"""

from __future__ import annotations

import importlib.resources
import sqlite3
from typing import Any, Dict, Sequence


TOOL_CALL_COLUMNS: tuple[str, ...] = (
    "session_id",
    "step_index",
    "result_step_index",
    "tool_name",
    "arguments_json",
    "arguments_snippet",
    "target_path",
    "command_line",
    "started_at",
    "completed_at",
    "duration_seconds",
    "status",
    "exit_code",
    "error_snippet",
    "is_loop_candidate",
    "output_length_chars",
    "output_lines",
    "arguments_length_chars",
    "command_category",
    "is_truncated",
    "canonical_args_hash",
)

TOOL_CALL_DEFAULTS: dict[str, Any] = {
    "is_loop_candidate": 0,
    "output_length_chars": 0,
    "output_lines": 0,
    "arguments_length_chars": 0,
    "is_truncated": 0,
    "canonical_args_hash": "",
}

_TOOL_CALL_INSERT_SQL = (
    f"INSERT OR IGNORE INTO tool_calls ({', '.join(TOOL_CALL_COLUMNS)}) "
    f"VALUES ({', '.join(['?'] * len(TOOL_CALL_COLUMNS))})"
)

_TOOL_CALL_UPGRADE_SQL = """
    UPDATE tool_calls
    SET result_step_index = ?,
        arguments_json = CASE
            WHEN ? IS NOT NULL AND ? != '' AND (arguments_json IS NULL OR arguments_json = '' OR LENGTH(?) > LENGTH(arguments_json))
            THEN ? ELSE arguments_json END,
        arguments_snippet = CASE
            WHEN ? IS NOT NULL AND ? != '' AND (arguments_snippet IS NULL OR arguments_snippet = '' OR LENGTH(?) > LENGTH(arguments_snippet))
            THEN ? ELSE arguments_snippet END,
        target_path = COALESCE(NULLIF(target_path, ''), ?),
        command_line = COALESCE(NULLIF(command_line, ''), ?),
        started_at = COALESCE(started_at, ?),
        completed_at = COALESCE(?, completed_at),
        duration_seconds = COALESCE(?, duration_seconds),
        status = CASE
            WHEN ? IS NOT NULL AND ? != '' AND ? NOT IN ('UNKNOWN', 'PENDING', 'IN_FLIGHT', 'RUNNING')
            THEN ?
            WHEN ? IS NOT NULL AND ? != '' AND (status IS NULL OR status IN ('', 'UNKNOWN', 'PENDING', 'IN_FLIGHT', 'RUNNING'))
            THEN ? ELSE status END,
        exit_code = COALESCE(?, exit_code),
        error_snippet = CASE
            WHEN ? IS NOT NULL AND ? != '' AND (error_snippet IS NULL OR error_snippet = '' OR LENGTH(?) > LENGTH(error_snippet))
            THEN ? ELSE error_snippet END,
        is_loop_candidate = MAX(COALESCE(is_loop_candidate, 0), COALESCE(?, 0)),
        output_length_chars = MAX(COALESCE(output_length_chars, 0), COALESCE(?, 0)),
        output_lines = MAX(COALESCE(output_lines, 0), COALESCE(?, 0)),
        arguments_length_chars = MAX(COALESCE(arguments_length_chars, 0), COALESCE(?, 0)),
        command_category = COALESCE(NULLIF(command_category, ''), ?),
        is_truncated = MAX(COALESCE(is_truncated, 0), COALESCE(?, 0))
    WHERE id = ?
"""


_TOOL_CALL_EXACT_EXISTS_SQL = (
    "SELECT 1 FROM tool_calls "
    "WHERE session_id = ? AND step_index = ? AND tool_name = ? "
    "AND COALESCE(result_step_index, -1) = ? AND COALESCE(canonical_args_hash, '') = ? "
    "LIMIT 1"
)
_TOOL_CALL_INFLIGHT_ID_SQL = (
    "SELECT id FROM tool_calls "
    "WHERE session_id = ? AND step_index = ? AND tool_name = ? "
    "AND COALESCE(result_step_index, -1) = -1 AND COALESCE(canonical_args_hash, '') = ? "
    "LIMIT 1"
)
_TOOL_CALL_COMPLETED_EXISTS_SQL = (
    "SELECT 1 FROM tool_calls "
    "WHERE session_id = ? AND step_index = ? AND tool_name = ? "
    "AND COALESCE(result_step_index, -1) != -1 AND COALESCE(canonical_args_hash, '') = ? "
    "LIMIT 1"
)


def upsert_tool_call_rows(cur: sqlite3.Cursor, rows: Sequence[Dict[str, Any]]) -> None:
    """Inserts tool_calls rows, upgrading matching in-flight (NULL result_step_index) rows in place.

    Prevents duplicates when a tool call is first recorded while in flight (result_step_index IS NULL)
    and later re-ingested with a populated result_step_index (or vice versa), while preserving
    genuinely distinct parallel calls with distinct result_step_index values.
    """
    for r in rows:
        sid = r.get("session_id")
        step_idx = r.get("step_index")
        res_idx = r.get("result_step_index")
        tname = r.get("tool_name")
        canon = r.get("canonical_args_hash") or ""

        if res_idx is not None:
            cur.execute(_TOOL_CALL_EXACT_EXISTS_SQL, (sid, step_idx, tname, res_idx, canon))
            if cur.fetchone() is not None:
                continue

            cur.execute(_TOOL_CALL_INFLIGHT_ID_SQL, (sid, step_idx, tname, canon))
            row = cur.fetchone()
            match_id = row[0] if row else None
            if match_id is not None:
                ajson = r.get("arguments_json")
                asnip = r.get("arguments_snippet")
                status = r.get("status")
                esnip = r.get("error_snippet")
                cur.execute(
                    _TOOL_CALL_UPGRADE_SQL,
                    (
                        res_idx,
                        ajson, ajson, ajson, ajson,
                        asnip, asnip, asnip, asnip,
                        r.get("target_path"),
                        r.get("command_line"),
                        r.get("started_at"),
                        r.get("completed_at"),
                        r.get("duration_seconds"),
                        status, status, status, status,
                        status, status, status,
                        r.get("exit_code"),
                        esnip, esnip, esnip, esnip,
                        r.get("is_loop_candidate", 0),
                        r.get("output_length_chars", 0),
                        r.get("output_lines", 0),
                        r.get("arguments_length_chars", 0),
                        r.get("command_category"),
                        r.get("is_truncated", 0),
                        match_id,
                    ),
                )
                continue
        else:
            cur.execute(_TOOL_CALL_COMPLETED_EXISTS_SQL, (sid, step_idx, tname, canon))
            if cur.fetchone() is not None:
                continue

        cur.execute(
            _TOOL_CALL_INSERT_SQL,
            tuple(r.get(c, TOOL_CALL_DEFAULTS.get(c)) for c in TOOL_CALL_COLUMNS),
        )


def _load_schema_sql() -> str:
    """Loads canonical telemetry DDL from externalized SQL asset (PSL-INV-008)."""
    return (
        importlib.resources.files("harness.telemetry.assets")
        .joinpath("schema.sql")
        .read_text(encoding="utf-8")
    )


SCHEMA_SQL = _load_schema_sql()


def ensure_tool_calls_dedup_schema(conn: sqlite3.Connection) -> bool:
    """Upgrades tool_calls with canonical_args_hash and COALESCE-safe idx_tool_calls_uniq.

    Returns True if the column or index was upgraded.
    """
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_calls'")
    if not cur.fetchone():
        return False

    cur.execute("PRAGMA table_info(tool_calls)")
    tc_cols = {r[1] for r in cur.fetchall()}
    upgraded = False
    if "canonical_args_hash" not in tc_cols:
        cur.execute("ALTER TABLE tool_calls ADD COLUMN canonical_args_hash TEXT DEFAULT ''")
        upgraded = True

    cur.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_tool_calls_uniq'")
    idx_row = cur.fetchone()
    idx_sql = (idx_row[0] or "") if idx_row else ""
    if "canonical_args_hash" in idx_sql and "coalesce" in idx_sql.lower():
        if upgraded:
            conn.commit()
        return upgraded

    from harness.telemetry.integrity_dedup import compute_canonical_args_hash

    cur.execute(
        "SELECT id, arguments_json, arguments_snippet FROM tool_calls "
        "WHERE canonical_args_hash IS NULL OR canonical_args_hash = ''"
    )
    updates: list[tuple[str, int]] = []
    while True:
        batch = cur.fetchmany(5000)
        if not batch:
            break
        for rid, ajson, asnip in batch:
            updates.append((compute_canonical_args_hash(ajson, asnip), rid))
    if updates:
        cur.executemany("UPDATE tool_calls SET canonical_args_hash = ? WHERE id = ?", updates)

    if idx_row is not None:
        cur.execute("DROP INDEX IF EXISTS idx_tool_calls_uniq")

    cur.execute(
        "DELETE FROM tool_calls WHERE id NOT IN ("
        "SELECT MIN(id) FROM tool_calls "
        "GROUP BY session_id, step_index, tool_name, "
        "COALESCE(result_step_index, -1), COALESCE(canonical_args_hash, ''))"
    )
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tool_calls_uniq ON tool_calls("
        "session_id, step_index, tool_name, "
        "COALESCE(result_step_index, -1), COALESCE(canonical_args_hash, ''))"
    )
    conn.commit()
    return True


def init_db(conn: sqlite3.Connection) -> None:
    """Initializes tables and indexes on a connection, safely migrating existing DBs."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
    if cur.fetchone():
        ensure_sync_columns(conn)
    ensure_tool_calls_dedup_schema(conn)
    cur.executescript(SCHEMA_SQL)
    ensure_sync_columns(conn)


def ensure_sync_columns(conn: sqlite3.Connection) -> None:
    """Non-destructively ensures sync & federation columns exist on sessions table."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
    if not cur.fetchone():
        cur.executescript(SCHEMA_SQL)
        conn.commit()
        return

    cur.execute("PRAGMA table_info(sessions)")
    existing_cols = {row[1] for row in cur.fetchall()}

    new_cols = [
        ("origin_developer", "TEXT DEFAULT 'local'"),
        ("remote_synced_at", "TEXT DEFAULT NULL"),
        ("origin_machine", "TEXT"),
        ("client_surface", "TEXT"),
        ("source_kind", "TEXT"),
        ("model_slug", "TEXT"),
        ("model_display_name", "TEXT"),
        ("max_context_tokens", "INTEGER"),
        ("total_input_tokens", "INTEGER"),
        ("total_cache_read_tokens", "INTEGER"),
        ("total_output_tokens", "INTEGER"),
        ("total_thought_tokens", "INTEGER"),
        ("peak_context_tokens", "INTEGER"),
        ("server_seq", "INTEGER"),
        ("parent_conversation_id", "TEXT"),
        ("is_subagent", "INTEGER DEFAULT 0"),
        ("nesting_depth", "INTEGER DEFAULT 0"),
        ("workspace_slug", "TEXT"),
        ("quota_429_count", "INTEGER DEFAULT 0"),
    ]
    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            try:
                cur.execute(f"ALTER TABLE sessions ADD COLUMN {col_name} {col_type}")
            except sqlite3.OperationalError:
                pass

    if "local_dirty" not in existing_cols:
        try:
            cur.execute("ALTER TABLE sessions ADD COLUMN local_dirty INTEGER DEFAULT 0")
            cur.execute(
                "UPDATE sessions SET local_dirty = 1 "
                "WHERE remote_synced_at IS NULL OR remote_synced_at = ''"
            )
        except sqlite3.OperationalError:
            pass

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_watermarks (
            scope_key TEXT PRIMARY KEY,
            last_synced_at TEXT,
            last_server_seq INTEGER DEFAULT 0,
            updated_at TEXT
        )
        """
    )

    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_origin ON sessions(origin_developer)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_synced ON sessions(remote_synced_at)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_local_dirty ON sessions(local_dirty)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_machine ON sessions(origin_machine)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_server_seq ON sessions(server_seq)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_parent ON sessions(parent_conversation_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_is_subagent ON sessions(is_subagent)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_sessions_workspace_slug ON sessions(workspace_slug)")

    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    existing_tables = {row[0] for row in cur.fetchall()}

    cur.execute("SELECT name FROM sqlite_master WHERE type='index'")
    existing_indexes = {row[0] for row in cur.fetchall()}

    if "steps" in existing_tables and "idx_steps_uniq" not in existing_indexes:
        cur.execute("DELETE FROM steps WHERE id NOT IN (SELECT MIN(id) FROM steps GROUP BY session_id, step_index)")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_steps_uniq ON steps(session_id, step_index)")

    if "user_interventions" in existing_tables and "idx_interventions_uniq" not in existing_indexes:
        cur.execute("DELETE FROM user_interventions WHERE id NOT IN (SELECT MIN(id) FROM user_interventions GROUP BY session_id, step_index)")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_interventions_uniq ON user_interventions(session_id, step_index)")

    if "tool_calls" in existing_tables:
        ensure_tool_calls_dedup_schema(conn)

    conn.commit()

