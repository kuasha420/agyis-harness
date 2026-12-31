# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Wave 0.1 COALESCE-safe tool_calls dedup and error_snippet cleanup."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.telemetry.extractor import ensure_telemetry_schema
from harness.telemetry.extractor_steps import _MODEL_ID_PATTERN, extract_tool_call_from_step, upsert_child_rows
from harness.telemetry.integrity_dedup import compute_canonical_args_hash
from harness.telemetry.models import clean_error_snippet, normalize_model
from harness.telemetry.schema import ensure_tool_calls_dedup_schema, init_db
from harness.telemetry.sync.pull import _ingest_pulled_page
from server.storage import Storage
from server.storage_dedup import (
    compute_canonical_args_hash as hub_compute_hash,
    ensure_tool_calls_dedup_schema_postgres,
)


class TestTelemetryDedupV2(unittest.TestCase):
    """Validates COALESCE-safe idx_tool_calls_uniq, canonical_args_hash, and audit deduplicate."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_db(self, name: str = "telemetry.db") -> tuple[Path, sqlite3.Connection]:
        db_path = self.tmp / name
        conn = sqlite3.connect(db_path)
        init_db(conn)
        conn.execute("INSERT INTO sessions (session_id, workspace_path) VALUES ('s1', '/home/alice/Dev/proj')")
        conn.commit()
        return db_path, conn

    def test_null_started_at_duplicates_blocked_by_coalesce_unique_index(self) -> None:
        """Duplicate started_at=NULL rows collapse via COALESCE-safe idx_tool_calls_uniq."""
        _, conn = self._new_db()
        row = {
            "session_id": "s1",
            "step_index": 256,
            "result_step_index": 259,
            "tool_name": "run_command",
            "arguments_json": '{"CommandLine": "git status"}',
            "arguments_snippet": "{'CommandLine': 'git status'}",
            "started_at": None,
            "status": "SUCCESS",
            "exit_code": 0,
        }
        cur = conn.cursor()
        upsert_child_rows(cur, [], [row, dict(row)], [])
        h = compute_canonical_args_hash(row["arguments_json"], row["arguments_snippet"])
        cur.execute(
            "INSERT OR IGNORE INTO tool_calls "
            "(session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at, canonical_args_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("s1", 256, 259, "run_command", row["arguments_json"], row["arguments_snippet"], None, h),
        )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM tool_calls WHERE session_id='s1' AND step_index=256").fetchone()[0]
        self.assertEqual(count, 1)
        stored_hash = conn.execute("SELECT canonical_args_hash FROM tool_calls WHERE session_id='s1'").fetchone()[0]
        self.assertEqual(stored_hash, h)
        self.assertEqual(len(stored_hash), 16)
        conn.close()

    def test_parallel_same_step_distinct_args_preserved(self) -> None:
        """Parallel same-step calls with result_step_index=NULL and distinct args both survive."""
        _, conn = self._new_db()
        rows = [
            {
                "session_id": "s1",
                "step_index": 101,
                "result_step_index": None,
                "tool_name": "read_file",
                "arguments_json": '{"Path": "a.py"}',
                "arguments_snippet": "{'Path': 'a.py'}",
                "started_at": None,
                "status": "SUCCESS",
            },
            {
                "session_id": "s1",
                "step_index": 101,
                "result_step_index": None,
                "tool_name": "read_file",
                "arguments_json": '{"Path": "b.py"}',
                "arguments_snippet": "{'Path': 'b.py'}",
                "started_at": None,
                "status": "SUCCESS",
            },
        ]
        upsert_child_rows(conn.cursor(), [], rows, [])
        conn.commit()
        got = conn.execute(
            "SELECT canonical_args_hash FROM tool_calls WHERE session_id='s1' AND step_index=101 ORDER BY id"
        ).fetchall()
        self.assertEqual(len(got), 2)
        self.assertNotEqual(got[0][0], got[1][0])
        conn.close()

    def test_redacted_vs_unredacted_paths_share_canonical_args_hash(self) -> None:
        """Unredacted, [WORKSPACE_ROOT], and [USER_HOME] paths hash identically across client & hub."""
        h_raw = compute_canonical_args_hash('{"Path": "/home/alice/Dev/proj/a.py"}', None)
        h_ws = compute_canonical_args_hash('{"Path": "[WORKSPACE_ROOT]/a.py"}', None)
        h_home = compute_canonical_args_hash('{"Path": "[USER_HOME]/Dev/proj/a.py"}', None)
        self.assertTrue(h_raw)
        self.assertEqual(h_raw, h_ws)
        self.assertEqual(h_raw, h_home)
        self.assertEqual(compute_canonical_args_hash("", ""), "")
        self.assertEqual(hub_compute_hash('{"Path": "/home/alice/Dev/proj/a.py"}', None), h_raw)
        self.assertEqual(hub_compute_hash('{"Path": "[WORKSPACE_ROOT]/a.py"}', None), h_raw)
        self.assertEqual(hub_compute_hash("{'Path': '[USER_HOME]/Dev/proj/a.py'}", None), h_raw)

    def test_legacy_db_migration_and_cli_deduplicate(self) -> None:
        """Upgrades legacy started_at index, drops 49 dup NULL rows, cleans preambles, and reconciles counters."""
        db_path = self.tmp / "legacy.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, start_time TEXT, end_time TEXT,
                duration_seconds REAL, total_steps INTEGER, model TEXT,
                workspace_path TEXT, transcript_path TEXT, file_size_bytes INTEGER,
                has_errors INTEGER, tool_call_count INTEGER, tool_error_count INTEGER,
                intervention_count INTEGER, origin_developer TEXT DEFAULT 'local',
                remote_synced_at TEXT DEFAULT NULL
            );
            CREATE TABLE steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                step_type TEXT, source TEXT, status TEXT, created_at TEXT,
                content_length INTEGER, content_snippet TEXT, has_thinking INTEGER,
                thinking_length INTEGER, tool_count INTEGER
            );
            CREATE TABLE tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                result_step_index INTEGER, tool_name TEXT, arguments_json TEXT,
                arguments_snippet TEXT, target_path TEXT, command_line TEXT,
                started_at TEXT, completed_at TEXT, duration_seconds REAL,
                status TEXT, exit_code INTEGER, error_snippet TEXT,
                is_loop_candidate INTEGER DEFAULT 0, output_length_chars INTEGER,
                output_lines INTEGER, arguments_length_chars INTEGER,
                command_category TEXT, is_truncated INTEGER DEFAULT 0
            );
            CREATE TABLE user_interventions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                created_at TEXT, prompt_text TEXT, prompt_length INTEGER,
                preceding_tool_failed INTEGER, preceding_tool_name TEXT,
                preceding_error_snippet TEXT, intervention_type TEXT
            );
            CREATE UNIQUE INDEX idx_tool_calls_uniq
                ON tool_calls(session_id, step_index, tool_name, started_at, arguments_snippet);
            """
        )
        conn.execute(
            "INSERT INTO sessions VALUES ('s-leg', '2026-10-13T08:00:00Z', '2026-10-13T08:10:00Z', 600.0, 2, 'gemini-helium', '/home/alice/Dev/proj', '/tmp/t.jsonl', 100, 0, 50, 0, 0, 'local', NULL)"
        )
        polluted_err = (
            "Created At: 2026-10-13T08:31:04+06:00\n"
            "Completed At: 2026-10-13T08:31:05+06:00\n"
            "A pre-tool hook changed the arguments of this tool call before it ran. Changed: CommandLine.\n\n\n"
            "The command exited with code 1.\nOutput:\nValueError: boom"
        )
        rows = [
            (
                "s-leg", 256, 259, "run_command", '{"CommandLine": "pytest"}',
                "{'CommandLine': 'pytest'}", None, "FAILED" if i == 49 else "SUCCESS",
                1 if i == 49 else 0, polluted_err if i in (0, 49) else None,
            )
            for i in range(50)
        ]
        conn.executemany(
            "INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at, status, exit_code, error_snippet) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        conn.close()

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = cli_main(["audit", "deduplicate", "--dry-run", "--db", str(db_path), "--json"])
        self.assertEqual(rc, 0)
        dry = json.loads(out.getvalue())
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["rows_before"], 50)
        self.assertEqual(dry["duplicates_found"], 49)
        self.assertEqual(dry["error_snippets_to_clean"], 2)
        self.assertTrue(dry["index_needs_upgrade"])

        # Dry-run MUST NOT mutate DB
        chk = sqlite3.connect(db_path)
        self.assertEqual(chk.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0], 50)
        chk.close()

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = cli_main(["audit", "deduplicate", "--db", str(db_path), "--json"])
        self.assertEqual(rc, 0)
        res = json.loads(out.getvalue())
        self.assertFalse(res["dry_run"])
        self.assertEqual(res["rows_before"], 50)
        self.assertEqual(res["rows_after"], 1)
        self.assertEqual(res["rows_dropped"], 49)
        self.assertEqual(res["error_snippets_cleaned"], 1)
        self.assertTrue(res["index_upgraded"])
        self.assertTrue(res["vacuum_executed"])

        conn = sqlite3.connect(db_path)
        tc = conn.execute("SELECT status, exit_code, error_snippet, canonical_args_hash FROM tool_calls").fetchall()
        self.assertEqual(len(tc), 1)
        self.assertEqual(tc[0][0], "FAILED")
        self.assertEqual(tc[0][1], 1)
        self.assertEqual(tc[0][2], "ValueError: boom")
        self.assertEqual(len(tc[0][3]), 16)
        sess_counts = conn.execute(
            "SELECT tool_call_count, tool_error_count, has_errors FROM sessions WHERE session_id='s-leg'"
        ).fetchone()
        self.assertEqual(sess_counts, (1, 1, 1))
        idx_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_tool_calls_uniq'"
        ).fetchone()[0]
        self.assertIn("COALESCE(canonical_args_hash", idx_sql)
        self.assertNotIn("started_at", idx_sql)
        conn.close()

    def test_pull_ingestion_computes_canonical_args_hash_and_dedups_null_started_at(self) -> None:
        """_ingest_pulled_page computes canonical_args_hash and blocks duplicate started_at=NULL rows."""
        _, conn = self._new_db()
        tc = {
            "session_id": "s1",
            "step_index": 7,
            "result_step_index": 8,
            "tool_name": "run_command",
            "arguments_json": '{"CommandLine": "ls -la"}',
            "arguments_snippet": "{'CommandLine': 'ls -la'}",
            "started_at": None,
            "status": "SUCCESS",
            "exit_code": 0,
        }
        _ingest_pulled_page(conn, [], [], [tc, dict(tc)], [], "2026-12-20T00:00:00Z")
        conn.commit()
        rows = conn.execute(
            "SELECT canonical_args_hash FROM tool_calls WHERE session_id='s1' AND step_index=7"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], compute_canonical_args_hash(tc["arguments_json"], tc["arguments_snippet"]))
        conn.close()

    def test_clean_error_snippet_preserves_bare_errors_and_strips_preambles(self) -> None:
        """Strips timing/hook/exit-code preambles, keeps bare errors intact, and slices to 200 chars."""
        polluted = (
            "Created At: 2026-10-02T14:00:31+06:00\n"
            "Completed At: 2026-10-02T14:00:32+06:00\n"
            "[Notice: Hook rewrote tool arguments (CommandLine)]\n"
            "The command exited with code 2.\n"
            "Output:\n"
            "Error: -p took '--model'"
        )
        self.assertEqual(clean_error_snippet(polluted), "Error: -p took '--model'")
        self.assertEqual(clean_error_snippet("SyntaxError: invalid syntax"), "SyntaxError: invalid syntax")
        self.assertEqual(clean_error_snippet("The command exited with code 1.\n"), "The command exited with code 1.")
        long_err = "E" * 350
        self.assertEqual(len(clean_error_snippet(long_err, max_chars=200)), 200)
        self.assertEqual(clean_error_snippet(None), "")

        # Verify extractor_steps wires clean_error_snippet + canonical_args_hash + helium model rule
        row, *_ = extract_tool_call_from_step(
            "s1", 10, 0,
            ("run_command", None, "pytest", "pytest", '{"CommandLine": "pytest"}', "{'CommandLine': 'pytest'}"),
            {11: ("FAILED", 300, 10, None, None, None, 1, False, "", False, False, False, polluted)},
            None, 0, lambda _: "test",
        )
        self.assertEqual(row["error_snippet"], "Error: -p took '--model'")
        self.assertEqual(len(row["canonical_args_hash"]), 16)
        self.assertEqual(normalize_model("gemini-4-helium").canonical_model, "gemini-helium")
        self.assertEqual(normalize_model("Gemini Helium (High)").canonical_model, "gemini-helium")
        self.assertIsNotNone(_MODEL_ID_PATTERN.search("using gemini-4-helium now"))
        self.assertIsNotNone(_MODEL_ID_PATTERN.search("using gemini-helium now"))

    def test_hub_storage_schema_and_dedup_on_null_started_at(self) -> None:
        """Server SQLite Storage initializes canonical_args_hash and blocks started_at=NULL dupes."""
        hub_db = self.tmp / "hub.db"
        storage = Storage(f"sqlite:///{hub_db}")
        try:
            tc = {
                "session_id": "hs1",
                "step_index": 3,
                "result_step_index": 4,
                "tool_name": "run_command",
                "arguments_json": '{"CommandLine": "echo ok"}',
                "arguments_snippet": "{'CommandLine': 'echo ok'}",
                "started_at": None,
                "status": "SUCCESS",
                "exit_code": 0,
            }
            storage.upsert_batch(
                [{"session_id": "hs1", "total_steps": 5, "origin_developer": "dev1"}],
                [],
                [tc, dict(tc)],
                [],
                requesting_user="dev1",
            )
            conn = sqlite3.connect(hub_db)
            cnt = conn.execute("SELECT COUNT(*) FROM tool_calls WHERE session_id='hs1'").fetchone()[0]
            h = conn.execute("SELECT canonical_args_hash FROM tool_calls WHERE session_id='hs1'").fetchone()[0]
            conn.close()
            self.assertEqual(cnt, 1)
            self.assertEqual(h, compute_canonical_args_hash(tc["arguments_json"], tc["arguments_snippet"]))
        finally:
            storage.close()

    def test_legacy_hub_sqlite_upgrade_backfills_and_dedups(self) -> None:
        """Upgrading a pre-Wave-0 SQLite hub DB preserves parallel calls and collapses NULL dupes."""
        hub_db = self.tmp / "legacy_hub.db"
        conn = sqlite3.connect(hub_db)
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, start_time TEXT, end_time TEXT,
                duration_seconds REAL, total_steps INTEGER, model TEXT,
                workspace_path TEXT, transcript_path TEXT, file_size_bytes INTEGER,
                has_errors INTEGER, tool_call_count INTEGER, tool_error_count INTEGER,
                intervention_count INTEGER, origin_developer TEXT DEFAULT 'local',
                remote_synced_at TEXT DEFAULT NULL
            );
            CREATE TABLE steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                step_type TEXT, source TEXT, status TEXT, created_at TEXT,
                content_length INTEGER, content_snippet TEXT, has_thinking INTEGER,
                thinking_length INTEGER, tool_count INTEGER
            );
            CREATE TABLE tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                result_step_index INTEGER, tool_name TEXT, arguments_json TEXT,
                arguments_snippet TEXT, target_path TEXT, command_line TEXT,
                started_at TEXT, completed_at TEXT, duration_seconds REAL,
                status TEXT, exit_code INTEGER, error_snippet TEXT,
                is_loop_candidate INTEGER DEFAULT 0, output_length_chars INTEGER,
                output_lines INTEGER, arguments_length_chars INTEGER,
                command_category TEXT, is_truncated INTEGER DEFAULT 0
            );
            CREATE TABLE user_interventions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, step_index INTEGER,
                created_at TEXT, prompt_text TEXT, prompt_length INTEGER,
                preceding_tool_failed INTEGER, preceding_tool_name TEXT,
                preceding_error_snippet TEXT, intervention_type TEXT
            );
            CREATE UNIQUE INDEX idx_tool_calls_uniq
                ON tool_calls(session_id, step_index, tool_name, started_at, arguments_snippet);
            INSERT INTO sessions (session_id, total_steps, origin_developer) VALUES ('hs-leg', 2, 'dev1');
            INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at)
                VALUES ('hs-leg', 10, NULL, 'read_file', '{"Path": "a.py"}', '{}', NULL);
            INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at)
                VALUES ('hs-leg', 10, NULL, 'read_file', '{"Path": "b.py"}', '{}', NULL);
            INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at)
                VALUES ('hs-leg', 20, 21, 'run_command', '{"CommandLine": "ls"}', '{"CommandLine": "ls"}', NULL);
            INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, arguments_snippet, started_at)
                VALUES ('hs-leg', 20, 21, 'run_command', '{"CommandLine": "ls"}', '{"CommandLine": "ls"}', NULL);
            """
        )
        conn.commit()
        conn.close()

        storage = Storage(f"sqlite:///{hub_db}")
        try:
            conn = sqlite3.connect(hub_db)
            p_rows = conn.execute(
                "SELECT canonical_args_hash FROM tool_calls WHERE session_id='hs-leg' AND step_index=10 ORDER BY id"
            ).fetchall()
            d_cnt = conn.execute(
                "SELECT COUNT(*) FROM tool_calls WHERE session_id='hs-leg' AND step_index=20"
            ).fetchone()[0]
            idx_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_tool_calls_uniq'"
            ).fetchone()[0]
            conn.close()
            self.assertEqual(len(p_rows), 2)
            self.assertNotEqual(p_rows[0][0], p_rows[1][0])
            self.assertEqual(d_cnt, 1)
            self.assertIn("COALESCE(canonical_args_hash", idx_sql)
            self.assertNotIn("started_at", idx_sql)
        finally:
            storage.close()

    def test_postgres_hub_dedup_migration_sql_contract(self) -> None:
        """Postgres dedup migration checks pg_indexes, backfills hashes, drops legacy index, dedups, and recreates COALESCE index."""
        executed: list[str] = []
        updates: list[tuple[str, int]] = []

        class _FakeCursor:
            def __init__(self) -> None:
                self._last = ""
                self._fetched = False

            def __enter__(self) -> "_FakeCursor":
                return self

            def __exit__(self, *_: object) -> None:
                return None

            def execute(self, sql: str, params: object = None) -> None:
                executed.append(" ".join(sql.split()))
                self._last = sql
                self._fetched = False
                if "UNNEST" in sql and isinstance(params, tuple) and len(params) == 2:
                    ids, hashes = params
                    updates.extend(zip(hashes, ids))

            def fetchone(self) -> tuple[object, ...]:
                if "to_regclass" in self._last:
                    return ("tool_calls",)
                return ("CREATE UNIQUE INDEX idx_tool_calls_uniq ON tool_calls(session_id, step_index, tool_name, started_at, arguments_snippet)",)

            def fetchmany(self, _: int) -> list[tuple[int, str, str]]:
                if not self._fetched:
                    self._fetched = True
                    return [(1, '{"Path": "/home/alice/Dev/proj/a.py"}', "{}")]
                return []

            def executemany(self, sql: str, params: list[tuple[str, int]]) -> None:
                executed.append(" ".join(sql.split()))
                updates.extend(params)

        class _FakeConn:
            def cursor(self) -> _FakeCursor:
                return _FakeCursor()

        self.assertTrue(ensure_tool_calls_dedup_schema_postgres(_FakeConn()))
        joined = "\n".join(executed)
        self.assertIn("pg_indexes", joined)
        self.assertIn("UNNEST(%s::bigint[])", joined)
        self.assertIn("DROP INDEX IF EXISTS idx_tool_calls_uniq", joined)
        self.assertIn("DELETE FROM tool_calls WHERE id IN", joined)
        self.assertIn("ROW_NUMBER() OVER", joined)
        self.assertIn("COALESCE(result_step_index, -1), COALESCE(canonical_args_hash, '')", joined)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][0], hub_compute_hash('{"Path": "/home/alice/Dev/proj/a.py"}', "{}"))
        from server.storage_dedup import _backfill_empty_hashes
        self.assertEqual(_backfill_empty_hashes(_FakeCursor(), _FakeCursor(), "%s", is_postgres=True), 1)

    def test_ensure_tool_calls_dedup_schema_idempotent_on_fresh_db(self) -> None:
        """ensure_tool_calls_dedup_schema and ensure_telemetry_schema are idempotent."""
        _, conn = self._new_db("idem.db")
        self.assertFalse(ensure_tool_calls_dedup_schema(conn))
        ensure_telemetry_schema(conn)
        self.assertFalse(ensure_tool_calls_dedup_schema(conn))
        conn.close()

    def test_upsert_tool_call_rows_uses_covering_unique_index_and_preserves_semantics(self) -> None:
        """All lookup queries in upsert_tool_call_rows use COVERING INDEX idx_tool_calls_uniq (never idx_tools_name/SCAN)."""
        from harness.telemetry.schema import (
            _TOOL_CALL_COMPLETED_EXISTS_SQL,
            _TOOL_CALL_EXACT_EXISTS_SQL,
            _TOOL_CALL_INFLIGHT_ID_SQL,
            upsert_tool_call_rows,
        )

        _, conn = self._new_db("eqp.db")
        try:
            ensure_tool_calls_dedup_schema(conn)
            for label, sql, params in (
                ("exact_exists", _TOOL_CALL_EXACT_EXISTS_SQL, ("s1", 1, "run_command", 2, "abc")),
                ("inflight_id", _TOOL_CALL_INFLIGHT_ID_SQL, ("s1", 1, "run_command", "abc")),
                ("completed_exists", _TOOL_CALL_COMPLETED_EXISTS_SQL, ("s1", 1, "run_command", "abc")),
            ):
                plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
                plan_text = " | ".join(str(r[3]) for r in plan_rows)
                # Newer SQLite releases (e.g., Python 3.14) report USING INDEX rather than
                # USING COVERING INDEX for expression indexes; both use the unique index directly.
                self.assertIn("INDEX idx_tool_calls_uniq", plan_text, f"{label}: {plan_text}")
                self.assertNotIn("idx_tools_name", plan_text, f"{label}: {plan_text}")
                self.assertNotIn("SCAN ", plan_text, f"{label}: {plan_text}")

            # Semantics: in-flight (NULL) -> completed (N) upgrade & duplicate suppression
            conn.execute(
                "INSERT INTO sessions (session_id, start_time) VALUES ('s-eqp', '2026-12-27T00:00:00Z')"
            )
            cur = conn.cursor()
            base_row = {
                "session_id": "s-eqp",
                "step_index": 5,
                "result_step_index": None,
                "tool_name": "run_command",
                "arguments_json": '{"cmd":"echo ok"}',
                "arguments_snippet": '{"cmd":"echo ok"}',
                "canonical_args_hash": "hash-1",
                "status": "pending",
            }
            upsert_tool_call_rows(cur, [base_row])
            upsert_tool_call_rows(cur, [{**base_row, "result_step_index": 6, "status": "success"}])
            # Duplicate completed row & late in-flight row must both be suppressed
            upsert_tool_call_rows(cur, [{**base_row, "result_step_index": 6, "status": "success"}])
            upsert_tool_call_rows(cur, [base_row])
            conn.commit()

            rows = conn.execute(
                "SELECT step_index, result_step_index, status FROM tool_calls WHERE session_id = 's-eqp'"
            ).fetchall()
            self.assertEqual(rows, [(5, 6, "success")])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
