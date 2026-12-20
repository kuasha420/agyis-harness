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

