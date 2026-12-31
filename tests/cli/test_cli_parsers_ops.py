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
import unittest

from harness.cli_parsers_ops import register_ops_parsers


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


if __name__ == "__main__":
    unittest.main()
