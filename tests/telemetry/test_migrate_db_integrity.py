# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for post-merge DB integrity preservation in migrate_db.py:
- UTC normalization during ingestion across sessions, steps, tool_calls, user_interventions, sync_watermarks
- Automatic post-merge deduplication + integrity reconciliation leaving target strictly HEALTHY
- Strict read-only dry_run=True guarantee (zero bytes modified)
- auto_repair=False / CLI --no-repair opt-out behavior
- Timezone-aware start_time/end_time comparison during session merge
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.telemetry import migrate_db
from harness.telemetry.integrity import audit_database_integrity
from harness.telemetry.schema import init_db

pytestmark = pytest.mark.unit


def _init_modern_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    init_db(conn)
    return conn


def _init_legacy_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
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
    )
    return conn


class TestMigrateDbIntegrity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.env_patch = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_MACHINE_ID": "test-steamdeck",
            },
            clear=False,
        )
        self.env_patch.start()
        self.target = self.root / "canonical" / "telemetry.db"
        self.legacy_src = self.root / "legacy" / "telemetry.db"
        self.modern_src = self.root / "modern" / "telemetry.db"

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def _populate_dirty_fixture(self) -> None:
        # Target DB: pre-existing non-UTC timestamps and stale session counters.
        tgt = _init_modern_db(self.target)
        tgt.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, remote_synced_at,
                total_steps, tool_call_count, tool_error_count, intervention_count,
                has_errors, model, origin_developer, origin_machine, client_surface
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-shared",
                "2026-10-06T08:15:00+06:00",
                "2026-10-06T09:00:00",
                "2026-10-06T09:05:00+06:00",
                99,
                50,
                0,
                7,
                0,
                "gemini-4-neon",
                "local",
                "test-steamdeck",
                "cli",
            ),
        )
        tgt.execute(
            "INSERT INTO steps (session_id, step_index, step_type, created_at, content_snippet) VALUES (?, ?, ?, ?, ?)",
            ("s-shared", 1, "USER", "2026-10-06T08:16:00", "hello"),
        )
        tgt.execute(
            """
            INSERT INTO tool_calls (
                session_id, step_index, result_step_index, tool_name,
                arguments_json, arguments_snippet, started_at, completed_at,
                status, exit_code, canonical_args_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-shared",
                2,
                3,
                "run_command",
                '{"CommandLine": "git status"}',
                '{"CommandLine": "git status"}',
                "2026-10-06T08:17:00+06:00",
                "2026-10-06T08:17:05+06:00",
                "SUCCESS",
                0,
                "",
            ),
        )
        tgt.execute(
            "INSERT INTO user_interventions (session_id, step_index, created_at, prompt_text) VALUES (?, ?, ?, ?)",
            ("s-shared", 1, "2026-10-06T08:18:00+06:00", "check status"),
        )
        tgt.execute(
            "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) VALUES (?, ?, ?, ?)",
            ("global", "2026-10-06T09:05:00+06:00", 42, "2026-10-06T09:05:00+06:00"),
        )
        tgt.commit()
        tgt.close()

        # Legacy source DB: non-UTC offset + naive ISO, duplicate tool_calls, stale counters.
        leg = _init_legacy_db(self.legacy_src)
        leg.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, model,
                tool_call_count, tool_error_count, intervention_count, has_errors
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-shared",
                "2026-10-06T08:10:00+06:00",
                "2026-10-06T09:30:00",
                120,
                "gemini-4-neon",
                88,
                3,
                9,
                1,
            ),
        )
        leg.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, model,
                tool_call_count, tool_error_count, intervention_count, has_errors
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-legacy",
                "2026-10-06T08:15:00+06:00",
                "2026-10-06T04:00:00",
                77,
                "gemini-4-neon",
                44,
                0,
                5,
                0,
            ),
        )
        leg.execute(
            "INSERT INTO steps (session_id, step_index, step_type, created_at, content_snippet) VALUES (?, ?, ?, ?, ?)",
            ("s-shared", 2, "MODEL", "2026-10-06T08:20:00+06:00", "running"),
        )
        leg.execute(
            "INSERT INTO steps (session_id, step_index, step_type, created_at, content_snippet) VALUES (?, ?, ?, ?, ?)",
            ("s-legacy", 1, "USER", "2026-10-06T03:00:00", "start legacy"),
        )
        # Cross-source / in-flight duplicate of s-shared's tool_call (result_step_index=NULL, pyrepr args)
        leg.execute(
            """
            INSERT INTO tool_calls (
                session_id, step_index, result_step_index, tool_name,
                arguments_json, arguments_snippet, started_at, completed_at,
                status, exit_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-shared",
                2,
                None,
                "run_command",
                None,
                "{'CommandLine': 'git status'}",
                "2026-10-06T08:17:01+06:00",
                "2026-10-06T08:17:05+06:00",
                "SUCCESS",
                0,
            ),
        )
        # Duplicate pair inside s-legacy: completed + in-flight duplicate (with preamble error_snippet)
        leg.execute(
            """
            INSERT INTO tool_calls (
                session_id, step_index, result_step_index, tool_name,
                arguments_json, arguments_snippet, started_at, completed_at,
                status, exit_code, error_snippet
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-legacy",
                2,
                3,
                "run_command",
                '{"CommandLine": "pytest"}',
                '{"CommandLine": "pytest"}',
                "2026-10-06T03:10:00",
                "2026-10-06T09:10:05+06:00",
                "FAILED",
                1,
                "The command exited with code 1.\nOutput:\nAssertionError: boom",
            ),
        )
        leg.execute(
            """
            INSERT INTO tool_calls (
                session_id, step_index, result_step_index, tool_name,
                arguments_json, arguments_snippet, started_at, completed_at,
                status, exit_code
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "s-legacy",
                2,
                None,
                "run_command",
                '{"CommandLine": "pytest"}',
                '{"CommandLine": "pytest"}',
                "2026-10-06T09:10:00+06:00",
                None,
                "UNKNOWN",
                None,
            ),
        )
        leg.execute(
            "INSERT INTO user_interventions (session_id, step_index, created_at, prompt_text) VALUES (?, ?, ?, ?)",
            ("s-legacy", 1, "2026-10-06T03:15:00", "run tests"),
        )
        leg.commit()
        leg.close()

    def test_migrate_leaves_target_strictly_healthy_with_zero_drift(self) -> None:
        self._populate_dirty_fixture()

        pre_audit = audit_database_integrity(self.target)
        self.assertFalse(pre_audit["healthy"])
        self.assertGreater(pre_audit["non_utc_timestamps"]["total"], 0)

        report = migrate_db.migrate_telemetry_dbs(
            [self.legacy_src, self.legacy_src, self.target, self.root / "missing.db"],
            self.target,
            dry_run=False,
            backup=False,
        )

        self.assertEqual(report["sources"], [str(self.legacy_src.resolve())])
        self.assertTrue(report["auto_repair"])
        repair = report["repair"]
        self.assertIsNotNone(repair)
        self.assertTrue(repair["executed"])
        self.assertEqual(repair["status"], "HEALTHY")
        self.assertTrue(repair["healthy"])
        self.assertEqual(repair["remaining_duplicates"], 0)
        self.assertEqual(repair["remaining_counter_mismatches"], 0)
        self.assertEqual(repair["remaining_non_utc_timestamps"], 0)
        self.assertEqual(repair["tool_calls_deduplicated"], 2)
        self.assertEqual(repair["error_snippets_cleaned"], 1)
        self.assertGreater(repair["timestamps_normalized"], 0)
        self.assertEqual(repair["sessions_reconciled"], 2)
        self.assertEqual(repair["sessions_metadata_enriched"], 1)

        audit = audit_database_integrity(self.target)
        self.assertTrue(audit["healthy"])
        self.assertEqual(audit["duplicate_tool_calls"]["total"], 0)
        self.assertEqual(audit["non_utc_timestamps"]["total"], 0)
        for key in ("tool_call_count", "tool_error_count", "intervention_count", "total_steps", "has_errors"):
            self.assertEqual(audit["counter_mismatches"][key], 0, f"mismatch remained for {key}")

        conn = sqlite3.connect(str(self.target))
        try:
            shared = conn.execute(
                """
                SELECT start_time, end_time, remote_synced_at,
                       total_steps, tool_call_count, tool_error_count, intervention_count, has_errors
                FROM sessions WHERE session_id = 's-shared'
                """
            ).fetchone()
            self.assertEqual(
                shared,
                (
                    "2026-10-06T02:10:00Z",
                    "2026-10-06T09:30:00Z",
                    "2026-10-06T03:05:00Z",
                    2,
                    1,
                    0,
                    1,
                    0,
                ),
            )

            legacy = conn.execute(
                """
                SELECT start_time, end_time,
                       total_steps, tool_call_count, tool_error_count, intervention_count, has_errors
                FROM sessions WHERE session_id = 's-legacy'
                """
            ).fetchone()
            self.assertEqual(
                legacy,
                ("2026-10-06T02:15:00Z", "2026-10-06T04:00:00Z", 1, 1, 1, 1, 1),
            )

            tc_rows = conn.execute(
                "SELECT session_id, started_at, completed_at, status, error_snippet FROM tool_calls ORDER BY session_id"
            ).fetchall()
            self.assertEqual(
                tc_rows,
                [
                    ("s-legacy", "2026-10-06T03:10:00Z", "2026-10-06T03:10:05Z", "FAILED", "AssertionError: boom"),
                    ("s-shared", "2026-10-06T02:17:00Z", "2026-10-06T02:17:05Z", "SUCCESS", None),
                ],
            )

            wm = conn.execute(
                "SELECT last_synced_at, updated_at FROM sync_watermarks WHERE scope_key = 'global'"
            ).fetchone()
            self.assertEqual(wm, ("2026-10-06T03:05:00Z", "2026-10-06T03:05:00Z"))
        finally:
            conn.close()

    def test_dry_run_is_strictly_read_only_and_never_mutates_target(self) -> None:
        self._populate_dirty_fixture()
        bytes_before = self.target.read_bytes()
        audit_before = audit_database_integrity(self.target)

        report = migrate_db.migrate_telemetry_dbs(
            [self.legacy_src],
            self.target,
            dry_run=True,
            backup=True,
            auto_repair=True,
        )

        self.assertTrue(report["dry_run"])
        self.assertIsNone(report["backup_path"])
        self.assertIsNone(report["repair"])
        self.assertEqual(self.target.read_bytes(), bytes_before)
        self.assertEqual(audit_database_integrity(self.target), audit_before)

    def test_cli_no_repair_opt_out_normalizes_ingested_timestamps_only(self) -> None:
        self._populate_dirty_fixture()
        fresh_target = self.root / "fresh" / "telemetry.db"

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc = migrate_db.main(
                [
                    "--target",
                    str(fresh_target),
                    "--source",
                    str(self.legacy_src),
                    "--no-backup",
                    "--no-repair",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["auto_repair"])
        self.assertIsNone(payload["repair"])

        # Even with --no-repair, ingestion normalized all timestamps to UTC.
        audit_no_repair = audit_database_integrity(fresh_target)
        self.assertEqual(audit_no_repair["non_utc_timestamps"]["total"], 0)
        # Unreconciled counters / duplicates remain until repair runs.
        self.assertFalse(audit_no_repair["healthy"])
        self.assertGreater(audit_no_repair["counter_mismatches"]["total_steps"], 0)

        # Running CLI with default repair enabled heals target to HEALTHY.
        buf2 = io.StringIO()
        with patch("sys.stdout", buf2):
            rc2 = migrate_db.main(
                [
                    "--target",
                    str(fresh_target),
                    "--source",
                    str(self.legacy_src),
                    "--no-backup",
                    "--json",
                ]
            )
        self.assertEqual(rc2, 0)
        payload2 = json.loads(buf2.getvalue())
        self.assertTrue(payload2["auto_repair"])
        self.assertEqual(payload2["repair"]["status"], "HEALTHY")

        audit_after = audit_database_integrity(fresh_target)
        self.assertTrue(audit_after["healthy"])
        self.assertEqual(audit_after["duplicate_tool_calls"]["total"], 0)
        self.assertEqual(audit_after["non_utc_timestamps"]["total"], 0)
        for key in ("tool_call_count", "tool_error_count", "intervention_count", "total_steps", "has_errors"):
            self.assertEqual(audit_after["counter_mismatches"][key], 0)

    def test_utc_aware_session_time_ordering_across_offsets(self) -> None:
        # Target has 08:15+06:00 (= 02:15Z); source has 03:00Z (lexicographically smaller, but later in UTC).
        tgt = _init_modern_db(self.target)
        tgt.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, origin_machine, client_surface
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("s-tz", "2026-10-06T08:15:00+06:00", "2026-10-06T09:00:00+06:00", 1, "test-steamdeck", "cli"),
        )
        tgt.execute(
            "INSERT INTO steps (session_id, step_index, step_type, created_at) VALUES (?, ?, ?, ?)",
            ("s-tz", 1, "USER", "2026-10-06T08:15:00+06:00"),
        )
        tgt.execute(
            "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) VALUES (?, ?, ?, ?)",
            ("null-scope", "2026-10-06T09:00:00+06:00", 10, "2026-10-06T09:00:00+06:00"),
        )
        tgt.commit()
        tgt.close()

        src = _init_modern_db(self.modern_src)
        src.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, origin_machine, client_surface
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("s-tz", "2026-10-06T03:00:00Z", "2026-10-06T02:30:00Z", 1, "test-steamdeck", "cli"),
        )
        src.execute(
            "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) VALUES (?, ?, ?, ?)",
            ("null-scope", None, 5, "2026-10-06T04:00:00Z"),
        )
        src.commit()
        src.close()

        migrate_db.merge_telemetry_dbs([self.modern_src], self.target, dry_run=False, backup=False)

        conn = sqlite3.connect(str(self.target))
        try:
            row = conn.execute(
                "SELECT start_time, end_time FROM sessions WHERE session_id = 's-tz'"
            ).fetchone()
            # 02:15Z < 03:00Z -> start_time stays 02:15Z; 03:00Z > 02:30Z -> end_time stays 03:00Z.
            self.assertEqual(row, ("2026-10-06T02:15:00Z", "2026-10-06T03:00:00Z"))
            wm = conn.execute(
                "SELECT last_synced_at, last_server_seq, updated_at FROM sync_watermarks WHERE scope_key = 'null-scope'"
            ).fetchone()
            self.assertEqual(wm, (None, 5, "2026-10-06T04:00:00Z"))
        finally:
            conn.close()
        self.assertTrue(audit_database_integrity(self.target)["healthy"])


if __name__ == "__main__":
    unittest.main()
