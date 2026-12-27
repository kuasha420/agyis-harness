# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for P1-5 in-flight vs completed tool_calls dedup root-cause fix."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from harness.telemetry.extractor_steps import upsert_child_rows
from harness.telemetry.integrity import audit_database_integrity
from harness.telemetry.schema import init_db
from harness.telemetry.sync.pull import _ingest_pulled_page


def _make_tool_call(
    *,
    session_id: str = "5d145c17-test-session",
    step_index: int = 128,
    result_step_index: int | None = None,
    tool_name: str = "run_command",
    arguments_json: str = '{"CommandLine": "git status"}',
    arguments_snippet: str = "{'CommandLine': 'git status'}",
    status: str = "IN_FLIGHT",
    exit_code: int | None = None,
    completed_at: str | None = None,
    duration_seconds: float | None = None,
    output_length_chars: int = 0,
    output_lines: int = 0,
    error_snippet: str | None = None,
    started_at: str | None = "2026-12-27T09:00:00Z",
    command_line: str | None = "git status",
    command_category: str | None = "git",
) -> dict:
    return {
        "session_id": session_id,
        "step_index": step_index,
        "result_step_index": result_step_index,
        "tool_name": tool_name,
        "arguments_json": arguments_json,
        "arguments_snippet": arguments_snippet,
        "target_path": None,
        "command_line": command_line,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_seconds": duration_seconds,
        "status": status,
        "exit_code": exit_code,
        "error_snippet": error_snippet,
        "is_loop_candidate": 0,
        "output_length_chars": output_length_chars,
        "output_lines": output_lines,
        "arguments_length_chars": len(arguments_json),
        "command_category": command_category,
        "is_truncated": 0,
    }


class TestP1InFlightToolDedup(unittest.TestCase):
    """Validates in-place NULL->completed upgrade in extractor_steps.py and sync/pull.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_db(self, session_id: str = "5d145c17-test-session") -> tuple[Path, sqlite3.Connection]:
        db_path = self.tmp / "telemetry.db"
        conn = sqlite3.connect(db_path)
        init_db(conn)
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, model,
                workspace_path, client_surface, source_kind, origin_developer,
                origin_machine, has_errors, tool_call_count, tool_error_count, intervention_count
            ) VALUES (?, '2026-12-27T09:00:00Z', '2026-12-27T09:01:00Z', 1, 'Gemini',
                      '/home/alice/Dev/proj', 'desktop', 'transcript_full', 'local',
                      'workstation', 0, 1, 0, 0)
            """,
            (session_id,),
        )
        conn.execute(
            "INSERT INTO steps (session_id, step_index, step_type, source, status) "
            "VALUES (?, 128, 'MODEL', 'agent', 'DONE')",
            (session_id,),
        )
        conn.commit()
        return db_path, conn

    def test_inflight_then_completed_upgrades_in_place_and_passes_audit(self) -> None:
        """Reproduces 5d145c17 step 128: NULL -> 130 upgrades single row in place."""
        db_path, conn = self._new_db()
        cur = conn.cursor()

        inflight = _make_tool_call(
            step_index=128,
            result_step_index=None,
            status="IN_FLIGHT",
            exit_code=None,
            output_length_chars=0,
            output_lines=0,
        )
        upsert_child_rows(cur, [], [inflight], [])
        conn.commit()

        completed = _make_tool_call(
            step_index=128,
            result_step_index=130,
            status="SUCCESS",
            exit_code=0,
            completed_at="2026-12-27T09:00:02Z",
            duration_seconds=2.0,
            output_length_chars=240,
            output_lines=12,
        )
        upsert_child_rows(cur, [], [completed], [])
        conn.commit()

        rows = conn.execute(
            "SELECT result_step_index, status, exit_code, completed_at, duration_seconds, "
            "output_length_chars, output_lines "
            "FROM tool_calls WHERE session_id='5d145c17-test-session' AND step_index=128"
        ).fetchall()
        conn.close()

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], (130, "SUCCESS", 0, "2026-12-27T09:00:02Z", 2.0, 240, 12))

        audit = audit_database_integrity(db_path=db_path)
        self.assertTrue(audit["healthy"], msg=f"Unexpected audit result: {audit}")
        self.assertEqual(audit["duplicate_tool_calls"]["total"], 0)
        self.assertEqual(audit["counter_mismatches"]["tool_call_count"], 0)

    def test_completed_then_stale_null_does_not_duplicate(self) -> None:
        """When a completed row already exists, a stale NULL row is ignored."""
        _, conn = self._new_db()
        cur = conn.cursor()

        completed = _make_tool_call(
            step_index=131,
            result_step_index=133,
            status="FAILED",
            exit_code=1,
            error_snippet="boom",
            output_length_chars=42,
            output_lines=3,
        )
        stale_null = _make_tool_call(
            step_index=131,
            result_step_index=None,
            status="IN_FLIGHT",
            exit_code=None,
        )
        upsert_child_rows(cur, [], [completed], [])
        upsert_child_rows(cur, [], [stale_null], [])
        conn.commit()

        rows = conn.execute(
            "SELECT result_step_index, status, exit_code, error_snippet "
            "FROM tool_calls WHERE session_id='5d145c17-test-session' AND step_index=131"
        ).fetchall()
        conn.close()

        self.assertEqual(rows, [(133, "FAILED", 1, "boom")])

    def test_identical_parallel_calls_with_distinct_result_step_index_both_preserved(self) -> None:
        """Two genuinely identical parallel calls with result_step_index 130 and 131 both survive."""
        _, conn = self._new_db()
        cur = conn.cursor()

        call_a = _make_tool_call(step_index=128, result_step_index=130, status="SUCCESS", exit_code=0)
        call_b = _make_tool_call(step_index=128, result_step_index=131, status="SUCCESS", exit_code=0)
        upsert_child_rows(cur, [], [call_a, call_b], [])
        conn.commit()

        got = conn.execute(
            "SELECT result_step_index FROM tool_calls "
            "WHERE session_id='5d145c17-test-session' AND step_index=128 "
            "ORDER BY result_step_index"
        ).fetchall()
        conn.close()

        self.assertEqual(got, [(130,), (131,)])

    def test_same_batch_null_and_completed_collapse(self) -> None:
        """Both (NULL, completed) and (completed, NULL) in one batch collapse to a single completed row."""
        _, conn = self._new_db()
        cur = conn.cursor()

        n1 = _make_tool_call(step_index=128, result_step_index=None, status="IN_FLIGHT")
        c1 = _make_tool_call(step_index=128, result_step_index=130, status="SUCCESS", exit_code=0, output_length_chars=99)
        c2 = _make_tool_call(step_index=131, result_step_index=135, status="SUCCESS", exit_code=0, output_length_chars=77)
        n2 = _make_tool_call(step_index=131, result_step_index=None, status="IN_FLIGHT")
        upsert_child_rows(cur, [], [n1, c1, c2, n2], [])
        conn.commit()

        got = conn.execute(
            "SELECT step_index, result_step_index, status, output_length_chars "
            "FROM tool_calls WHERE session_id='5d145c17-test-session' ORDER BY step_index"
        ).fetchall()
        conn.close()

        self.assertEqual(got, [(128, 130, "SUCCESS", 99), (131, 135, "SUCCESS", 77)])

    def test_pull_ingest_upgrades_inflight_row_without_duplicate(self) -> None:
        """_ingest_pulled_page upgrades existing NULL tool_calls row in place when session is not replaced."""
        _, conn = self._new_db()
        inflight = _make_tool_call(step_index=128, result_step_index=None, status="IN_FLIGHT")
        upsert_child_rows(conn.cursor(), [], [inflight], [])
        conn.commit()

        # Pull contains ONLY tool_calls for the existing session (no pulled_sessions entry -> no DELETE)
        completed = _make_tool_call(
            step_index=128,
            result_step_index=130,
            status="SUCCESS",
            exit_code=0,
            completed_at="2026-12-27T09:00:05Z",
            duration_seconds=5.0,
            output_length_chars=512,
            output_lines=20,
        )
        _ingest_pulled_page(conn, [], [], [completed], [], "2026-12-27T09:01:00Z")
        conn.commit()

        # Reverse order stale NULL pull must also not create a duplicate
        _ingest_pulled_page(conn, [], [], [inflight], [], "2026-12-27T09:02:00Z")
        conn.commit()

        rows = conn.execute(
            "SELECT result_step_index, status, exit_code, output_length_chars, output_lines "
            "FROM tool_calls WHERE session_id='5d145c17-test-session' AND step_index=128"
        ).fetchall()
        conn.close()

        self.assertEqual(rows, [(130, "SUCCESS", 0, 512, 20)])


if __name__ == "__main__":
    unittest.main()
