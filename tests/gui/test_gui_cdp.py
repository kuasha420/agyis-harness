# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit and integration tests for CDP port resolution, target discovery, framing, and HUD injection (split from test_gui.py).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.resources
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.cli import build_parser
from harness.commands.gui import (
    CDPConnectionError,
    CDPError,
    CDPTargetNotFoundError,
    CDPTimeoutError,
    CDPWebSocketClient,
    build_hotkey_script,
    cmd_gui,
    discover_language_server_endpoint,
    find_page_target,
    format_devtools_urls,
    generate_gui_systemd_path_unit,
    generate_gui_systemd_service_unit,
    get_cdp_targets,
    get_devtools_active_port,
    handle_gui_service_command,
    inject_trajectory_debug,
)
from harness.gui.trajectory_hud import (
    atc_context_layout,
    build_trajectory_hud_script,
    estimate_tokens,
    get_recent_conversations,
    load_conversation_trajectory,
    xtc_segment_width,
    ytc_layout_pass,
    ztc_row_count,
)


class TestDevToolsPortResolution(unittest.TestCase):
    """Tests resolution and parsing of DevToolsActivePort file."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.port_file = Path(self.temp_dir.name) / "DevToolsActivePort"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_get_devtools_active_port_valid(self) -> None:
        self.port_file.write_text("46391\n/devtools/browser/abc-123\n", encoding="utf-8")
        port, browser_path = get_devtools_active_port(self.port_file)
        self.assertEqual(port, 46391)
        self.assertEqual(browser_path, "/devtools/browser/abc-123")

    def test_get_devtools_active_port_single_line(self) -> None:
        self.port_file.write_text("9222\n", encoding="utf-8")
        port, browser_path = get_devtools_active_port(self.port_file)
        self.assertEqual(port, 9222)
        self.assertEqual(browser_path, "")

    def test_get_devtools_active_port_missing_file(self) -> None:
        missing = Path(self.temp_dir.name) / "nonexistent"
        with self.assertRaises(FileNotFoundError):
            get_devtools_active_port(missing)

    def test_get_devtools_active_port_empty_file(self) -> None:
        self.port_file.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError):
            get_devtools_active_port(self.port_file)

    def test_get_devtools_active_port_invalid_int(self) -> None:
        self.port_file.write_text("not_a_port\n/browser\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            get_devtools_active_port(self.port_file)

    def test_get_devtools_active_port_out_of_range(self) -> None:
        self.port_file.write_text("70000\n/browser\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            get_devtools_active_port(self.port_file)

        self.port_file.write_text("0\n/browser\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            get_devtools_active_port(self.port_file)


class TestCDPTargetDiscovery(unittest.TestCase):
    """Tests querying and filtering of CDP targets."""

    @patch("urllib.request.urlopen")
    def test_get_cdp_targets_success(self, mock_urlopen: MagicMock) -> None:
        sample_targets = [
            {"id": "1", "type": "page", "title": "Antigravity", "url": "https://127.0.0.1:37277/"},
            {"id": "2", "type": "worker", "title": "", "url": ""},
        ]
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(sample_targets).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        targets = get_cdp_targets(46391)
        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0]["id"], "1")

    @patch("urllib.request.urlopen")
    def test_get_cdp_targets_non_list_response(self, mock_urlopen: MagicMock) -> None:
        class _FakeResp:
            def read(self):
                return json.dumps({"error": "not a list"}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        mock_urlopen.return_value = _FakeResp()

        targets = get_cdp_targets(46391)
        self.assertEqual(targets, [])
        self.assertEqual(len(targets), 0)

    @patch("urllib.request.urlopen")
    def test_get_cdp_targets_connection_error(self, mock_urlopen: MagicMock) -> None:
        mock_urlopen.side_effect = OSError("Connection refused")
        with self.assertRaises(CDPConnectionError):
            get_cdp_targets(46391)

    def test_find_page_target_prefers_antigravity(self) -> None:
        targets = [
            {"id": "1", "type": "worker", "title": ""},
            {"id": "2", "type": "page", "title": "Other Window", "url": "chrome://newtab"},
            {"id": "3", "type": "page", "title": "Project - Antigravity", "url": "https://127.0.0.1:37277/c/123"},
        ]
        page = find_page_target(targets)
        self.assertIsNotNone(page)
        self.assertEqual(page["id"], "3")

    def test_find_page_target_prefers_webview_url(self) -> None:
        targets = [
            {"id": "1", "type": "page", "title": "DevTools", "url": "devtools://devtools/bundled/inspector.html"},
            {"id": "2", "type": "page", "title": "Workspace", "url": "https://127.0.0.1:37277/"},
        ]
        page = find_page_target(targets)
        self.assertIsNotNone(page)
        self.assertEqual(page["id"], "2")

    def test_find_page_target_none_when_empty(self) -> None:
        self.assertIsNone(find_page_target([]))
        self.assertIsNone(find_page_target([{"type": "worker"}]))

    def test_find_page_target_skips_about_blank(self) -> None:
        targets = [
            {"id": "1", "type": "page", "title": "", "url": "about:blank"},
            {"id": "2", "type": "page", "title": "Antigravity Active", "url": "https://127.0.0.1:37277/"},
        ]
        page = find_page_target(targets)
        self.assertIsNotNone(page)
        self.assertEqual(page["id"], "2")

    def test_find_page_target_returns_none_if_only_about_blank(self) -> None:
        targets = [
            {"id": "1", "type": "page", "title": "", "url": "about:blank"},
            {"id": "2", "type": "page", "title": "Blank Tab", "url": "about:blank#demo"},
        ]
        page = find_page_target(targets)
        self.assertIsNone(page)

    def test_find_page_target_skips_data_urls(self) -> None:
        targets = [
            {"id": "1", "type": "page", "title": "", "url": "data:text/html;charset=utf-8,%3Csvg%20class=%22logo%22%3E"},
            {"id": "2", "type": "page", "title": "Antigravity Main", "url": "https://127.0.0.1:37277/"},
        ]
        page = find_page_target(targets)
        self.assertIsNotNone(page)
        self.assertEqual(page["id"], "2")

    def test_find_page_target_prefers_conversation_route_over_root(self) -> None:
        targets = [
            {"id": "1", "type": "page", "title": "Antigravity Splash", "url": "https://127.0.0.1:37277/"},
            {"id": "2", "type": "page", "title": "Project - Antigravity", "url": "https://127.0.0.1:37277/c/test-convo-123"},
        ]
        page = find_page_target(targets)
        self.assertIsNotNone(page)
        self.assertEqual(page["id"], "2")


class TestCDPWebSocketClientFraming(unittest.TestCase):
    """Tests RFC 6455 client framing and JSON-RPC dispatch with mocked sockets."""

    def test_handshake_and_evaluate_success(self) -> None:
        mock_sock = MagicMock()

        # Step 1: Handshake response (Chromium style 101 WebSocket Protocol Handshake)
        handshake_resp = (
            b"HTTP/1.1 101 WebSocket Protocol Handshake\r\n"
            b"Upgrade: WebSocket\r\n"
            b"Connection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n"
        )

        # Step 2: CDP Runtime.evaluate response frame
        cdp_payload = json.dumps({
            "id": 1,
            "result": {
                "result": {"type": "object", "value": {"success": True}}
            }
        }).encode("utf-8")

        # Construct unmasked server text frame: 0x81, len
        frame_header = bytes([0x81, len(cdp_payload)])
        frame_bytes = frame_header + cdp_payload

        mock_sock.recv.side_effect = [handshake_resp, frame_bytes]

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient(timeout=2.0)
            client.connect("ws://127.0.0.1:46391/devtools/page/123")
            res = client.evaluate("1 + 1")
            self.assertEqual(res, {"success": True})

        # Verify sent frame has mask bit set (0x80)
        send_calls = mock_sock.sendall.call_args_list
        self.assertTrue(len(send_calls) >= 2)  # Handshake + evaluate frame
        frame_sent = send_calls[1][0][0]
        self.assertEqual(frame_sent[0], 0x81)
        self.assertTrue(bool(frame_sent[1] & 0x80))

    def test_handshake_accepts_standard_switching_protocols(self) -> None:
        mock_sock = MagicMock()
        handshake_resp = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
        mock_sock.recv.return_value = handshake_resp

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient()
            client.connect("ws://127.0.0.1:46391/devtools/page/123")
            self.assertIsNotNone(client.sock)
            client.close()

    def test_handshake_rejects_non_101(self) -> None:
        mock_sock = MagicMock()
        mock_sock.recv.return_value = b"HTTP/1.1 404 Not Found\r\n\r\n"

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient()
            with self.assertRaises(CDPConnectionError):
                client.connect("ws://127.0.0.1:46391/devtools/page/123")

    def test_handshake_timeout_raises_exception(self) -> None:
        mock_sock = MagicMock()
        mock_sock.recv.side_effect = socket.timeout("Timed out")

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient()
            with self.assertRaises(CDPTimeoutError):
                client.connect("ws://127.0.0.1:46391/devtools/page/123")

    def test_evaluate_cdp_error_raises_exception(self) -> None:
        mock_sock = MagicMock()
        handshake_resp = b"HTTP/1.1 101 Switching Protocols\r\n\r\n"
        error_payload = json.dumps({
            "id": 1,
            "error": {"code": -32000, "message": "Cannot evaluate on closed target"}
        }).encode("utf-8")
        frame_bytes = bytes([0x81, len(error_payload)]) + error_payload
        mock_sock.recv.side_effect = [handshake_resp, frame_bytes]

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient()
            client.connect("ws://127.0.0.1:46391/devtools/page/123")
            with self.assertRaises(CDPError):
                client.evaluate("invalid()")

    def test_evaluate_exception_details_raises_exception(self) -> None:
        mock_sock = MagicMock()
        handshake_resp = b"HTTP/1.1 101 Switching Protocols\r\n\r\n"
        exc_payload = json.dumps({
            "id": 1,
            "result": {
                "result": {"type": "undefined"},
                "exceptionDetails": {"text": "ReferenceError: foo is not defined"}
            }
        }).encode("utf-8")
        frame_bytes = bytes([0x81, len(exc_payload)]) + exc_payload
        mock_sock.recv.side_effect = [handshake_resp, frame_bytes]

        with patch("socket.create_connection", return_value=mock_sock):
            client = CDPWebSocketClient()
            client.connect("ws://127.0.0.1:46391/devtools/page/123")
            with self.assertRaises(CDPError) as ctx:
                client.evaluate("foo()")
            self.assertIn("ReferenceError", str(ctx.exception))

    def test_extended_length_framing_16bit(self) -> None:
        mock_sock = MagicMock()
        client = CDPWebSocketClient()
        client.sock = mock_sock

        # Payload length between 126 and 65535
        payload = b"X" * 300
        client.send_frame(0x1, payload)

        call_arg = mock_sock.sendall.call_args[0][0]
        # Byte 0: 0x81
        self.assertEqual(call_arg[0], 0x81)
        # Byte 1: 0x80 | 126 = 254
        self.assertEqual(call_arg[1], 0x80 | 126)
        # Bytes 2-3: 16-bit big endian length
        unpacked_len = struct.unpack(">H", call_arg[2:4])[0]
        self.assertEqual(unpacked_len, 300)

    def test_extended_length_framing_64bit(self) -> None:
        mock_sock = MagicMock()
        client = CDPWebSocketClient()
        client.sock = mock_sock

        # Payload length > 65535
        payload = b"Y" * 70000
        client.send_frame(0x1, payload)

        call_arg = mock_sock.sendall.call_args[0][0]
        # Byte 0: 0x81
        self.assertEqual(call_arg[0], 0x81)
        # Byte 1: 0x80 | 127 = 255
        self.assertEqual(call_arg[1], 0x80 | 127)
        # Bytes 2-9: 64-bit big endian length
        unpacked_len = struct.unpack(">Q", call_arg[2:10])[0]
        self.assertEqual(unpacked_len, 70000)

    def test_recv_server_ping_replies_pong(self) -> None:
        mock_sock = MagicMock()
        client = CDPWebSocketClient()
        client.sock = mock_sock

        # Server sends Ping (0x89, length 4, "ping"), followed by text frame
        ping_frame = bytes([0x89, 4]) + b"ping"
        text_payload = json.dumps({"id": 1, "result": {"result": {"value": 42}}}).encode("utf-8")
        text_frame = bytes([0x81, len(text_payload)]) + text_payload

        mock_sock.recv.side_effect = [ping_frame, text_frame]

        msg = client.recv_message(expected_id=1)
        self.assertEqual(msg["result"]["result"]["value"], 42)

        # Assert Pong was sent (0x8A)
        send_calls = mock_sock.sendall.call_args_list
        pong_frame = send_calls[0][0][0]
        self.assertEqual(pong_frame[0], 0x8A)

    def test_recv_server_close_frame_raises(self) -> None:
        mock_sock = MagicMock()
        client = CDPWebSocketClient()
        client.sock = mock_sock

        close_frame = bytes([0x88, 0])
        mock_sock.recv.return_value = close_frame

        with self.assertRaises(CDPConnectionError):
            client.recv_message()


class _StubCDPClient:
    """Lightweight CDPWebSocketClient double avoiding per-test MagicMock bloat."""

    def __init__(self, evaluate_result: object) -> None:
        self._result = evaluate_result
        self.expressions: list[str] = []
        self.sent_commands: list[tuple[str, dict]] = []

    def evaluate(self, expression: str, *args, **kwargs):
        self.expressions.append(expression)
        return self._result

    def send_command(self, method: str, params: dict, *args, **kwargs) -> dict:
        self.sent_commands.append((method, params))
        return {}


class TestTrajectoryDebugInjection(unittest.TestCase):
    """Tests injecting flags and triggering URL navigation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_inject_trajectory_debug_success(self) -> None:
        client = _StubCDPClient({
            "success": True,
            "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
            "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
        })

        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            res = inject_trajectory_debug(client, brain_dir=self.brain_dir)
        self.assertTrue(res["success"])
        self.assertNotIn("trajectoryDebugOpen=true", res["url"])

    def test_inject_trajectory_debug_failure(self) -> None:
        client = _StubCDPClient({"success": False, "error": "Access denied"})

        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            with self.assertRaises(CDPError) as ctx:
                inject_trajectory_debug(client, brain_dir=self.brain_dir)
        self.assertIn("Access denied", str(ctx.exception))
        self.assertEqual(len(client.sent_commands), 1)

    def test_inject_trajectory_debug_retry_on_unhydrated_origin(self) -> None:
        client = _StubCDPClient({
            "success": False,
            "retry": True,
            "error": "SecurityError: Failed to read the 'localStorage' property from 'Window': Access is denied for this document.",
        })

        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            with self.assertRaises(CDPError) as ctx:
                inject_trajectory_debug(client, brain_dir=self.brain_dir)
        self.assertIn("SecurityError", str(ctx.exception))

    def test_build_hotkey_script_contents(self) -> None:
        script = build_hotkey_script()
        self.assertIn("F12", script)
        self.assertIn("isCtrlShiftT", script)
        self.assertIn("agyis-trajectory-hud", script)
        self.assertIn("Escape", script)
        self.assertIn("keydown", script)
        self.assertIn("__agyis_hud_load_convo", script)
        self.assertIn("location.pathname.match", script)
        self.assertIn("__agyis_hud_hotkey_registered", script)

    def test_inject_trajectory_debug_emits_page_add_script_and_hotkey(self) -> None:
        client = _StubCDPClient({
            "success": True,
            "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
            "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=true",
            "open": True,
            "hotkey_registered": True,
        })

        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            res = inject_trajectory_debug(client, toggle=True, brain_dir=self.brain_dir)
        self.assertTrue(res["success"])
        self.assertTrue(res["open"])

        self.assertEqual(len(client.sent_commands), 1)
        method, params = client.sent_commands[0]
        self.assertEqual(method, "Page.addScriptToEvaluateOnNewDocument")
        self.assertIn("source", params)
        self.assertIn("F12", params["source"])
        self.assertIn("agyis-trajectory-hud", params["source"])
        self.assertIn("MutationObserver", params["source"])

    def test_inject_trajectory_debug_toggle_expression(self) -> None:
        client = _StubCDPClient({
            "success": True,
            "flags": {},
            "url": "https://127.0.0.1:37277/?trajectoryDebugOpen=false",
            "open": False,
        })
        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            res = inject_trajectory_debug(client, toggle=True, brain_dir=self.brain_dir)
        self.assertTrue(res["success"])
        self.assertFalse(res["open"])
        expr = client.expressions[-1]
        self.assertIn('"isToggle": true', expr)
        self.assertIn("agyis-trajectory-hud", expr)

    def test_inject_trajectory_debug_open_view_false(self) -> None:
        client = _StubCDPClient({
            "success": True,
            "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
            "url": "https://127.0.0.1:37277/",
            "open": False,
            "hotkey_registered": True,
        })
        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            res = inject_trajectory_debug(client, open_view=False, brain_dir=self.brain_dir)
        self.assertTrue(res["success"])
        self.assertFalse(res["open"])
        self.assertEqual(res["url"], "https://127.0.0.1:37277/")
        self.assertTrue(res["hotkey_registered"])

        expr = client.expressions[-1]
        self.assertIn('"shouldOpen": false', expr)
        self.assertIn("agyis-trajectory-hud", expr)
        self.assertEqual(len(client.sent_commands), 1)
        method, params = client.sent_commands[0]
        self.assertEqual(method, "Page.addScriptToEvaluateOnNewDocument")
        self.assertIn("F12", params["source"])

    def test_inject_trajectory_debug_with_explicit_convo_id(self) -> None:
        client = _StubCDPClient({
            "success": True,
            "flags": {"enable-trajectory-debug-tools": True, "enable-developer-mode": True},
            "url": "https://127.0.0.1:37277/",
            "open": True,
            "hotkey_registered": True,
        })
        with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None), \
             patch("harness.gui.server.ensure_trajectory_server"):
            res = inject_trajectory_debug(client, conversation_id="explicit-convo-12345", brain_dir=self.brain_dir)
        self.assertTrue(res["success"])
        self.assertEqual(res["convo_id"], "explicit-convo-12345")
        self.assertIn("https://127.0.0.1:37277/", res["url"])

    def test_inject_trajectory_debug_auto_spawns_server(self) -> None:
        client = _StubCDPClient({"success": True, "open": True})
        spawn_calls = []
        with patch("harness.gui.server.ensure_trajectory_server", side_effect=lambda *a, **kw: spawn_calls.append(a)), \
             patch("harness.commands.gui.discover_language_server_endpoint", return_value=None):
            res = inject_trajectory_debug(client, conversation_id="test-spawn-convo", brain_dir=self.brain_dir)
        self.assertIs(res["success"], True)
        self.assertEqual(res["convo_id"], "test-spawn-convo")
        self.assertIs(res["open"], True)
        self.assertEqual(len(spawn_calls), 1)

    @patch("subprocess.check_output")
    def test_discover_language_server_endpoint(self, mock_subprocess) -> None:
        mock_subprocess.return_value = "LISTEN 0 10 127.0.0.1:46203 0.0.0.0:* users:((\"language_server\",pid=123,fd=4))\n"
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.__enter__.return_value = mock_resp
            mock_urlopen.return_value = mock_resp
            endpoint = discover_language_server_endpoint()
            self.assertIsNotNone(endpoint)
            self.assertEqual(endpoint["port"], 46203)
            self.assertEqual(endpoint["url"], "https://127.0.0.1:46203")

    @patch("subprocess.check_output")
    def test_discover_language_server_endpoint_prioritizes_https(self, mock_subprocess) -> None:
        # Port 40285 listed first (HTTP only, returns 401), Port 42161 listed second (HTTPS ConnectRPC, returns 200)
        mock_subprocess.return_value = (
            "LISTEN 0 8192 127.0.0.1:40285 0.0.0.0:* users:((\"language_server\",pid=123,fd=1))\n"
            "LISTEN 0 8192 127.0.0.1:42161 0.0.0.0:* users:((\"language_server\",pid=123,fd=2))\n"
        )
        import urllib.error

        def fake_urlopen(req, timeout=0.25, context=None):
            url = req.full_url
            if "https://127.0.0.1:42161" in url:
                mock_resp = MagicMock()
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            elif "https://127.0.0.1:40285" in url:
                raise urllib.error.URLError("SSL wrong version number")
            elif "http://127.0.0.1:40285" in url:
                raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
            raise urllib.error.URLError("Connection refused")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            endpoint = discover_language_server_endpoint()
            self.assertIsNotNone(endpoint)
            self.assertEqual(endpoint["port"], 42161)
            self.assertEqual(endpoint["proto"], "https")
            self.assertEqual(endpoint["url"], "https://127.0.0.1:42161")

    @patch("subprocess.check_output")
    def test_discover_language_server_endpoint_preferred_proto_http_and_fallback(self, mock_subprocess) -> None:
        mock_subprocess.return_value = (
            "LISTEN 0 8192 127.0.0.1:32809 0.0.0.0:* users:((\"language_server\",pid=123,fd=1))\n"
            "LISTEN 0 8192 127.0.0.1:45357 0.0.0.0:* users:((\"language_server\",pid=123,fd=2))\n"
        )
        import urllib.error

        def fake_urlopen(req, timeout=0.25, context=None):
            url = req.full_url
            if url.startswith("http://127.0.0.1:45357/") or url.startswith("https://127.0.0.1:32809/"):
                mock_resp = MagicMock()
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            raise urllib.error.URLError("Connection refused")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ep_http = discover_language_server_endpoint(candidate_ports=[45357], preferred_proto="http")
            self.assertEqual(ep_http, {"port": 45357, "url": "http://127.0.0.1:45357", "proto": "http"})
            # Default behavior (preferred_proto=None) stays HTTPS-first
            ep_default = discover_language_server_endpoint(candidate_ports=[45357])
            self.assertEqual(ep_default, {"port": 32809, "url": "https://127.0.0.1:32809", "proto": "https"})

        def https_only_urlopen(req, timeout=0.25, context=None):
            if req.full_url.startswith("https://127.0.0.1:32809/"):
                mock_resp = MagicMock()
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            raise urllib.error.URLError("Connection refused")

        with patch("urllib.request.urlopen", side_effect=https_only_urlopen):
            ep_fallback = discover_language_server_endpoint(candidate_ports=[45357], preferred_proto="http")
            self.assertEqual(ep_fallback, {"port": 32809, "url": "https://127.0.0.1:32809", "proto": "https"})

    def test_inject_trajectory_debug_passes_preferred_proto_and_hud_stream_http_locport(self) -> None:
        for url, expected_proto, expected_ports in (
            ("http://127.0.0.1:45357/c/abc", "http", [45357]),
            ("https://127.0.0.1:32809/c/abc", "https", [32809]),
        ):
            client = MagicMock()
            client.evaluate.side_effect = [
                url,
                {"success": True, "flags": {}, "url": url},
                {"success": True, "open": False},
            ]
            with patch("harness.commands.gui.discover_language_server_endpoint", return_value=None) as mock_disc, \
                 patch("harness.gui.server.ensure_trajectory_server"):
                inject_trajectory_debug(client, open_view=False, toggle=False, brain_dir=self.brain_dir)
            mock_disc.assert_called_once_with(candidate_ports=expected_ports, preferred_proto=expected_proto)

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary unavailable")
        stream_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_stream.js")))
        script = f"""
        const fs = require('fs');
        const vm = require('vm');
        const src = fs.readFileSync({stream_path}, 'utf8');
        function probe(location, opts) {{
            const ctx = {{ window: {{ location }}, globalThis: null, global: null }};
            ctx.globalThis = ctx;
            ctx.global = ctx;
            vm.runInNewContext(src, ctx);
            return ctx.window.resolveRpcEndpoint(opts);
        }}
        console.log(JSON.stringify({{
            httpIp: probe({{ protocol: 'http:', hostname: '127.0.0.1', port: '45357', origin: 'http://127.0.0.1:45357' }}),
            httpLocal: probe({{ protocol: 'http:', hostname: 'localhost', port: '45357', origin: 'http://localhost:45357' }}),
            httpOriginOnly: probe({{ protocol: 'http:', hostname: '127.0.0.1', port: '', origin: 'http://127.0.0.1:45357' }}),
            httpsIp: probe({{ protocol: 'https:', hostname: '127.0.0.1', port: '32809', origin: 'https://127.0.0.1:32809' }}),
            playback: probe({{ protocol: 'http:', hostname: '127.0.0.1', port: '40624', origin: 'http://127.0.0.1:40624' }}),
            playbackOverride: probe({{ protocol: 'http:', hostname: '127.0.0.1', port: '40624', origin: 'http://127.0.0.1:40624' }}, {{ port: 45357 }}),
            remote: probe({{ protocol: 'http:', hostname: 'example.com', port: '8080', origin: 'http://example.com:8080' }}),
        }}));
        """
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=True)
        data = json.loads(proc.stdout)
        self.assertEqual(data["httpIp"]["port"], 45357)
        self.assertEqual(data["httpIp"]["baseUrl"], "http://127.0.0.1:45357")
        self.assertEqual(data["httpLocal"]["port"], 45357)
        self.assertEqual(data["httpLocal"]["baseUrl"], "http://localhost:45357")
        self.assertEqual(data["httpOriginOnly"]["port"], 45357)
        self.assertEqual(data["httpOriginOnly"]["baseUrl"], "http://127.0.0.1:45357")
        self.assertEqual(data["httpsIp"]["port"], 32809)
        self.assertEqual(data["httpsIp"]["baseUrl"], "https://127.0.0.1:32809")
        self.assertEqual(data["playback"]["port"], 40623)
        self.assertNotIn(":40624", data["playback"]["baseUrl"])
        self.assertTrue(data["playback"]["baseUrl"].endswith(":40623"))
        self.assertEqual(data["playbackOverride"]["port"], 45357)
        self.assertEqual(data["playbackOverride"]["baseUrl"], "http://127.0.0.1:45357")
        self.assertEqual(data["remote"]["port"], 40623)
        self.assertEqual(data["remote"]["baseUrl"], "http://127.0.0.1:40623")

    @patch("subprocess.check_output")
    def test_discover_language_server_endpoint_empty(self, mock_subprocess) -> None:
        mock_subprocess.side_effect = FileNotFoundError()
        endpoint = discover_language_server_endpoint()
        self.assertIsNone(endpoint)


class TestFormatDevToolsUrls(unittest.TestCase):
    """Tests formatting of DevTools inspection URLs."""

    def test_format_devtools_urls(self) -> None:
        target = {
            "id": "PAGE_UUID",
            "title": "Antigravity Workspace",
            "url": "https://127.0.0.1:37277/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE_UUID",
            "devtoolsFrontendUrl": "/devtools/inspector.html?ws=127.0.0.1:46391/devtools/page/PAGE_UUID",
        }
        urls = format_devtools_urls(46391, target)
        self.assertEqual(urls["port"], "46391")
        self.assertEqual(urls["target_id"], "PAGE_UUID")
        self.assertIn("127.0.0.1:46391", urls["chrome_inspect_url"])
        self.assertEqual(urls["devtools_frontend_url"], "http://127.0.0.1:46391/devtools/inspector.html?ws=127.0.0.1:46391/devtools/page/PAGE_UUID")
        self.assertIn("devtools://devtools/bundled/inspector.html?ws=127.0.0.1:46391/devtools/page/PAGE_UUID", urls["bundled_inspector_url"])

if __name__ == "__main__":
    unittest.main()
