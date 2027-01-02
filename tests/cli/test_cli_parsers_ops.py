# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic contract tests for operational CLI subparser registration (`harness/cli_parsers_ops.py`).
"""

from __future__ import annotations

import argparse
import contextlib
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.cli_parsers_ops import register_ops_parsers
from pipeline.audit_v2_helpers import build_benign_exit_1_predicate
from pipeline.classify_failures import run_classification_audit

pytestmark = pytest.mark.unit


class TestCliParsersOps(unittest.TestCase):
    """Validates `register_ops_parsers`, nested `release` actions, parent flag forwarding, and retired aliases."""

    def _build_ops_parser(self) -> tuple[argparse.ArgumentParser, argparse._SubParsersAction]:
        parser = argparse.ArgumentParser(prog="agyis")
        subparsers = parser.add_subparsers(dest="subcommand")
        register_ops_parsers(subparsers)
        return parser, subparsers

    def test_ops_subparsers_exclude_retired_top_level_aliases(self) -> None:
        parser, subparsers = self._build_ops_parser()
        for retired in ("router", "release-notes", "changelog"):
            self.assertNotIn(retired, subparsers.choices)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                parser.parse_args([retired])
            self.assertEqual(ctx.exception.code, 2)

        for expected in ("gui", "release", "checkpoint", "cockpit", "clean", "project", "crosstalk", "summarize", "regent", "re", "ext"):
            self.assertIn(expected, subparsers.choices)
        gui_brief = parser.parse_args(["gui", "--gemma-brief"])
        self.assertTrue(gui_brief.gemma_brief)

    def test_release_notes_and_changelog_nested_parsers_and_parent_suppress(self) -> None:
        parser, _ = self._build_ops_parser()

        notes_child = parser.parse_args([
            "release", "notes", "--tag", "v2.0.0-rc2", "--base", "v2.0.0-rc1", "--json",
        ])
        self.assertEqual(notes_child.subcommand, "release")
        self.assertEqual(notes_child.release_action, "notes")
        self.assertEqual(notes_child.tag, "v2.0.0-rc2")
        self.assertEqual(notes_child.base, "v2.0.0-rc1")
        self.assertTrue(notes_child.json)

        notes_parent = parser.parse_args(["release", "-w", "/tmp/ws-notes", "--json", "notes"])
        self.assertEqual(notes_parent.release_action, "notes")
        self.assertEqual(notes_parent.workspace, Path("/tmp/ws-notes"))
        self.assertTrue(notes_parent.json)

        notes_default = parser.parse_args(["release", "notes"])
        self.assertIsNone(notes_default.workspace)
        self.assertFalse(notes_default.json)

        cl_child = parser.parse_args(["release", "changelog", "--tag", "v2.0.0-rc2", "--write"])
        self.assertEqual(cl_child.release_action, "changelog")
        self.assertEqual(cl_child.tag, "v2.0.0-rc2")
        self.assertTrue(cl_child.write)

        cl_version = parser.parse_args(["release", "changelog", "--version", "2.0.0"])
        self.assertEqual(cl_version.tag, "2.0.0")

        cl_parent = parser.parse_args(["release", "--workspace", "/tmp/ws-cl", "--json", "changelog"])
        self.assertEqual(cl_parent.release_action, "changelog")
        self.assertEqual(cl_parent.workspace, Path("/tmp/ws-cl"))
        self.assertTrue(cl_parent.json)

        cl_default = parser.parse_args(["release", "changelog"])
        self.assertIsNone(cl_default.workspace)
        self.assertFalse(cl_default.json)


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


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.cli_deprecations import (
    CORE_CLI_VERBS,
    DEPRECATED_TOP_LEVEL_VERBS,
    get_cli_deprecation_message,
    maybe_emit_cli_deprecation,
)
from harness.cli_parsers_core import register_core_parsers

class TestRegisterCoreParsersIncludesUpgrade(unittest.TestCase):
    """register_core_parsers registers upgrade subcommand."""

    def test_register_core_parsers_includes_upgrade(self) -> None:
        parser = argparse.ArgumentParser(prog="agyis")
        subparsers = parser.add_subparsers(dest="command")
        register_core_parsers(subparsers)
        parsed = parser.parse_args(["upgrade", "--check", "--json"])
        self.assertEqual(parsed.command, "upgrade")
        self.assertTrue(parsed.check)
        self.assertTrue(parsed.json)


class TestCliDeprecationRunway(unittest.TestCase):
    """Validates Decision A6 v2.3.x non-breaking CLI verb deprecation runway (35 -> 18)."""

    def test_core_and_deprecated_verbs_partition_live_subcommands(self) -> None:
        parser = build_parser()
        live_subcommands = {
            name
            for action in parser._actions
            if isinstance(action, argparse._SubParsersAction)
            for name in action.choices
        }
        self.assertEqual(len(CORE_CLI_VERBS), 18)
        self.assertEqual(len(DEPRECATED_TOP_LEVEL_VERBS), 17)
        self.assertTrue(CORE_CLI_VERBS.isdisjoint(DEPRECATED_TOP_LEVEL_VERBS.keys()))
        self.assertEqual(CORE_CLI_VERBS | set(DEPRECATED_TOP_LEVEL_VERBS.keys()), live_subcommands)
        self.assertEqual(len(live_subcommands), 35)

    def test_maybe_emit_cli_deprecation_respects_tty_env_and_json(self) -> None:
        buf = io.StringIO()
        with patch.dict("os.environ", {"AGYIS_DEPRECATION_WARNINGS": "1"}, clear=False):
            emitted = maybe_emit_cli_deprecation("init", ["init"], stream=buf)
            self.assertIsNotNone(emitted)
            self.assertIn("onboard init", buf.getvalue())

        # Strictly silent for non-TTY default
        silent_buf = io.StringIO()
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(maybe_emit_cli_deprecation("init", ["init"], stream=silent_buf))
            self.assertEqual(silent_buf.getvalue(), "")

        # Strictly silent under --json, -h, --help, or AGYIS_QUIET_DEPRECATIONS=1
        with patch.dict("os.environ", {"AGYIS_DEPRECATION_WARNINGS": "1"}, clear=False):
            for argv in (["init", "--json"], ["init", "-h"], ["init", "--help"]):
                json_buf = io.StringIO()
                self.assertIsNone(maybe_emit_cli_deprecation("init", argv, stream=json_buf))
                self.assertEqual(json_buf.getvalue(), "")
            quiet_buf = io.StringIO()
            with patch.dict("os.environ", {"AGYIS_QUIET_DEPRECATIONS": "1"}, clear=False):
                self.assertIsNone(maybe_emit_cli_deprecation("init", ["init"], stream=quiet_buf))
                self.assertEqual(quiet_buf.getvalue(), "")

        # Core verbs never emit deprecation notices
        self.assertIsNone(get_cli_deprecation_message("onboard"))
        core_buf = io.StringIO()
        with patch.dict("os.environ", {"AGYIS_DEPRECATION_WARNINGS": "1"}, clear=False):
            self.assertIsNone(maybe_emit_cli_deprecation("onboard", ["onboard"], stream=core_buf))
            self.assertEqual(core_buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
