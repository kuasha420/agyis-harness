# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic CLI tests for harness/commands/gui.py and 'agyis gui' subcommands (split from test_gui.py).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.cli import build_parser
from harness.commands.gui import (
    CDPConnectionError,
    CDPError,
    CDPTargetNotFoundError,
    CDPWebSocketClient,
    cmd_gui,
)


class TestGuiCommandCLI(unittest.TestCase):
    """Tests CLI argument parsing, execution paths, and output formats for 'agyis gui'."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.port_file = Path(self.temp_dir.name) / "DevToolsActivePort"
        self.port_file.write_text("46391\n/browser\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_gui_help_arguments(self) -> None:
        """Verifies 'agyis gui --help' outputs expected flags and exits 0."""
        parser = build_parser()
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            with self.assertRaises(SystemExit) as cm:
                parser.parse_args(["gui", "--help"])
            self.assertEqual(cm.exception.code, 0)
            out = mock_out.getvalue()
            self.assertIn("--devtools", out)
            self.assertIn("--trajectory-debug", out)
            self.assertIn("--toggle", out)
            self.assertIn("--no-popup", out)
            self.assertIn("--wait", out)
            self.assertIn("--port-file", out)
            self.assertIn("--timeout", out)
            self.assertIn("--json", out)

    def test_gui_cli_no_popup_flags(self) -> None:
        """Verifies --no-popup and its aliases --no-open, --setup-only set args.no_popup."""
        parser = build_parser()
        args1 = parser.parse_args(["gui", "--no-popup"])
        self.assertTrue(args1.no_popup)

        args2 = parser.parse_args(["gui", "--no-open"])
        self.assertTrue(args2.no_popup)

        args3 = parser.parse_args(["gui", "--setup-only"])
        self.assertTrue(args3.no_popup)

        args_default = parser.parse_args(["gui"])
        self.assertFalse(args_default.no_popup)

    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_devtools_terminal(self, mock_targets: MagicMock) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                    "devtoolsFrontendUrl": "/devtools/inspector.html?ws=127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=False,
            devtools=True,
            trajectory_debug=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("46391", out)
            self.assertIn("Antigravity Workspace", out)
            self.assertIn("chrome://inspect/#devices", out)

    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_devtools_json(self, mock_targets: MagicMock) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                    "devtoolsFrontendUrl": "/devtools/inspector.html?ws=127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=True,
            devtools=True,
            trajectory_debug=False,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cmd_gui(args)
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["port"], 46391)
        self.assertEqual(data["urls"]["target_id"], "PAGE1")
        self.assertIn("http://127.0.0.1:46391/devtools/inspector.html", data["urls"]["devtools_frontend_url"])

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_trajectory_debug(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        mock_inject.return_value = {"success": True, "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true"}

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=False,
            devtools=False,
            trajectory_debug=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Trajectory Debug View unlocked successfully", out)
            self.assertIn("enable-trajectory-debug-tools", out)

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_trajectory_debug_json(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        mock_inject.return_value = {"success": True, "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true"}

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=True,
            devtools=False,
            trajectory_debug=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue())
            self.assertEqual(data["status"], "success")
            self.assertIn("trajectory_debug", data)

    def test_cmd_gui_missing_port_file(self) -> None:
        args = argparse.Namespace(
            port_file=Path("/nonexistent/DevToolsActivePort"),
            timeout=5.0,
            json=False,
            devtools=True,
            trajectory_debug=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertIn("Could not resolve Antigravity DevTools port", mock_out.getvalue())

    def test_cmd_gui_missing_port_file_json(self) -> None:
        args = argparse.Namespace(
            port_file=Path("/nonexistent/DevToolsActivePort"),
            timeout=5.0,
            json=True,
            devtools=True,
            trajectory_debug=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            data = json.loads(mock_out.getvalue())
            self.assertEqual(data["status"], "error")
            self.assertEqual(data["error"], "port_file_not_found")

    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_connection_failed(self, mock_targets: MagicMock) -> None:
        mock_targets.side_effect = CDPConnectionError("Connection refused")
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=False,
            devtools=True,
            trajectory_debug=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertIn("Failed to connect to CDP endpoint", mock_out.getvalue())
            self.assertIn("stale", mock_out.getvalue())

    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_no_page_target(self, mock_targets: MagicMock) -> None:
        mock_targets.return_value = [{"id": "WORKER", "type": "worker"}]
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=False,
            devtools=True,
            trajectory_debug=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertIn("No active Antigravity page target found", mock_out.getvalue())

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_injection_failed(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        mock_inject.side_effect = CDPError("Evaluation rejected")

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            json=False,
            devtools=False,
            trajectory_debug=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertIn("Failed to inject trajectory debug flags via CDP", mock_out.getvalue())

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch("harness.commands.gui.CDPWebSocketClient")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_bare_default_triggers_trajectory_debug(
        self,
        mock_targets: MagicMock,
        mock_ws_cls: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        recorded = []
        def _fake_inject(client, **kwargs):
            recorded.append(kwargs)
            return {
                "success": True,
                "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
                "open": True,
            }
        mock_inject.side_effect = _fake_inject
        # Zero action flags provided -> defaults to trajectory debug
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=0.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cmd_gui(args)
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertFalse(recorded[0]["toggle"])
        self.assertIs(recorded[0]["open_view"], True)
        self.assertIn("Trajectory Debug View unlocked successfully", buf.getvalue())

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch("harness.commands.gui.CDPWebSocketClient")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_toggle_routing(
        self,
        mock_targets: MagicMock,
        mock_ws_cls: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        recorded = []
        def _fake_inject(client, **kwargs):
            recorded.append(kwargs)
            return {
                "success": True,
                "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=false",
                "open": False,
            }
        mock_inject.side_effect = _fake_inject
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=0.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=True,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cmd_gui(args)
        self.assertEqual(code, 0)
        self.assertEqual(len(recorded), 1)
        self.assertIs(recorded[0]["toggle"], True)
        self.assertIs(recorded[0]["open_view"], True)
        self.assertIn("Trajectory Debug View closed successfully", buf.getvalue())

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_no_popup_terminal(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        def _fake_inject(*_a, **_kw):
            return {
                "success": True,
                "url": "https://127.0.0.1:37277/",
                "open": False,
                "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
                "hotkey_registered": True,
            }

        mock_inject.side_effect = _fake_inject

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=0.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
            no_popup=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            mock_inject.assert_called_once_with(unittest.mock.ANY, toggle=False, open_view=False)
            out = mock_out.getvalue()
            self.assertIn("In-Situ Trajectory Debug HUD shortcuts primed successfully (modal popup suppressed)", out)
            self.assertIn("Best-effort flags written: 'enable-trajectory-debug-tools', 'enable-developer-mode'", out)
            self.assertNotIn("Developer: Trajectory Debug View", out)
            self.assertIn("F12", out)

    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_no_popup_json(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
    ) -> None:
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        def _fake_inject(*_a, **_kw):
            return {
                "success": True,
                "url": "https://127.0.0.1:37277/",
                "open": False,
                "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
                "hotkey_registered": True,
            }

        mock_inject.side_effect = _fake_inject

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=0.0,
            json=True,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
            no_popup=True,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cmd_gui(args)
        self.assertEqual(code, 0)
        mock_inject.assert_called_once_with(unittest.mock.ANY, toggle=False, open_view=False)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["status"], "success")
        self.assertFalse(data["trajectory_debug"]["open"])
        self.assertIs(data["trajectory_debug"]["hotkey_registered"], True)
        self.assertEqual(data["trajectory_debug"]["url"], "https://127.0.0.1:37277/")

    @patch("time.sleep")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch("harness.commands.gui.CDPWebSocketClient")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_polling_success(
        self,
        mock_targets: MagicMock,
        mock_ws_cls: MagicMock,
        mock_inject: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        # Remove port_file initially, then write it during the first sleep poll
        self.port_file.unlink(missing_ok=True)
        mock_sleep.side_effect = lambda _sec: self.port_file.write_text("46391\n/browser/path\n", encoding="utf-8")
        def _fake_targets(*_a, **_kw):
            return [
                {
                    "id": "PAGE1",
                    "type": "page",
                    "title": "Antigravity Workspace",
                    "url": "https://127.0.0.1:37277/",
                    "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
                }
            ]

        mock_targets.side_effect = _fake_targets
        mock_inject.return_value = {
            "success": True,
            "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
            "open": True,
        }
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=2.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cmd_gui(args)
        self.assertEqual(code, 0)
        self.assertIs(self.port_file.exists(), True)
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertEqual(mock_inject.call_count, 1)
        self.assertIn("Trajectory Debug View unlocked successfully", buf.getvalue())

    @patch("time.sleep")
    @patch("time.time")
    @patch("harness.commands.gui.get_devtools_active_port")
    def test_cmd_gui_wait_polling_timeout(
        self,
        mock_get_port: MagicMock,
        mock_time: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        # Mock time.time: start time = 100.0, loop check = 105.0 (> 100.0 + 2.0)
        mock_time.side_effect = [100.0, 105.0]
        mock_get_port.side_effect = FileNotFoundError("DevToolsActivePort not found")

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=2.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertIn("Could not resolve Antigravity DevTools port", mock_out.getvalue())

    @patch("time.sleep")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_skips_about_blank_until_active(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        # First poll: only about:blank target. Second poll: active 127.0.0.1 target.
        mock_targets.side_effect = [
            [{"id": "BLANK", "type": "page", "title": "", "url": "about:blank"}],
            [{
                "id": "APP",
                "type": "page",
                "title": "Antigravity Active",
                "url": "https://127.0.0.1:37277/",
                "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/APP",
            }],
        ]
        mock_inject.return_value = {
            "success": True,
            "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
            "open": True,
        }
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=3.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_targets.call_count, 2)
            out = mock_out.getvalue()
            self.assertIn("Trajectory Debug View unlocked successfully", out)

    @patch("time.sleep")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_skips_empty_title_splash_until_hydrated(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        # First poll: empty title splash target. Second poll: hydrated Antigravity window.
        mock_targets.side_effect = [
            [{
                "id": "SPLASH",
                "type": "page",
                "title": "",
                "url": "https://127.0.0.1:37277/",
                "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/SPLASH",
            }],
            [{
                "id": "WORKSPACE",
                "type": "page",
                "title": "Project - Antigravity",
                "url": "https://127.0.0.1:37277/c/test-session-42",
                "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/WORKSPACE",
            }],
        ]
        mock_inject.return_value = {
            "success": True,
            "url": "https://127.0.0.1:37277/c/test-session-42?trajectoryDebugOpen=true",
            "open": True,
        }
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=5.0,
            json=False,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_targets.call_count, 2)
            out = mock_out.getvalue()
            self.assertIn("Trajectory Debug View unlocked successfully", out)

    @patch("time.sleep")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_retries_through_security_error_until_success(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        mock_targets.return_value = [{
            "id": "PAGE1",
            "type": "page",
            "title": "Antigravity",
            "url": "https://127.0.0.1:37277/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
        }]
        # Fails twice with SecurityError / unhydrated origin, succeeds on 3rd attempt
        mock_inject.side_effect = [
            CDPError("Failed to inject trajectory debug flags: SecurityError: Access is denied"),
            CDPError("Failed to inject trajectory debug flags: SecurityError: Access is denied"),
            {
                "success": True,
                "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
                "open": True,
            },
        ]
        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=5.0,
            json=False,
            devtools=False,
            trajectory_debug=True,
            toggle=False,
            verbose=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = cmd_gui(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_inject.call_count, 3)
            self.assertEqual(mock_sleep.call_count, 2)
            mock_sleep.assert_called_with(0.5)
            self.assertIn("Trajectory Debug View unlocked successfully", mock_out.getvalue())
            self.assertIn("Retrying after injection error", mock_err.getvalue())

    @patch("time.sleep")
    @patch("time.time")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_injection_failure_timeout(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
        mock_time: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        mock_targets.return_value = [{
            "id": "PAGE1",
            "type": "page",
            "title": "Antigravity",
            "url": "https://127.0.0.1:37277/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
        }]
        mock_inject.side_effect = CDPError("SecurityError: Access is denied")
        # Time progression: start=100.0 (deadline=102.0), retry check 1=100.5, loop check 2=101.0, retry check 2=103.0 (>=102.0)
        mock_time.side_effect = [100.0, 100.5, 101.0, 103.0]

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=2.0,
            json=False,
            devtools=False,
            trajectory_debug=True,
            toggle=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            self.assertEqual(mock_inject.call_count, 2)
            self.assertEqual(mock_sleep.call_count, 1)
            mock_sleep.assert_called_with(0.5)
            self.assertIn("Failed to inject trajectory debug flags via CDP", mock_out.getvalue())
            self.assertIn("SecurityError", mock_out.getvalue())

    @patch("time.sleep")
    @patch("time.time")
    @patch("harness.commands.gui.inject_trajectory_debug")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_injection_failure_timeout_json(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_inject: MagicMock,
        mock_time: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        mock_targets.return_value = [{
            "id": "PAGE1",
            "type": "page",
            "title": "Antigravity",
            "url": "https://127.0.0.1:37277/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
        }]
        mock_inject.side_effect = CDPError("SecurityError: Access is denied")
        mock_time.side_effect = [100.0, 105.0]

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=2.0,
            json=True,
            devtools=False,
            trajectory_debug=True,
            toggle=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)
            self.assertEqual(code, 1)
            data = json.loads(mock_out.getvalue())
            self.assertEqual(data["status"], "error")
            self.assertEqual(data["error"], "injection_failed")
            self.assertIn("SecurityError", data["message"])

if __name__ == "__main__":
    unittest.main()
