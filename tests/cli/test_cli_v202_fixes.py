# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for v2.0.2 CLI, pipeline predicate, and branding fixes."""

from __future__ import annotations

import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from pipeline.audit_v2_helpers import build_benign_exit_1_predicate
from pipeline.classify_failures import run_classification_audit


class TestCliAndPipelineFixesV202(unittest.TestCase):
    """Covers P2-CI-2, P2-CI-3, P2-CI-5, and P2-CI-7 invariants."""

    def test_agents_parser_prunes_dead_flags(self) -> None:
        parser = build_parser()
        agents_opts: set[str] = set()
        for action in parser._actions:
            if hasattr(action, "choices") and isinstance(action.choices, dict) and "agents" in action.choices:
                for sub_action in action.choices["agents"]._actions:
                    agents_opts.update(sub_action.option_strings)

        for dead_opt in ("--override", "--no-dedup", "--bundle", "-b", "--scope", "--model", "-m"):
            self.assertNotIn(dead_opt, agents_opts)

        for dead_flag in (
            ["agents", "--override"],
            ["agents", "--no-dedup"],
            ["agents", "--bundle", "builder"],
            ["agents", "--model", "inherit"],
        ):
            with self.subTest(dead_flag=dead_flag):
                with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as ctx:
                    parser.parse_args(dead_flag)
                self.assertEqual(ctx.exception.code, 2)

        parsed = parser.parse_args(
            ["agents", "prompt", "builder", "--archetype", "builder", "--task", "audit", "--json"]
        )
        self.assertEqual(parsed.name, "prompt")
        self.assertEqual(parsed.target_name, "builder")
        self.assertEqual(parsed.archetype, "builder")
        self.assertFalse(hasattr(parsed, "scope"))
        self.assertTrue(parsed.json)

    def test_verify_parser_wires_test_path(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(["verify", "--anti-synthetic", "--test-path", "tests/cli"])
        self.assertTrue(parsed.anti_synthetic)
        self.assertEqual(parsed.test_path, Path("tests/cli"))

    def test_benign_exit_1_predicate_boundaries(self) -> None:
        pred = build_benign_exit_1_predicate(has_cmd_cat=True, table_alias="tc")
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute(
                "CREATE TABLE tool_calls (id INTEGER PRIMARY KEY, command_line TEXT, command_category TEXT)"
            )
            cases = [
                # (cmd, category, expected_benign)
                ("grep -rn foo src/", "", True),
                ("rg -n needle .", "", True),
                ("cd src && rg needle", "", True),
                ("cd src &&  rg needle", "", True),
                ("cat a.txt | grep needle", "", True),
                ("/usr/bin/rg needle", "", True),
                ("diff a.txt b.txt", "", True),
                ("echo x || [ $? -eq 1 ]", "", True),
                ("custom_search foo", "grep_search", True),
                ("git diff --no-index a b", "", True),
                ("git grep needle", "", True),
                ("PAGER=cat git diff --no-index a b", "", True),
                ("PAGER=cat grep foo bar", "", True),
                ('PAGER=cat "grep foo bar"', "", True),
                ("PAGER=cat 'grep foo bar'", "", True),
                ('"grep foo bar"', "", True),
                ("/usr/bin/git diff --no-index a b", "", True),
                ("cd src && PAGER=cat git grep needle", "", True),
                ("arg foo", "", False),
                ("org bar", "", False),
                ("git diff --exit-code", "", False),
                ("PAGER=cat git diff --exit-code", "", False),
                ('PAGER=cat "git diff --exit-code"', "", False),
                ('PAGER=cat "arg foo"', "", False),
                ("git diff --cached --exit-code", "", False),
                ("pytest tests/test_diff.py", "", False),
                ("pytest tests/test_grep.py", "", False),
                ("python3 -c 'print(1)'", "", False),
                ("git diff --exit-code", "grep_search", False),
            ]
            for idx, (cmd, cat, _) in enumerate(cases, start=1):
                conn.execute("INSERT INTO tool_calls VALUES (?, ?, ?)", (idx, cmd, cat))

            rows = conn.execute(
                f"SELECT tc.id FROM tool_calls tc WHERE {pred} ORDER BY tc.id"
            ).fetchall()
            matched_ids = {r[0] for r in rows}
            expected_ids = {idx for idx, (_, _, exp) in enumerate(cases, start=1) if exp}
            self.assertEqual(matched_ids, expected_ids)
        finally:
            conn.close()

    def test_classify_failures_no_double_subtraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "telemetry.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY, total_steps INTEGER, model TEXT,
                    workspace_path TEXT, tool_call_count INTEGER, tool_error_count INTEGER,
                    intervention_count INTEGER
                );
                CREATE TABLE tool_calls (
                    id INTEGER PRIMARY KEY, session_id TEXT, tool_name TEXT,
                    command_line TEXT, command_category TEXT, status TEXT,
                    exit_code INTEGER, error_snippet TEXT, is_loop_candidate INTEGER DEFAULT 0
                );
                CREATE TABLE user_interventions (
                    id INTEGER PRIMARY KEY, session_id TEXT, step_index INTEGER,
                    prompt_text TEXT, preceding_tool_failed INTEGER,
                    preceding_tool_name TEXT, preceding_error_snippet TEXT,
                    intervention_type TEXT
                );
                INSERT INTO sessions VALUES ('s1', 20, 'gemini-4-pro', '/tmp/ws', 6, 6, 0);
                -- Benign grep no-match
                INSERT INTO tool_calls VALUES (1, 's1', 'run_command', 'grep foo bar', 'grep_search', 'FAILED', 1, '', 0);
                -- Matches grep command pattern AND contains SyntaxError -> must count ONLY as syntax, never double-subtract
                INSERT INTO tool_calls VALUES (2, 's1', 'run_command', 'grep foo bar', 'grep_search', 'FAILED', 1, 'SyntaxError: invalid syntax', 0);
                -- Matches diff command pattern AND contains Traceback -> must count ONLY as traceback
                INSERT INTO tool_calls VALUES (3, 's1', 'run_command', 'diff a b', '', 'FAILED', 1, 'Traceback (most recent call last):', 0);
                -- Non-benign git diff --exit-code
                INSERT INTO tool_calls VALUES (4, 's1', 'run_command', 'git diff --exit-code', '', 'FAILED', 1, '', 0);
                -- Non-benign pytest test_diff.py
                INSERT INTO tool_calls VALUES (5, 's1', 'run_command', 'pytest tests/test_diff.py', '', 'FAILED', 1, 'AssertionError', 0);
                -- Non-benign arg/org command
                INSERT INTO tool_calls VALUES (6, 's1', 'run_command', 'arg --help', '', 'FAILED', 1, 'unknown flag', 0);
                """
            )
            conn.commit()
            conn.close()

            audit = run_classification_audit(db_path)
            ec1 = audit["exit_code_1_breakdown"]
            self.assertEqual(ec1["total"], 6)
            self.assertEqual(ec1["grep_diff_benign"], 1)
            self.assertEqual(ec1["python_syntax_total"], 1)
            self.assertEqual(ec1["python_traceback"], 1)
            self.assertEqual(ec1["other_cli"], 3)
            self.assertEqual(
                ec1["grep_diff_benign"] + ec1["python_syntax_total"] + ec1["python_traceback"] + ec1["other_cli"],
                ec1["total"],
            )


if __name__ == "__main__":
    unittest.main()
