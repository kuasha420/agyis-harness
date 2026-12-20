# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit & contract tests for Phase 2 Dual-Mode Trajectory HUD (MCP App Server).
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any, Dict, Optional
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands.gui import cmd_gui
from harness.delivery.constants import DISTRIBUTABLE_ITEMS, DeliveryMode
from harness.delivery.copy_install import copy_distributable_tree
from harness.delivery.installer import PluginInstaller
from harness.delivery.surfaces import sync_surfaces_impl
from harness.gui.mcp_app import (
    HUD_FEATURE_FLAG,
    HUD_MIME_TYPE,
    HUD_RESOURCE_URI,
    MAX_TOOL_RESULT_BYTES,
    MCPAppServer,
)
from harness.gui.server import _ALLOWED_PLAYBACK_ASSETS
from harness.runtime.feature_flags import set_feature_flag


class _IsolatedMCPFeatureEnv:
    """Hermetic env isolator for MCP feature-flag tests (zero mocks)."""

    def __init__(self, state_dir: Path, extra_env: Optional[Dict[str, str]] = None) -> None:
        self._state_dir = state_dir
        self._extra = extra_env or {}
        self._saved: Dict[str, Optional[str]] = {}

    def __enter__(self) -> _IsolatedMCPFeatureEnv:
        keys = {
            "AGYIS_CONFIG_DIR",
            "AGYIS_HARNESS_STATE_DIR",
            "AGYIS_RELEASE_CHANNEL",
            "AGYIS_FEATURES",
            *self._extra.keys(),
        }
        for key in list(os.environ):
            if key.startswith("AGYIS_FEATURE_"):
                keys.add(key)
        for key in keys:
            self._saved[key] = os.environ.get(key)
            os.environ.pop(key, None)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self._state_dir)
        for key, val in self._extra.items():
            os.environ[key] = val
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for key, orig in self._saved.items():
            if orig is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = orig


def _write_sample_brain(root: Path, convo_id: str = "convo-alpha-1111", step_count: int = 5) -> Path:
    brain_dir = root / "brain"
    logs_dir = brain_dir / convo_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for idx in range(step_count):
        entry = {
            "step_index": idx,
            "type": "TOOL_CALL" if idx % 2 == 1 else "ASSISTANT",
            "text": f"Step {idx} summary text",
            "input_tokens": 100 + idx * 10,
            "output_tokens": 50 + idx,
            "tool_calls": [{"name": "read_file", "args": {"Path": "/tmp/a.py"}}] if idx % 2 == 1 else [],
        }
        lines.append(json.dumps(entry))
    (logs_dir / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return brain_dir


class TestMCPAppServer(unittest.TestCase):
    """Tests for zero-dep stdlib JSON-RPC 2.0 MCP App Server."""

    def test_initialize_ping_and_notifications(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            server = MCPAppServer(brain_dir=Path(tmp))
            init_resp = server.handle_message({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            })
            assert init_resp is not None
            self.assertEqual(init_resp["id"], 1)
            self.assertEqual(init_resp["result"]["protocolVersion"], "2025-06-18")
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agyis-hud")
            self.assertIn("tools", init_resp["result"]["capabilities"])
            self.assertIn("resources", init_resp["result"]["capabilities"])

            self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))
            self.assertIsNone(server.handle_message({"jsonrpc": "2.0", "method": "notifications/cancelled"}))

            ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            assert ping_resp is not None
            self.assertEqual(ping_resp["result"], {})

    def test_resources_list_and_read_csp_compliance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            with _IsolatedMCPFeatureEnv(
                tmp_path / "state",
                {"AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1"},
            ):
                server = MCPAppServer(brain_dir=tmp_path, workspace_root=ws_dir)
                list_resp = server.handle_message({"jsonrpc": "2.0", "id": 10, "method": "resources/list"})
                assert list_resp is not None
                resources = list_resp["result"]["resources"]
                self.assertEqual(len(resources), 1)
                self.assertEqual(resources[0]["uri"], HUD_RESOURCE_URI)
                self.assertEqual(resources[0]["mimeType"], HUD_MIME_TYPE)
                self.assertFalse(resources[0]["_meta"]["ui"]["prefersBorder"])

                read_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "resources/read",
                    "params": {"uri": HUD_RESOURCE_URI},
                })
                assert read_resp is not None
                contents = read_resp["result"]["contents"]
                self.assertEqual(len(contents), 1)
                self.assertFalse(contents[0]["_meta"]["ui"]["prefersBorder"])
                html = contents[0]["text"]
                self.assertIn("ui/initialize", html)
                self.assertIn("ui/notifications/initialized", html)
                self.assertIn("com.google.antigravity/toggle-aux-pane", html)

                banned = re.compile(
                    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b"
                    r"|Roboto|transition:\s*all|Math\.random|\bfetch\s*\(|localStorage|indexedDB",
                    re.IGNORECASE,
                )
                self.assertIsNone(banned.search(html))
                self.assertNotIn("mcp_app_hud.html", _ALLOWED_PLAYBACK_ASSETS)

                bad_uri = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "resources/read",
                    "params": {"uri": "ui://agyis/missing.html"},
                })
                assert bad_uri is not None
                self.assertEqual(bad_uri["error"]["code"], -32602)

    def test_resources_read_dev_html_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            custom_html = tmp_path / "custom_hud.html"
            custom_html.write_text("<html><body>dev-override</body></html>", encoding="utf-8")
            with _IsolatedMCPFeatureEnv(
                tmp_path / "state",
                {"AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1"},
            ):
                server = MCPAppServer(brain_dir=tmp_path, dev_html_path=custom_html, workspace_root=ws_dir)
                resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "resources/read",
                    "params": {"uri": HUD_RESOURCE_URI},
                })
                assert resp is not None
                self.assertIn("dev-override", resp["result"]["contents"][0]["text"])

    def test_tools_list_and_call_pagination_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            brain_dir = _write_sample_brain(tmp_path, "convo-alpha-1111", step_count=7)
            with _IsolatedMCPFeatureEnv(
                tmp_path / "state",
                {"AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1"},
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)

                tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 20, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
                self.assertEqual(set(tools.keys()), {"open_trajectory_hud", "app_list_conversations", "app_load_trajectory"})
                self.assertEqual(tools["open_trajectory_hud"]["_meta"]["ui"]["resourceUri"], HUD_RESOURCE_URI)

                open_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {"name": "open_trajectory_hud", "arguments": {}},
                })
                assert open_resp is not None
                sc = open_resp["result"]["structuredContent"]
                self.assertEqual(sc["active_cid"], "convo-alpha-1111")
                self.assertNotIn("steps", sc["trajectory"])
                self.assertLess(len(json.dumps(open_resp["result"]).encode("utf-8")), MAX_TOOL_RESULT_BYTES)

                list_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 22,
                    "method": "tools/call",
                    "params": {"name": "app_list_conversations", "arguments": {"limit": 10}},
                })
                assert list_resp is not None
                self.assertEqual(len(list_resp["result"]["structuredContent"]["conversations"]), 1)

                page1 = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 23,
                    "method": "tools/call",
                    "params": {
                        "name": "app_load_trajectory",
                        "arguments": {"cid": "convo-alpha-1111", "step_offset": 0, "step_limit": 4},
                    },
                })
                assert page1 is not None
                sc1 = page1["result"]["structuredContent"]
                self.assertEqual(len(sc1["steps"]), 4)
                self.assertEqual(sc1["total_steps"], 7)
                self.assertTrue(sc1["has_more"])
                self.assertEqual(sc1["next_offset"], 4)
                self.assertIn("token_breakdown", sc1)
                self.assertIn("transcript_path", sc1)

                page2 = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 24,
                    "method": "tools/call",
                    "params": {
                        "name": "app_load_trajectory",
                        "arguments": {"cid": "convo-alpha-1111", "step_offset": 4, "step_limit": 4},
                    },
                })
                assert page2 is not None
                sc2 = page2["result"]["structuredContent"]
                self.assertEqual(len(sc2["steps"]), 3)
                self.assertFalse(sc2["has_more"])

                err_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 25,
                    "method": "tools/call",
                    "params": {"name": "app_load_trajectory", "arguments": {"cid": "../escape"}},
                })
                assert err_resp is not None
                self.assertTrue(err_resp["result"]["isError"])

    def test_stable_channel_gates_sidebar_mcp_hud_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_dir = tmp_path / "state"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            brain_dir = _write_sample_brain(tmp_path, "convo-stable-0001", step_count=3)

            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)

                init_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18"},
                })
                assert init_resp is not None
                self.assertEqual(init_resp["result"]["serverInfo"]["name"], "agyis-hud")
                self.assertIn("tools", init_resp["result"]["capabilities"])
                self.assertIn("resources", init_resp["result"]["capabilities"])

                ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
                assert ping_resp is not None
                self.assertEqual(ping_resp["result"], {})

                tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
                assert tools_resp is not None
                self.assertEqual(tools_resp["result"], {"tools": []})

                res_list = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
                assert res_list is not None
                self.assertEqual(res_list["result"], {"resources": []})

                res_read = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "resources/read",
                    "params": {"uri": HUD_RESOURCE_URI},
                })
                assert res_read is not None
                self.assertEqual(res_read["error"]["code"], -32002)
                read_err_msg = res_read["error"]["message"]
                self.assertIn(HUD_FEATURE_FLAG, read_err_msg)
                self.assertIn("agyis flags enable interactive_cockpit_mcp", read_err_msg)
                self.assertIn("agyis gui", read_err_msg)
                self.assertIn("Trajectory Debug View", read_err_msg)

                bad_uri = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "resources/read",
                    "params": {"uri": "ui://agyis/unknown.html"},
                })
                assert bad_uri is not None
                self.assertEqual(bad_uri["error"]["code"], -32602)

                for idx, (tool_name, tool_args) in enumerate(
                    (
                        ("open_trajectory_hud", {}),
                        ("app_list_conversations", {"limit": 5}),
                        ("app_load_trajectory", {"cid": "convo-stable-0001"}),
                    ),
                    start=7,
                ):
                    call_resp = server.handle_message({
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": tool_args},
                    })
                    assert call_resp is not None
                    result = call_resp["result"]
                    self.assertTrue(result["isError"])
                    err_text = result["content"][0]["text"]
                    self.assertIn(HUD_FEATURE_FLAG, err_text)
                    self.assertIn("agyis flags enable interactive_cockpit_mcp", err_text)
                    self.assertIn("agyis gui", err_text)
                    self.assertIn("Trajectory Debug View", err_text)

                unknown_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool", "arguments": {}},
                })
                assert unknown_resp is not None
                self.assertTrue(unknown_resp["result"]["isError"])
                self.assertIn("Unknown tool", unknown_resp["result"]["content"][0]["text"])

                # Unhashable or empty tool names return a clean tool error without raising TypeError
                for bad_idx, bad_name in enumerate((["bad"], {"bad": 1}, ""), start=12):
                    unhash_resp = server.handle_message({
                        "jsonrpc": "2.0",
                        "id": bad_idx,
                        "method": "tools/call",
                        "params": {"name": bad_name, "arguments": {}},
                    })
                    assert unhash_resp is not None
                    self.assertTrue(unhash_resp["result"]["isError"])
                    self.assertIn("Unknown tool", unhash_resp["result"]["content"][0]["text"])

                # Blank-string or omitted workspace_root normalizes safely to None instead of Path("")
                self.assertIsNone(MCPAppServer(brain_dir=brain_dir).workspace_root)
                blank_ws_server = MCPAppServer(brain_dir=brain_dir, workspace_root="   ")
                self.assertIsNone(blank_ws_server.workspace_root)
                blank_ws_tools = blank_ws_server.handle_message({"jsonrpc": "2.0", "id": 15, "method": "tools/list"})
                assert blank_ws_tools is not None
                self.assertEqual(blank_ws_tools["result"]["tools"], [])

            # Malformed env override reports clean JSON-RPC error without crashing
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {
                    "AGYIS_RELEASE_CHANNEL": "stable",
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "maybe",
                },
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                bad_flag_resp = server.handle_message({"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
                assert bad_flag_resp is not None
                self.assertEqual(bad_flag_resp["error"]["code"], -32603)
                self.assertIn("Feature flag configuration error", bad_flag_resp["error"]["message"])

    def test_cockpit_mcp_flag_opt_in_and_rc_channel_restore_full_hud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_dir = tmp_path / "state"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            brain_dir = _write_sample_brain(tmp_path, "convo-gamma-3333", step_count=4)

            # 1. stable + persisted flag override via set_feature_flag restores full HUD
            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                self.assertEqual(
                    server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"],  # type: ignore[index]
                    [],
                )

                set_feature_flag(HUD_FEATURE_FLAG, True, scope="global")
                tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
                self.assertEqual(
                    set(tools.keys()),
                    {"open_trajectory_hud", "app_list_conversations", "app_load_trajectory"},
                )
                entrypoints = tools["open_trajectory_hud"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
                self.assertEqual({ep["type"] for ep in entrypoints}, {"aux_pane", "global"})

                res_list = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
                assert res_list is not None
                self.assertEqual(len(res_list["result"]["resources"]), 1)
                self.assertEqual(res_list["result"]["resources"][0]["uri"], HUD_RESOURCE_URI)

                res_read = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "resources/read",
                    "params": {"uri": HUD_RESOURCE_URI},
                })
                assert res_read is not None
                self.assertIn("ui/initialize", res_read["result"]["contents"][0]["text"])

                call_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "open_trajectory_hud", "arguments": {}},
                })
                assert call_resp is not None
                self.assertNotIn("isError", call_resp["result"])
                self.assertEqual(call_resp["result"]["structuredContent"]["active_cid"], "convo-gamma-3333")

                # Resetting the override returns stable channel to gated state
                set_feature_flag(HUD_FEATURE_FLAG, None, scope="global")
                reset_tools = server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "tools/list"})
                assert reset_tools is not None
                self.assertEqual(reset_tools["result"]["tools"], [])

                # Workspace-scoped override on stable channel enables full HUD (and resets cleanly)
                set_feature_flag(HUD_FEATURE_FLAG, True, scope="workspace", workspace_root=ws_dir)
                ws_tools = server.handle_message({"jsonrpc": "2.0", "id": 60, "method": "tools/list"})
                assert ws_tools is not None
                self.assertEqual(len(ws_tools["result"]["tools"]), 3)
                # Blank-string workspace_root falls back to None (does not pick up ws_dir override)
                blank_ws_srv = MCPAppServer(brain_dir=brain_dir, workspace_root="")
                self.assertIsNone(blank_ws_srv.workspace_root)
                self.assertEqual(
                    blank_ws_srv.handle_message({"jsonrpc": "2.0", "id": 61, "method": "tools/list"})["result"]["tools"],  # type: ignore[index]
                    [],
                )
                set_feature_flag(HUD_FEATURE_FLAG, None, scope="workspace", workspace_root=ws_dir)
                self.assertEqual(
                    server.handle_message({"jsonrpc": "2.0", "id": 62, "method": "tools/list"})["result"]["tools"],  # type: ignore[index]
                    [],
                )

            # 2. stable + env override AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP=1 restores full HUD
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {
                    "AGYIS_RELEASE_CHANNEL": "stable",
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                },
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                env_tools = server.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
                assert env_tools is not None
                self.assertEqual(len(env_tools["result"]["tools"]), 3)
                env_res = server.handle_message({"jsonrpc": "2.0", "id": 8, "method": "resources/list"})
                assert env_res is not None
                self.assertEqual(len(env_res["result"]["resources"]), 1)

                # Non-UTF-8 dev_html_path reports HUD asset load failure, not flag config error
                bad_utf8 = tmp_path / "invalid_utf8_hud.html"
                bad_utf8.write_bytes(b"\xff\xfe\x00not-utf8")
                bad_asset_srv = MCPAppServer(brain_dir=brain_dir, dev_html_path=bad_utf8, workspace_root=ws_dir)
                bad_asset_resp = bad_asset_srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 80,
                    "method": "resources/read",
                    "params": {"uri": HUD_RESOURCE_URI},
                })
                assert bad_asset_resp is not None
                self.assertEqual(bad_asset_resp["error"]["code"], -32603)
                self.assertIn("Failed to load HUD asset", bad_asset_resp["error"]["message"])
                self.assertNotIn("Feature flag configuration error", bad_asset_resp["error"]["message"])

            # 3. rc and dev channels enable interactive_cockpit_mcp by default
            for chan_idx, chan_name in enumerate(("rc", "dev"), start=9):
                with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": chan_name}):
                    server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                    chan_tools = server.handle_message({"jsonrpc": "2.0", "id": chan_idx * 10 + 1, "method": "tools/list"})
                    assert chan_tools is not None
                    self.assertEqual(len(chan_tools["result"]["tools"]), 3)
                    chan_res = server.handle_message({"jsonrpc": "2.0", "id": chan_idx * 10 + 2, "method": "resources/list"})
                    assert chan_res is not None
                    self.assertEqual(len(chan_res["result"]["resources"]), 1)
                    chan_call = server.handle_message({
                        "jsonrpc": "2.0",
                        "id": chan_idx * 10 + 3,
                        "method": "tools/call",
                        "params": {"name": "open_trajectory_hud", "arguments": {}},
                    })
                    assert chan_call is not None
                    self.assertEqual(chan_call["result"]["structuredContent"]["active_cid"], "convo-gamma-3333")

            # 4. rc channel + explicit opt-out AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP=0 disables HUD
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {
                    "AGYIS_RELEASE_CHANNEL": "rc",
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "0",
                },
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                self.assertEqual(
                    server.handle_message({"jsonrpc": "2.0", "id": 12, "method": "tools/list"})["result"]["tools"],  # type: ignore[index]
                    [],
                )
                self.assertEqual(
                    server.handle_message({"jsonrpc": "2.0", "id": 13, "method": "resources/list"})["result"]["resources"],  # type: ignore[index]
                    [],
                )

    def test_serve_stdio_round_trip_and_cmd_gui_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain_dir = _write_sample_brain(Path(tmp), "convo-beta-2222", step_count=2)
            stdin = io.StringIO(
                "\n".join([
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    "{not-json",
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                ]) + "\n"
            )
            stdout = io.StringIO()
            server = MCPAppServer(brain_dir=brain_dir)
            rc = server.serve(stdin=stdin, stdout=stdout)
            self.assertEqual(rc, 0)
            lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(lines), 3)
            self.assertEqual(lines[0]["id"], 1)
            self.assertEqual(lines[1]["error"]["code"], -32700)
            self.assertEqual(lines[2]["result"], {})

            with patch("sys.stdin", io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n")):
                with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                    args = argparse.Namespace(mcp=True, brain_dir=brain_dir, mcp_dev_html=None)
                    self.assertEqual(cmd_gui(args), 0)
                    out_obj = json.loads(mock_out.getvalue().strip())
                    self.assertEqual(out_obj["id"], 9)
                    self.assertEqual(out_obj["result"], {})

            parser = build_parser()
            parsed = parser.parse_args(["gui", "--mcp", "--brain-dir", "/tmp/b", "--mcp-dev-html", "/tmp/h.html"])
            self.assertTrue(parsed.mcp)
            self.assertEqual(parsed.brain_dir, Path("/tmp/b"))
            self.assertEqual(parsed.mcp_dev_html, Path("/tmp/h.html"))

            with patch("harness.gui.server.TrajectoryServer") as mock_srv_cls:
                mock_srv = mock_srv_cls.return_value
                with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                    rc_srv = cmd_gui(argparse.Namespace(mcp=False, server=True, server_port=None))
                    self.assertEqual(rc_srv, 0)
                    self.assertEqual(mock_srv_cls.call_args[0][0], ("127.0.0.1", 40624))
                    mock_srv.serve_forever.assert_called_once()
                    mock_srv.server_close.assert_called_once()
                    self.assertIn("listening on http://127.0.0.1:40624", mock_out.getvalue())

                mock_srv_cls.reset_mock()
                mock_srv.reset_mock()
                with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                    rc_srv2 = cmd_gui(argparse.Namespace(mcp=False, server=True, server_port=40999, json=True))
                    self.assertEqual(rc_srv2, 0)
                    self.assertEqual(mock_srv_cls.call_args[0][0], ("127.0.0.1", 40999))
                    srv_json = json.loads(mock_out.getvalue().strip())
                    self.assertEqual(srv_json["port"], 40999)
                    mock_srv.serve_forever.assert_called_once()
                    mock_srv.server_close.assert_called_once()


class TestMCPConfigDeliveryAndPermissions(unittest.TestCase):
    """Tests for mcp_config.json packaging, COPY/SYMLINK delivery, and 0o600 parity."""

    def test_copy_delivery_includes_mcp_config_and_0600_surface(self) -> None:
        self.assertIn("mcp_config.json", DISTRIBUTABLE_ITEMS)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target_dir = tmp_path / "config" / "plugins" / "agyis-harness"
            cfg_dir = tmp_path / "config"
            surface_dir = tmp_path / "antigravity"
            bin_dir = tmp_path / "bin"

            installer = PluginInstaller(
                default_target_dir=target_dir,
                config_dir=cfg_dir,
                surfaces=[surface_dir],
                bin_dir=bin_dir,
                aux_bin_dirs=[],
            )
            res = installer.install(mode=DeliveryMode.COPY, all_surfaces=True)
            self.assertTrue(res.success)
            self.assertIn("mcp_config.json", res.items_installed)
            self.assertTrue((target_dir / "mcp_config.json").is_file())
            mcp_data = json.loads((target_dir / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertIn("agyis", mcp_data["mcpServers"])

            canonical_mcp = cfg_dir / "mcp_config.json"
            self.assertTrue(canonical_mcp.is_file())
            mode = stat.S_IMODE(os.stat(canonical_mcp).st_mode)
            self.assertEqual(mode, 0o600)

            sync_surfaces_impl([surface_dir], cfg_dir, dry_run=False)
            self.assertTrue((surface_dir / "mcp_config.json").is_symlink())

            # Tighten existing 0o644 mcp_config.json back to 0o600
            os.chmod(canonical_mcp, 0o644)
            self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o644)
            sync_surfaces_impl([surface_dir], cfg_dir, dry_run=False)
            self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o600)

            # copy_distributable_tree replaces existing symlink at target/mcp_config.json
            copy_dst = tmp_path / "copy_replace_target"
            copy_dst.mkdir(parents=True, exist_ok=True)
            (copy_dst / "mcp_config.json").symlink_to(tmp_path / "dangling_target.json")
            installed = copy_distributable_tree(
                installer.source_dir,
                copy_dst,
                installer._find_distributable_item,
            )
            self.assertIn("mcp_config.json", installed)
            self.assertFalse((copy_dst / "mcp_config.json").is_symlink())
            self.assertTrue((copy_dst / "mcp_config.json").is_file())

            # SYMLINK mode on packaged wheel returns success=False
            wheel_src = tmp_path / "wheel_site_packages"
            (wheel_src / "harness").mkdir(parents=True, exist_ok=True)
            (wheel_src / "harness" / "plugin.json").write_text('{"name": "agyis-harness"}\n', encoding="utf-8")
            wheel_installer = PluginInstaller(
                source_dir=wheel_src,
                default_target_dir=tmp_path / "wheel_target",
                config_dir=tmp_path / "wheel_cfg",
                surfaces=[tmp_path / "wheel_surface"],
                bin_dir=tmp_path / "wheel_bin",
                aux_bin_dirs=[],
            )
            wheel_sym_res = wheel_installer.install(mode=DeliveryMode.SYMLINK)
            self.assertFalse(wheel_sym_res.success)
            self.assertIn("use --copy", wheel_sym_res.message)

            # SYMLINK mode on real temp source checkout creates root symlinks
            checkout_src = tmp_path / "src_checkout"
            (checkout_src / "harness" / "gui").mkdir(parents=True, exist_ok=True)
            (checkout_src / "harness" / "hooks").mkdir(parents=True, exist_ok=True)
            (checkout_src / "harness" / "runtime").mkdir(parents=True, exist_ok=True)
            (checkout_src / "harness" / "skills").mkdir(parents=True, exist_ok=True)
            (checkout_src / "harness" / "rules").mkdir(parents=True, exist_ok=True)
            (checkout_src / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
            (checkout_src / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
            (checkout_src / "harness" / "gui" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
            (checkout_src / "harness" / "hooks" / "hooks.json").write_text('{"hooks":{}}\n', encoding="utf-8")
            (checkout_src / "harness" / "runtime" / "matrix.json").write_text('{}\n', encoding="utf-8")

            sym_target = tmp_path / "sym_cfg" / "plugins" / "agyis-harness"
            sym_installer = PluginInstaller(
                source_dir=checkout_src,
                default_target_dir=sym_target,
                config_dir=tmp_path / "sym_cfg",
                surfaces=[tmp_path / "sym_surface"],
                bin_dir=tmp_path / "sym_bin",
                aux_bin_dirs=[],
            )
            sym_res = sym_installer.install(mode=DeliveryMode.SYMLINK)
            self.assertTrue(sym_res.success)
            self.assertTrue((checkout_src / "mcp_config.json").is_symlink())
            self.assertTrue((checkout_src / "hooks.json").is_symlink())
            self.assertTrue(sym_target.is_symlink())

    def test_mcp_app_hud_html_inspector_clear_ttl_and_version(self) -> None:
        """P1-RT-5 & P2-RT-1: Clears inspectorDetail on 0-step switch, evicts expired RPCs, and tracks __version__."""
        import importlib.resources
        import shutil
        import subprocess
        import harness

        html = importlib.resources.files("harness.gui.assets").joinpath("mcp_app_hud.html").read_text(encoding="utf-8")
        self.assertIn(f'version: "{harness.__version__}"', html)
        self.assertNotIn("2.0.0-rc1", html)
        self.assertIn("REQUEST_TTL_MS", html)
        self.assertIn("evictExpiredRequests", html)

        script_match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        self.assertIsNotNone(script_match)
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify mcp_app_hud.html runtime behavior")

        harness_js = r"""
const posted = [];
const listeners = {};
const elements = {};
function makeEl(id) {
  return {
    id, textContent: "", innerHTML: "", value: "", className: "",
    style: { setProperty() {} },
    classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, toggle(c,f){ if(f) this._s.add(c); else this._s.delete(c); }, contains(c){return this._s.has(c);} },
    children: [],
    appendChild(ch) { this.children.push(ch); },
    addEventListener(ev, fn) { (listeners["el:" + id + ":" + ev] ||= []).push(fn); },
    setAttribute() {}, getAttribute() { return "all"; }
  };
}
let nowMs = 1000000;
Date.now = () => nowMs;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag); },
  querySelectorAll() { return []; }
};
global.window.postMessage = (msg) => {};
""" + script_match.group(1) + r"""
(async () => {
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  if (!initMsg || initMsg.params.appInfo.version !== """ + json.dumps(harness.__version__) + r""") {
    throw new Error("Bad appInfo version: " + JSON.stringify(initMsg));
  }
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: { hostCapabilities: {} } } });
  await Promise.resolve();

  // Populate 1 step, then switch to 0 steps and verify inspectorDetail is cleared
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: { active_cid: "c1", trajectory: { total_steps: 1, steps: [{ step_index: 0, type: "ASSISTANT", text: "hi" }] } }
  } } });
  if (!elements["inspector-detail"].textContent.includes("hi")) {
    throw new Error("Inspector did not populate on step 0");
  }
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: { active_cid: "c2", trajectory: { total_steps: 0, steps: [] } }
  } } });
  if (elements["inspector-detail"].textContent !== "") {
    throw new Error("Inspector was not cleared on 0-step switch: " + elements["inspector-detail"].textContent);
  }

  // Fill remaining 23+1=24 in-flight slots without host replies, advance past TTL, and verify 25th call succeeds
  const selectEl = elements["convo-select"];
  const onChange = listeners["el:convo-select:change"][0];
  for (let i = 0; i < 24; i++) {
    selectEl.value = "cid-" + i;
    onChange();
  }
  const throttledBefore = posted.length;
  selectEl.value = "cid-overflow";
  onChange();
  if (posted.length !== throttledBefore) {
    throw new Error("Expected 25th call before TTL to be throttled");
  }
  nowMs += 31000;
  selectEl.value = "cid-after-ttl";
  onChange();
  if (posted.length !== throttledBefore + 1) {
    throw new Error("Expected TTL eviction to allow new call after 30s");
  }
  console.log("HUD_RUNTIME_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin, "-e", harness_js], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("HUD_RUNTIME_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
