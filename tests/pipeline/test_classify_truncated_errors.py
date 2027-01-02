# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic test verifying truncated-output false errors are excluded from adjusted_tool_errors."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from pipeline.classify_failures import generate_markdown_report, run_classification_audit

import pytest

pytestmark = pytest.mark.unit


class TestTruncatedOutputFalseErrors(unittest.TestCase):
    def test_adjusted_errors_excludes_truncated_output_and_benign_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "telemetry.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    total_steps INTEGER,
                    tool_call_count INTEGER,
                    tool_error_count INTEGER,
                    intervention_count INTEGER,
                    model TEXT,
                    workspace_path TEXT
                );
                CREATE TABLE tool_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    tool_name TEXT,
                    command_line TEXT,
                    status TEXT,
                    exit_code INTEGER,
                    error_snippet TEXT,
                    is_loop_candidate INTEGER DEFAULT 0
                );
                CREATE TABLE user_interventions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    intervention_type TEXT
                );
                INSERT INTO sessions VALUES ('s1', 10, 5, 4, 0, 'gemini-4-neon', '/ws');
                INSERT INTO tool_calls (session_id, tool_name, command_line, status, exit_code, error_snippet)
                VALUES
                    ('s1', 'run_command', 'echo ok', 'SUCCESS', 0, ''),
                    ('s1', 'run_command', 'rg missing foo.py', 'FAILED', 1, ''),
                    ('s1', 'run_command', 'rg wide bar.py', 'FAILED', 1, 'The tool''s output was truncated at 32KB.'),
                    ('s1', 'read_file', NULL, 'ERROR', -1, 'The tool''s output was truncated at 32KB.'),
                    ('s1', 'run_command', 'pytest tests/', 'FAILED', 1, 'AssertionError: boom');
                """
            )
            conn.commit()
            conn.close()

            audit = run_classification_audit(db_path)
            ov = audit["overview"]
            self.assertEqual(ov["total_tool_errors"], 4)
            self.assertEqual(ov["benign_exit_1_count"], 2)
            self.assertEqual(ov["truncated_output_false_errors"], 1)
            self.assertEqual(ov["adjusted_tool_errors"], 1)

            md_path = root / "report.md"
            generate_markdown_report(audit, md_path)
            self.assertIn("truncated-output false errors", md_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
