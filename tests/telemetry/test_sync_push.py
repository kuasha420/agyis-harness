#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit Tests for Telemetry Sync Push Retry and Jitter Backoff (Issue #55).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch
import urllib.error

import pytest

from harness import __version__
from harness.telemetry.extractor import upsert_session_telemetry
from harness.telemetry.models import (
    calculate_duration,
    normalize_child_rows,
    normalize_session_row_timestamps,
    parse_iso_ts,
)
from harness.telemetry.schema import ensure_sync_columns, init_db

pytestmark = pytest.mark.unit
from harness.telemetry.sync.client import verify_auth_token
from harness.telemetry.sync.constants import PENDING_PUSH_WHERE_SQL
from harness.telemetry.sync.coordinator import sync_telemetry
from harness.telemetry.sync.pull import pull_remote_sessions
from harness.telemetry.sync.push import push_local_sessions


def _make_http_error(code: int, msg: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="http://hub.test/api/v1/sync/push",
        code=code,
        msg=msg,
        hdrs=MagicMock(),
        fp=io.BytesIO(msg.encode("utf-8")),
    )


class _FakeHTTPResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestSyncPushRetryBackoff(unittest.TestCase):
    """Verifies retry backoff calculations and behavior on 502/503/504 transient errors."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "telemetry.db"
        conn = sqlite3.connect(self.db_path)
        init_db(conn)
        cur = conn.cursor()
        # Insert a sample unsynced session
        cur.execute("""
            INSERT INTO sessions (session_id, start_time, duration_seconds, origin_developer, remote_synced_at)
            VALUES ('test-sess-001', '2026-11-08T00:00:00Z', 5.0, 'local', NULL)
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch("random.uniform", return_value=0.5)
    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_retry_on_502_503_504_with_jitter_backoff(self, mock_urlopen, mock_sleep, mock_random):
        """Verifies exponential jitter backoff is calculated and invoked on 502/503/504."""
        err_503 = _make_http_error(503, "Service Unavailable")
        sleep_calls = []
        mock_sleep.side_effect = sleep_calls.append
        mock_urlopen.side_effect = [err_503, _FakeHTTPResponse(b'{"status": "ok"}')]

        result = push_local_sessions(
            endpoint="https://hub.test",
            token="test-token",
            db_path=self.db_path,
            retry_backoff=1.0,
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["sessions_pushed"], 1)
        self.assertEqual(len(sleep_calls), 1)
        # Attempt 0: (2 ** 0) + 0.5 = 1.5
        self.assertEqual(sleep_calls[0], 1.5)
        err_503.close()

    @patch("random.uniform", return_value=0.25)
    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_retry_multiple_attempts_backoff_progression(self, mock_urlopen, mock_sleep, mock_random):
        """Verifies attempt 0 and attempt 1 exponential progression."""
        err_502 = _make_http_error(502, "Bad Gateway")
        err_504 = _make_http_error(504, "Gateway Timeout")
        sleep_calls = []
        mock_sleep.side_effect = sleep_calls.append
        mock_urlopen.side_effect = [err_502, err_504, _FakeHTTPResponse(b'{"status": "ok"}')]

        result = push_local_sessions(
            endpoint="https://hub.test",
            token="test-token",
            db_path=self.db_path,
            retry_backoff=1.0,
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["sessions_pushed"], 1)
        self.assertEqual(len(sleep_calls), 2)
        # Attempt 0: (2 ** 0) + 0.25 = 1.25; Attempt 1: (2 ** 1) + 0.25 = 2.25
        self.assertEqual(sleep_calls, [1.25, 2.25])
        err_502.close()
        err_504.close()

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_fast_path_when_backoff_is_zero(self, mock_urlopen, mock_sleep):
        """Verifies fast path when eff_backoff == 0.0 (time.sleep never called)."""
        err_503 = _make_http_error(503, "Service Unavailable")
        sleep_calls = []
        mock_sleep.side_effect = sleep_calls.append
        mock_urlopen.side_effect = [err_503, _FakeHTTPResponse(b'{"status": "ok"}')]

        result = push_local_sessions(
            endpoint="https://hub.test",
            token="test-token",
            db_path=self.db_path,
            retry_backoff=0.0,
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["sessions_pushed"], 1)
        self.assertEqual(sleep_calls, [])
        err_503.close()

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_fast_fail_on_4xx_without_retry(self, mock_urlopen, mock_sleep):
        """Verifies 4xx errors fail immediately without retry or sleep."""
        err_403 = _make_http_error(403, "Forbidden")
        mock_urlopen.side_effect = err_403

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            push_local_sessions(
                endpoint="https://hub.test",
                token="test-token",
                db_path=self.db_path,
                retry_backoff=1.0,
            )

        self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()
        ctx.exception.close()


class TestLocalDirtySyncIssue138(unittest.TestCase):
    """Verifies Wave 3A-2 (Issue #138) local_dirty tracking, PENDING_PUSH_WHERE_SQL, and migration."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp_dir.name)
        self.db_path = self.tmp / "telemetry.db"
        conn = sqlite3.connect(self.db_path)
        init_db(conn)
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch("urllib.request.urlopen")
    def test_pull_include_self_growth_coordinator_and_push_cycle(self, mock_urlopen):
        """Pull --include-self -> local growth -> upsert -> coordinator count -> push -> local_dirty=0."""
        pull_payload = {
            "sessions": [{
                "session_id": "self-sess-1",
                "start_time": "2026-12-01T10:00:00Z",
                "end_time": "2026-12-01T10:05:00Z",
                "total_steps": 3,
                "file_size_bytes": 500,
                "tool_call_count": 1,
                "origin_developer": "kuasha420",
                "remote_synced_at": "2026-12-01T10:06:00Z",
                "source_kind": "transcript",
                "server_seq": 10,
            }],
            "steps": [],
            "tool_calls": [],
            "user_interventions": [],
            "next_cursor": None,
        }
        pull_resp = MagicMock()
        pull_resp.read.return_value = json.dumps(pull_payload).encode("utf-8")
        pull_resp.__enter__.return_value = pull_resp
        mock_urlopen.return_value = pull_resp

        pull_remote_sessions(
            endpoint="https://hub.test",
            token="tok",
            db_path=self.db_path,
            include_self=True,
            retry_backoff=0.0,
        )

        # Verify User-Agent on pull
        pull_req = mock_urlopen.call_args[0][0]
        self.assertEqual(pull_req.get_header("User-agent"), f"agyis-harness/{__version__}")

        conn = sqlite3.connect(self.db_path)
        row = conn.execute(
            "SELECT origin_developer, remote_synced_at, local_dirty FROM sessions WHERE session_id = 'self-sess-1'"
        ).fetchone()
        self.assertEqual(row[0], "kuasha420")
        self.assertIsNotNone(row[1])
        self.assertEqual(row[2], 0)

        # Simulate local transcript growth
        upsert_session_telemetry(
            conn,
            {
                "session_id": "self-sess-1",
                "start_time": "2026-12-01T10:00:00Z",
                "end_time": "2026-12-01T10:10:00Z",
                "total_steps": 5,
                "file_size_bytes": 900,
                "tool_call_count": 2,
                "origin_developer": "local",
                "source_kind": "transcript",
                "local_dirty": 1,
            },
            [], [], [],
        )
        row_dirty = conn.execute(
            "SELECT origin_developer, remote_synced_at, local_dirty FROM sessions WHERE session_id = 'self-sess-1'"
        ).fetchone()
        self.assertEqual(row_dirty[0], "kuasha420")
        self.assertIsNone(row_dirty[1])
        self.assertEqual(row_dirty[2], 1)
        conn.close()

        # Coordinator interactive pending count & push
        push_resp = MagicMock()
        push_resp.read.return_value = b'{"status": "ok"}'
        push_resp.__enter__.return_value = push_resp
        mock_urlopen.reset_mock()
        mock_urlopen.return_value = push_resp

        with patch("builtins.input", return_value="y"), patch("builtins.print") as mock_print:
            res = sync_telemetry(
                direction="push",
                interactive=True,
                endpoint="https://hub.test",
                token="tok",
                db_path=self.db_path,
                retry_backoff=0.0,
            )

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["push"]["sessions_pushed"], 1)
        printed = " ".join(str(c) for c in mock_print.call_args_list)
        self.assertIn("Pending local sessions to push: 1", printed)

        conn = sqlite3.connect(self.db_path)
        row_pushed = conn.execute(
            "SELECT remote_synced_at, local_dirty FROM sessions WHERE session_id = 'self-sess-1'"
        ).fetchone()
        self.assertIsNotNone(row_pushed[0])
        self.assertEqual(row_pushed[1], 0)

        # Re-extracting unchanged data preserves remote_synced_at and local_dirty=0
        upsert_session_telemetry(
            conn,
            {
                "session_id": "self-sess-1",
                "start_time": "2026-12-01T10:00:00Z",
                "end_time": "2026-12-01T10:10:00Z",
                "total_steps": 5,
                "file_size_bytes": 900,
                "tool_call_count": 2,
                "origin_developer": "local",
                "source_kind": "transcript",
                "local_dirty": 1,
            },
            [], [], [],
        )
        row_unchanged = conn.execute(
            "SELECT remote_synced_at, local_dirty FROM sessions WHERE session_id = 'self-sess-1'"
        ).fetchone()
        self.assertEqual(row_unchanged[0], row_pushed[0])
        self.assertEqual(row_unchanged[1], 0)
        conn.close()

    @patch("urllib.request.urlopen")
    def test_unedited_teammate_anti_echo_and_wire_payload_strip(self, mock_urlopen):
        """Teammate sessions are never pushed; local_dirty is stripped from wire payloads."""
        pull_payload = {
            "sessions": [{
                "session_id": "peer-sess-1",
                "start_time": "2026-12-01T09:00:00Z",
                "total_steps": 4,
                "origin_developer": "teammate-1",
                "remote_synced_at": "2026-12-01T09:05:00Z",
                "server_seq": 5,
            }],
            "steps": [],
            "tool_calls": [],
            "user_interventions": [],
            "next_cursor": None,
        }
        requests_seen = []

        def _fake_urlopen(req, *args, **kwargs):
            requests_seen.append(req)
            if len(requests_seen) == 1:
                return _FakeHTTPResponse(json.dumps(pull_payload).encode("utf-8"))
            return _FakeHTTPResponse(b'{"status": "ok"}')

        mock_urlopen.side_effect = _fake_urlopen

        pull_remote_sessions(
            endpoint="https://hub.test",
            token="tok",
            db_path=self.db_path,
            all_developers=True,
            retry_backoff=0.0,
        )

        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sessions (session_id, start_time, origin_developer, remote_synced_at, local_dirty) "
            "VALUES ('local-dirty-1', '2026-12-01T11:00:00Z', 'local', NULL, 1)"
        )
        conn.commit()
        conn.close()

        res = push_local_sessions(
            endpoint="https://hub.test",
            token="tok",
            db_path=self.db_path,
            retry_backoff=0.0,
        )
        self.assertEqual(res["sessions_pushed"], 1)
        push_req = requests_seen[-1]
        self.assertEqual(push_req.get_header("User-agent"), f"agyis-harness/{__version__}")
        wire_payload = json.loads(push_req.data.decode("utf-8"))
        self.assertEqual([s["session_id"] for s in wire_payload["sessions"]], ["local-dirty-1"])
        self.assertNotIn("local_dirty", wire_payload["sessions"][0])

        # Verify client.verify_auth_token User-Agent as well
        auth_resp = MagicMock()
        auth_resp.read.return_value = b'{"status": "ok"}'
        auth_resp.__enter__.return_value = auth_resp
        mock_urlopen.reset_mock()
        mock_urlopen.return_value = auth_resp
        verify_auth_token(endpoint="https://hub.test", token="tok")
        auth_req = mock_urlopen.call_args[0][0]
        self.assertEqual(auth_req.get_header("User-agent"), f"agyis-harness/{__version__}")

    def test_richer_source_enrichment_marks_local_dirty(self):
        """Richer-source metadata enrichment marks local_dirty=1 only when metadata actually changes."""
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sessions ("
            "session_id, start_time, total_steps, source_kind, transcript_path, "
            "origin_developer, remote_synced_at, total_input_tokens, local_dirty"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "rich-1", "2026-12-01T08:00:00Z", 5, "transcript_full", "/tmp/transcript_full.jsonl",
                "kuasha420", "2026-12-01T08:05:00Z", 100, 0,
            ),
        )
        conn.commit()

        # Enrich with higher token count -> local_dirty becomes 1, origin_developer intact
        upsert_session_telemetry(
            conn,
            {
                "session_id": "rich-1",
                "source_kind": "sqlite_db",
                "transcript_path": "/tmp/rich-1.db",
                "total_input_tokens": 500,
            },
            [], [], [],
        )
        row = conn.execute(
            "SELECT origin_developer, total_input_tokens, local_dirty FROM sessions WHERE session_id = 'rich-1'"
        ).fetchone()
        self.assertEqual(row, ("kuasha420", 500, 1))

        # Reset local_dirty=0 and enrich with equal (non-increasing) metadata -> stays 0
        conn.execute("UPDATE sessions SET local_dirty = 0 WHERE session_id = 'rich-1'")
        conn.commit()
        upsert_session_telemetry(
            conn,
            {
                "session_id": "rich-1",
                "source_kind": "sqlite_db",
                "transcript_path": "/tmp/rich-1.db",
                "total_input_tokens": 500,
            },
            [], [], [],
        )
        row2 = conn.execute(
            "SELECT origin_developer, total_input_tokens, local_dirty FROM sessions WHERE session_id = 'rich-1'"
        ).fetchone()
        self.assertEqual(row2, ("kuasha420", 500, 0))
        conn.close()

    def test_legacy_migration_recovers_stranded_rows_without_repush(self):
        """ensure_sync_columns adds local_dirty, backfills NULL-synced rows to 1, and leaves synced rows at 0."""
        legacy_db = self.tmp / "legacy_138.db"
        conn = sqlite3.connect(legacy_db)
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                start_time TEXT,
                origin_developer TEXT DEFAULT 'local',
                remote_synced_at TEXT DEFAULT NULL
            );
            INSERT INTO sessions (session_id, start_time, origin_developer, remote_synced_at)
            VALUES
                ('synced-row', '2026-11-01T00:00:00Z', 'local', '2026-11-01T01:00:00Z'),
                ('stranded-row', '2026-11-02T00:00:00Z', 'local', NULL);
            """
        )
        ensure_sync_columns(conn)

        cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        self.assertIn("local_dirty", cols)
        idxs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
        self.assertIn("idx_sessions_local_dirty", idxs)

        rows = dict(conn.execute("SELECT session_id, local_dirty FROM sessions").fetchall())
        self.assertEqual(rows["synced-row"], 0)
        self.assertEqual(rows["stranded-row"], 1)

        pending = [
            r[0] for r in conn.execute(f"SELECT session_id FROM sessions WHERE {PENDING_PUSH_WHERE_SQL}").fetchall()
        ]
        self.assertEqual(pending, ["stranded-row"])

        # Idempotent second call does not flip synced-row
        ensure_sync_columns(conn)
        rows_after = dict(conn.execute("SELECT session_id, local_dirty FROM sessions").fetchall())
        self.assertEqual(rows_after["synced-row"], 0)
        self.assertEqual(rows_after["stranded-row"], 1)
        conn.close()

        # upsert_session_telemetry auto-migrates a pre-local_dirty DB on first write
        pre_dirty_db = self.tmp / "pre_dirty.db"
        pconn = sqlite3.connect(pre_dirty_db)
        pconn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, start_time TEXT, end_time TEXT,
                duration_seconds REAL, total_steps INTEGER, model TEXT,
                workspace_path TEXT, transcript_path TEXT, file_size_bytes INTEGER,
                has_errors INTEGER, tool_call_count INTEGER, tool_error_count INTEGER,
                intervention_count INTEGER, origin_developer TEXT DEFAULT 'local',
                remote_synced_at TEXT DEFAULT NULL, source_kind TEXT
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
            """
        )
        upsert_session_telemetry(
            pconn,
            {"session_id": "auto-mig-1", "start_time": "2026-12-01T00:00:00Z", "total_steps": 1, "local_dirty": 1},
            [], [], [],
        )
        self.assertEqual(
            pconn.execute("SELECT local_dirty FROM sessions WHERE session_id = 'auto-mig-1'").fetchone()[0],
            1,
        )
        pconn.close()

    def test_models_timestamp_and_row_normalization_helpers(self):
        """Verifies parse_iso_ts, calculate_duration, and row timestamp normalization contracts."""
        self.assertIsNone(parse_iso_ts(""))
        self.assertIsNone(calculate_duration("2026-01-01T00:00:00Z", None))
        self.assertEqual(calculate_duration("2026-01-01T00:00:00", "2026-01-01T00:00:10Z"), 10.0)
        norm_sess = normalize_session_row_timestamps({"start_time": "2026-01-01T00:00:00+00:00"})
        self.assertEqual(norm_sess["start_time"], "2026-01-01T00:00:00Z")
        ns, nt, ni = normalize_child_rows(
            [{"created_at": "2026-01-01T00:00:00+00:00"}],
            [{"started_at": "2026-01-01T00:00:00+00:00"}],
            [{"created_at": "2026-01-01T00:00:00+00:00"}],
        )
        self.assertEqual(ns[0]["created_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(nt[0]["started_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(ni[0]["created_at"], "2026-01-01T00:00:00Z")

    def test_midflight_session_update_preserves_local_dirty(self):
        """P1-RT-1: Mid-flight DB modification during HTTP POST must keep local_dirty=1."""
        conn = sqlite3.connect(self.db_path)
        upsert_session_telemetry(
            conn,
            {
                "session_id": "midflight-sess",
                "start_time": "2026-12-01T10:00:00Z",
                "end_time": "2026-12-01T10:05:00Z",
                "total_steps": 3,
                "file_size_bytes": 500,
                "origin_developer": "local",
                "source_kind": "transcript",
                "local_dirty": 1,
            },
            [], [], [],
        )
        conn.execute(
            """
            INSERT INTO sessions (session_id, start_time, origin_developer, remote_synced_at, local_dirty)
            VALUES ('unmodified-null-sess', '2026-12-01T10:01:00Z', 'local', NULL, 1)
            """
        )
        conn.commit()
        conn.close()

        def _simulate_midflight_harvest(*_args, **_kwargs):
            c = sqlite3.connect(self.db_path)
            upsert_session_telemetry(
                c,
                {
                    "session_id": "midflight-sess",
                    "start_time": "2026-12-01T10:00:00Z",
                    "end_time": "2026-12-01T10:10:00Z",
                    "total_steps": 6,
                    "file_size_bytes": 1100,
                    "origin_developer": "local",
                    "source_kind": "transcript",
                    "local_dirty": 1,
                },
                [], [], [],
            )
            c.close()
            return _FakeHTTPResponse(b'{"status": "ok"}')

        with patch("urllib.request.urlopen", side_effect=_simulate_midflight_harvest):
            res = push_local_sessions(
                endpoint="https://hub.test",
                token="tok",
                db_path=self.db_path,
                retry_backoff=0.0,
            )

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["sessions_pushed"], 2)

        check_conn = sqlite3.connect(self.db_path)
        mid_row = check_conn.execute(
            "SELECT local_dirty, remote_synced_at, total_steps FROM sessions WHERE session_id = 'midflight-sess'"
        ).fetchone()
        unmod_row = check_conn.execute(
            "SELECT local_dirty, remote_synced_at FROM sessions WHERE session_id = 'unmodified-null-sess'"
        ).fetchone()
        check_conn.close()

        self.assertEqual(mid_row[0], 1)
        self.assertIsNone(mid_row[1])
        self.assertEqual(mid_row[2], 6)
        self.assertEqual(unmod_row[0], 0)
        self.assertIsNotNone(unmod_row[1])


if __name__ == "__main__":
    unittest.main()
