# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic CLI tests for harness/commands/gui.py and 'agyis gui' subcommands.
Covers standalone localhost :40624 Trajectory Playback server and stdio MCP App mode,
and verifies legacy Electron CDP flags were removed in v2.1.0.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.commands.gui import cmd_gui

pytestmark = pytest.mark.unit


class TestGuiCommandCLI(unittest.TestCase):
    """Tests CLI argument parsing, execution paths, and output formats for 'agyis gui'."""

    def test_gui_help_arguments(self) -> None:
        """Verifies 'agyis gui --help' lists standalone server and MCP App flags without CDP flags."""
        parser = build_parser()
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            with self.assertRaises(SystemExit) as cm:
                parser.parse_args(["gui", "--help"])
            self.assertEqual(cm.exception.code, 0)
            out = mock_out.getvalue()
            self.assertIn("--server", out)
            self.assertIn("--server-port", out)
            self.assertIn("--mcp", out)
            self.assertIn("--brain-dir", out)
            self.assertIn("--mcp-dev-html", out)
            self.assertIn("--json", out)
            self.assertIn("--verbose", out)
            for removed in (
                "--devtools",
                "--trajectory-debug",
                "--install-launcher",
                "--toggle",
                "--no-popup",
                "--wait",
                "--port-file",
                "--timeout",
                "--hud",
                "--hud-remove",
                "--service",
            ):
                self.assertNotIn(removed, out)

    def test_gui_rejects_removed_cdp_flags(self) -> None:
        """Verifies removed Electron CDP flags fail cleanly during CLI parsing."""
        parser = build_parser()
        for argv in (
            ["gui", "--devtools"],
            ["gui", "--trajectory-debug"],
            ["gui", "--install-launcher"],
            ["gui", "--toggle"],
            ["gui", "--no-popup"],
            ["gui", "--no-open"],
            ["gui", "--setup-only"],
            ["gui", "--wait", "5"],
            ["gui", "--port-file", "/tmp/port"],
            ["gui", "--timeout", "3"],
            ["gui", "--hud"],
            ["gui", "--hud-remove"],
            ["gui", "--service", "install"],
        ):
            with self.subTest(argv=argv):
                with patch("sys.stderr", new_callable=io.StringIO):
                    with self.assertRaises(SystemExit) as cm:
                        parser.parse_args(argv)
                self.assertEqual(cm.exception.code, 2)

    def test_gui_default_args_and_mcp_flags(self) -> None:
        """Verifies default parser values and --mcp / --server-port options."""
        parser = build_parser()
        defaults = parser.parse_args(["gui"])
        self.assertFalse(defaults.server)
        self.assertEqual(defaults.server_port, 40624)
        self.assertFalse(defaults.mcp)
        self.assertIsNone(defaults.brain_dir)
        self.assertIsNone(defaults.mcp_dev_html)
        self.assertFalse(defaults.json)
        self.assertFalse(defaults.verbose)

        parsed = parser.parse_args(
            ["gui", "--mcp", "--brain-dir", "/tmp/b", "--mcp-dev-html", "/tmp/h.html", "--json", "-v"]
        )
        self.assertTrue(parsed.mcp)
        self.assertEqual(parsed.brain_dir, Path("/tmp/b"))
        self.assertEqual(parsed.mcp_dev_html, Path("/tmp/h.html"))
        self.assertTrue(parsed.json)
        self.assertTrue(parsed.verbose)

    def test_cmd_gui_default_launches_playback_server_terminal(self) -> None:
        """Bare 'agyis gui' launches the standalone :40624 Trajectory Playback server."""
        with patch("harness.gui.server.TrajectoryServer") as mock_srv_cls:
            mock_srv = mock_srv_cls.return_value
            args = argparse.Namespace(mcp=False, server=False, server_port=40624, json=False)
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_gui(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_srv_cls.call_args[0][0], ("127.0.0.1", 40624))
            mock_srv.serve_forever.assert_called_once()
            mock_srv.server_close.assert_called_once()
            self.assertIn("listening on http://127.0.0.1:40624", mock_out.getvalue())

    def test_cmd_gui_server_json_and_custom_port(self) -> None:
        """'agyis gui --server --server-port <p> --json' emits structured JSON startup status."""
        with patch("harness.gui.server.TrajectoryServer") as mock_srv_cls:
            mock_srv = mock_srv_cls.return_value
            args = argparse.Namespace(mcp=False, server=True, server_port=41234, json=True)
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_gui(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_srv_cls.call_args[0][0], ("127.0.0.1", 41234))
            payload = json.loads(mock_out.getvalue().strip())
            self.assertEqual(
                payload,
                {"status": "running", "host": "127.0.0.1", "port": 41234, "mode": "offline_playback"},
            )
            mock_srv.serve_forever.assert_called_once()
            mock_srv.server_close.assert_called_once()

    def test_cmd_gui_server_handles_keyboard_interrupt_and_closes(self) -> None:
        """KeyboardInterrupt exits cleanly with code 0 and closes the server socket."""
        with patch("harness.gui.server.TrajectoryServer") as mock_srv_cls:
            mock_srv = mock_srv_cls.return_value
            mock_srv.serve_forever.side_effect = KeyboardInterrupt
            args = argparse.Namespace(mcp=False, server=True, server_port=None, json=False)
            with patch("sys.stdout", new_callable=io.StringIO):
                code = cmd_gui(args)
            self.assertEqual(code, 0)
            mock_srv.server_close.assert_called_once()

    def test_cmd_gui_mcp_dispatches_to_mcp_app_server(self) -> None:
        """'agyis gui --mcp' delegates directly to run_mcp_app_server with overrides."""
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            dev_html = Path(tmp) / "hud.html"
            args = argparse.Namespace(mcp=True, brain_dir=brain, mcp_dev_html=dev_html)
            with patch("harness.gui.mcp_app.run_mcp_app_server", return_value=0) as mock_run:
                code = cmd_gui(args)
            self.assertEqual(code, 0)
            mock_run.assert_called_once_with(brain_dir=brain, dev_html_path=dev_html)


if __name__ == "__main__":
    unittest.main()
