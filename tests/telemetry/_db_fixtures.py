# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared hermetic SQLite telemetry DB seeders for `tests/telemetry/`."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Optional, Sequence

from tests.helpers.protobuf import build_step_ts_blob


LEGACY_TELEMETRY_SCHEMA = """
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    start_time TEXT,
    end_time TEXT,
    total_steps INTEGER,
    model TEXT,
    workspace_path TEXT,
    tool_call_count INTEGER,
    tool_error_count INTEGER,
    intervention_count INTEGER,
    has_errors INTEGER
);
CREATE TABLE steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    step_type TEXT,
    created_at TEXT,
    content_snippet TEXT
);
CREATE TABLE tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    result_step_index INTEGER,
    tool_name TEXT,
    arguments_json TEXT,
    arguments_snippet TEXT,
    started_at TEXT,
    completed_at TEXT,
    status TEXT,
    exit_code INTEGER,
    error_snippet TEXT
);
CREATE TABLE user_interventions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    created_at TEXT,
    prompt_text TEXT
);
"""


def init_legacy_telemetry_db(path: Path) -> sqlite3.Connection:
    """Create a legacy 4-table telemetry SQLite database and return an open connection."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(LEGACY_TELEMETRY_SCHEMA)
    conn.commit()
    return conn


def init_modern_telemetry_db(path: Path) -> sqlite3.Connection:
    """Create a modern telemetry SQLite database via `harness.telemetry.schema.init_db`."""
    from harness.telemetry.schema import init_db

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    init_db(conn)
    return conn


def seed_session(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    start_time: str = "2026-10-01T10:00:00Z",
    end_time: str = "2026-10-01T10:05:00Z",
    total_steps: int = 1,
    model: str = "gemini-4-hydrogen",
    workspace_path: str = "/workspace/demo",
    tool_call_count: int = 0,
    tool_error_count: int = 0,
    intervention_count: int = 0,
    has_errors: int = 0,
) -> None:
    """Insert a session row into a legacy-compatible `sessions` table."""
    conn.execute(
        """
        INSERT INTO sessions (
            session_id, start_time, end_time, total_steps, model,
            workspace_path, tool_call_count, tool_error_count,
            intervention_count, has_errors
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            start_time,
            end_time,
            total_steps,
            model,
            workspace_path,
            tool_call_count,
            tool_error_count,
            intervention_count,
            has_errors,
        ),
    )
    conn.commit()


def seed_tool_call(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    step_index: int = 0,
    result_step_index: int = 1,
    tool_name: str = "run_command",
    arguments_json: str = "{}",
    arguments_snippet: str = "{}",
    started_at: str = "2026-10-01T10:00:01Z",
    completed_at: str = "2026-10-01T10:00:02Z",
    status: str = "OK",
    exit_code: int = 0,
    error_snippet: Optional[str] = None,
) -> None:
    """Insert a tool call row into a legacy-compatible `tool_calls` table."""
    conn.execute(
        """
        INSERT INTO tool_calls (
            session_id, step_index, result_step_index, tool_name,
            arguments_json, arguments_snippet, started_at, completed_at,
            status, exit_code, error_snippet
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            step_index,
            result_step_index,
            tool_name,
            arguments_json,
            arguments_snippet,
            started_at,
            completed_at,
            status,
            exit_code,
            error_snippet,
        ),
    )
    conn.commit()


def create_conversation_db(
    db_path: Path,
    gen_blobs: Sequence[bytes] = (),
    step_epochs: Sequence[int] = (),
    *,
    step_indices: Optional[Sequence[int]] = None,
    extra_steps: Optional[Sequence[tuple[int, int, bytes]]] = None,
) -> Path:
    """Create a synthetic Antigravity conversation SQLite DB (`gen_metadata` + `steps`)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
        for idx, blob in enumerate(gen_blobs):
            conn.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, blob))
        conn.execute(
            "CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB, step_payload BLOB)"
        )
        for pos, sec in enumerate(step_epochs):
            sidx = step_indices[pos] if step_indices is not None else pos
            conn.execute("INSERT INTO steps VALUES (?, 15, ?, NULL)", (sidx, build_step_ts_blob(sec)))
        for sidx, stype, payload in extra_steps or ():
            conn.execute("INSERT INTO steps VALUES (?, ?, NULL, ?)", (sidx, stype, payload))
        conn.commit()
    return db_path


def create_summaries_db(
    app_dir: Path,
    edges: Sequence[tuple[str, str, str]] = (),
) -> Path:
    """Create a synthetic `conversation_summaries.db` with parent-child edges."""
    sum_db = app_dir / "conversation_summaries.db"
    sum_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(sum_db)) as conn:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                parent_conversation_id TEXT,
                agent_name TEXT,
                nesting_depth INTEGER,
                not_fully_idle INTEGER
            )
            """
        )
        for cid, parent_cid, agent_name in edges:
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, 0)",
                (cid, parent_cid or None, agent_name, 1 if parent_cid else 0),
            )
        conn.commit()
    return sum_db


__all__ = [
    "LEGACY_TELEMETRY_SCHEMA",
    "create_conversation_db",
    "create_summaries_db",
    "init_legacy_telemetry_db",
    "init_modern_telemetry_db",
    "seed_session",
    "seed_tool_call",
]
