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

import pytest

from harness.cli import build_parser
from tests.helpers.fixtures import require_node, symlink_or_skip

pytestmark = pytest.mark.integration
from harness.commands.gui import cmd_gui
from harness.delivery.constants import DISTRIBUTABLE_ITEMS, DeliveryMode
from harness.delivery.copy_install import copy_distributable_tree
from harness.delivery.installer import PluginInstaller
from harness.delivery.surfaces import sync_surfaces_impl
from harness.gui.mcp_app import (
    CARD_RESOURCE_URI,
    HUD_FEATURE_FLAG,
    HUD_MIME_TYPE,
    HUD_RESOURCE_URI,
    MAX_TOOL_RESULT_BYTES,
    MCPAppServer,
    _enforce_result_budget,
)

_ALL_REGENT_TOOLS = frozenset({
    "open_trajectory_hud",
    "show_mcp_savings_card",
    "show_obligation_card",
    "show_fleet_card",
    "app_load_fleet_card",
    "view_re_artifact",
    "app_list_conversations",
    "app_load_trajectory",
    "app_save_cockpit_prefs",
    "app_load_re_overlay",
    "app_load_mcp_telemetry",
    "app_load_observatory",
    "app_re_overlay_mutate",
    "app_watchtower_autoheal",
    "get_watchtower_state",
    "run_watchtower_brief",
})
_ALL_FLEET_TOOLS = frozenset({
    "fleet_init_session",
    "fleet_add",
    "fleet_post",
    "fleet_read",
    "fleet_status",
    "fleet_plan",
    "fleet_land",
    "fleet_kill",
    "fleet_model",
})
_ALL_MCP_TOOLS = _ALL_REGENT_TOOLS | _ALL_FLEET_TOOLS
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
            "AGYIS_FLEET_BOARD_V1",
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
                {
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                    "AGYIS_FEATURE_REGENT_GOVERNOR": "0",
                },
            ):
                server = MCPAppServer(brain_dir=tmp_path, workspace_root=ws_dir)
                list_resp = server.handle_message({"jsonrpc": "2.0", "id": 10, "method": "resources/list"})
                assert list_resp is not None
                resources = list_resp["result"]["resources"]
                self.assertEqual(len(resources), 2)
                res_by_uri = {r["uri"]: r for r in resources}
                self.assertEqual(set(res_by_uri.keys()), {HUD_RESOURCE_URI, CARD_RESOURCE_URI})
                self.assertEqual(res_by_uri[HUD_RESOURCE_URI]["mimeType"], HUD_MIME_TYPE)
                self.assertFalse(res_by_uri[HUD_RESOURCE_URI]["_meta"]["ui"]["prefersBorder"])
                self.assertFalse(res_by_uri[CARD_RESOURCE_URI]["_meta"]["com.google.antigravity/ui"]["scrollable"])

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
                {
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                    "AGYIS_FEATURE_REGENT_GOVERNOR": "0",
                },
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
                {
                    "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                    "AGYIS_FEATURE_REGENT_GOVERNOR": "0",
                },
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)

                tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 20, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
                self.assertEqual(set(tools.keys()), _ALL_MCP_TOOLS)
                self.assertEqual(tools["open_trajectory_hud"]["_meta"]["ui"]["resourceUri"], HUD_RESOURCE_URI)
                self.assertEqual(tools["show_mcp_savings_card"]["_meta"]["ui"]["resourceUri"], CARD_RESOURCE_URI)
                self.assertEqual(tools["show_obligation_card"]["_meta"]["ui"]["resourceUri"], CARD_RESOURCE_URI)
                self.assertEqual(tools["show_fleet_card"]["_meta"]["ui"]["resourceUri"], CARD_RESOURCE_URI)
                self.assertEqual(tools["app_load_fleet_card"]["_meta"]["ui"]["visibility"], ["app"])
                file_eps = tools["view_re_artifact"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
                self.assertEqual(file_eps[0]["type"], "file")
                self.assertEqual(file_eps[0]["extensions"], [".rekb", ".ghidramap"])
                view_schema = tools["view_re_artifact"]["inputSchema"]
                self.assertFalse(view_schema["additionalProperties"])
                self.assertTrue(view_schema["properties"]["file"]["additionalProperties"])
                for tname, tdef in tools.items():
                    ann = tdef["annotations"]
                    self.assertIs(ann["destructiveHint"], tname == "fleet_kill", tname)
                    self.assertIs(ann["idempotentHint"], tname != "fleet_kill", tname)
                    expected_ro = tname not in (
                        "app_save_cockpit_prefs",
                        "app_re_overlay_mutate",
                        "app_watchtower_autoheal",
                        "run_watchtower_brief",
                        "fleet_init_session",
                        "fleet_add",
                        "fleet_post",
                        "fleet_plan",
                        "fleet_land",
                        "fleet_kill",
                        "fleet_model",
                    )
                    self.assertIs(ann["readOnlyHint"], expected_ro, tname)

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
                qe = sc1["quota_estimate"]
                for qk in ("family", "pool", "input_per_m", "output_per_m", "carbon_3x_surcharge", "est_usd"):
                    self.assertIn(qk, qe)
                self.assertEqual(qe["est_usd"], 0.0041)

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

                # Cold-start root bootstrap: newer swarm child must NOT beat root as default_cid/active_cid
                import sqlite3
                import time
                boot_root = tmp_path / "boot"
                boot_brain = boot_root / "brain"
                boot_state = tmp_path / "boot_state"
                now_ts = time.time()
                for c_id, age_s in (("root-main", 120.0), ("w9-worker", 5.0)):
                    ld = boot_brain / c_id / ".system_generated" / "logs"
                    ld.mkdir(parents=True, exist_ok=True)
                    tf = ld / "transcript.jsonl"
                    tf.write_text(json.dumps({"step_index": 0, "type": "ASSISTANT", "text": c_id}) + "\n", encoding="utf-8")
                    os.utime(tf, (now_ts - age_s, now_ts - age_s))
                cdb = sqlite3.connect(boot_root / "conversation_summaries.db")
                cdb.execute(
                    "CREATE TABLE conversation_summaries ("
                    "conversation_id TEXT PRIMARY KEY, title TEXT, agent_name TEXT, "
                    "parent_conversation_id TEXT, nesting_depth INTEGER, step_count INTEGER, status TEXT)"
                )
                cdb.executemany(
                    "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        ("root-main", "Main Planning Thread", "", "", 0, 10, "IDLE"),
                        ("w9-worker", "", "w9-convo-titles-autoload", "root-main", 1, 3, "RUNNING"),
                    ],
                )
                cdb.commit()
                cdb.close()

                boot_srv = MCPAppServer(brain_dir=boot_brain, workspace_root=ws_dir, state_dir=boot_state)
                blist = boot_srv.handle_message({
                    "jsonrpc": "2.0", "id": 26, "method": "tools/call",
                    "params": {"name": "app_list_conversations", "arguments": {"limit": 10}},
                })
                assert blist is not None
                blist_sc = blist["result"]["structuredContent"]
                self.assertEqual(blist_sc["default_cid"], "root-main")
                self.assertIn("prefs", blist_sc)
                by_cid = {c["id"]: c for c in blist_sc["conversations"]}
                self.assertEqual(by_cid["root-main"]["display_title"], "[Root] Main Planning Thread")
                self.assertTrue(by_cid["w9-worker"]["display_title"].startswith("[Swarm] w9-convo-titles-autoload"))

                bopen = boot_srv.handle_message({
                    "jsonrpc": "2.0", "id": 27, "method": "tools/call",
                    "params": {"name": "open_trajectory_hud", "arguments": {}},
                })
                assert bopen is not None
                bopen_sc = bopen["result"]["structuredContent"]
                self.assertEqual(bopen_sc["active_cid"], "root-main")
                self.assertEqual(bopen_sc["default_cid"], "root-main")
                self.assertIsNotNone(bopen_sc["trajectory"])

                # Valid prefs.selected_cid overrides root default on open_trajectory_hud
                boot_srv.handle_message({
                    "jsonrpc": "2.0", "id": 28, "method": "tools/call",
                    "params": {"name": "app_save_cockpit_prefs", "arguments": {"selected_cid": "w9-worker"}},
                })
                bopen2 = boot_srv.handle_message({
                    "jsonrpc": "2.0", "id": 29, "method": "tools/call",
                    "params": {"name": "open_trajectory_hud", "arguments": {}},
                })
                assert bopen2 is not None
                self.assertEqual(bopen2["result"]["structuredContent"]["active_cid"], "w9-worker")
                self.assertEqual(bopen2["result"]["structuredContent"]["default_cid"], "root-main")

    def test_stable_channel_enables_hud_by_default_and_explicit_disable_gates_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_dir = tmp_path / "state"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            brain_dir = _write_sample_brain(tmp_path, "convo-stable-0001", step_count=3)

            # GA: stable channel enables all 25 tools (16 Regent + 9 Fleet) and 2 UI resources by default
            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)
                default_tools = server.handle_message({"jsonrpc": "2.0", "id": 100, "method": "tools/list"})
                assert default_tools is not None
                self.assertEqual({t["name"] for t in default_tools["result"]["tools"]}, _ALL_MCP_TOOLS)

            # Explicit HUD opt-out gates all Regent HUD tools & resources while keeping fleet_* tools independent
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {"AGYIS_RELEASE_CHANNEL": "stable", "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "0"},
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)

                init_resp = server.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}},
                    },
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
                self.assertEqual({t["name"] for t in tools_resp["result"]["tools"]}, _ALL_FLEET_TOOLS)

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

                self.assertIsNone(MCPAppServer(brain_dir=brain_dir).workspace_root)
                blank_ws_server = MCPAppServer(brain_dir=brain_dir, workspace_root="   ")
                self.assertIsNone(blank_ws_server.workspace_root)
                blank_ws_tools = blank_ws_server.handle_message({"jsonrpc": "2.0", "id": 15, "method": "tools/list"})
                assert blank_ws_tools is not None
                self.assertEqual({t["name"] for t in blank_ws_tools["result"]["tools"]}, _ALL_FLEET_TOOLS)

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

            # 1. stable + explicit disable gates HUD (fleet_* remains independent); workspace override re-enables
            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)
                set_feature_flag(HUD_FEATURE_FLAG, False, scope="global")
                self.assertEqual(
                    {t["name"] for t in server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]},  # type: ignore[index]
                    _ALL_FLEET_TOOLS,
                )

                set_feature_flag(HUD_FEATURE_FLAG, True, scope="global")
                tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
                self.assertEqual(set(tools.keys()), _ALL_MCP_TOOLS)
                entrypoints = tools["open_trajectory_hud"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
                self.assertEqual({ep["type"] for ep in entrypoints}, {"aux_pane", "global"})

                res_list = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
                assert res_list is not None
                self.assertEqual(len(res_list["result"]["resources"]), 2)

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

                # Workspace override beats global False
                set_feature_flag(HUD_FEATURE_FLAG, False, scope="global")
                set_feature_flag(HUD_FEATURE_FLAG, True, scope="workspace", workspace_root=ws_dir)
                ws_tools = server.handle_message({"jsonrpc": "2.0", "id": 60, "method": "tools/list"})
                assert ws_tools is not None
                self.assertEqual(len(ws_tools["result"]["tools"]), 25)
                blank_ws_srv = MCPAppServer(brain_dir=brain_dir, workspace_root="")
                self.assertIsNone(blank_ws_srv.workspace_root)
                self.assertEqual(
                    {t["name"] for t in blank_ws_srv.handle_message({"jsonrpc": "2.0", "id": 61, "method": "tools/list"})["result"]["tools"]},  # type: ignore[index]
                    _ALL_FLEET_TOOLS,
                )
                set_feature_flag(HUD_FEATURE_FLAG, None, scope="workspace", workspace_root=ws_dir)
                set_feature_flag(HUD_FEATURE_FLAG, None, scope="global")
                self.assertEqual(
                    len(server.handle_message({"jsonrpc": "2.0", "id": 62, "method": "tools/list"})["result"]["tools"]),  # type: ignore[index]
                    25,
                )

            # 2. non-UTF-8 dev_html_path reports HUD asset load failure, not flag config error
            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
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

            # 3. rc enables 25 tools (16 Regent + 9 Fleet); dev adds app_regent_control (26 total)
            for chan_idx, chan_name in enumerate(("rc", "dev"), start=9):
                with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": chan_name}):
                    server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)
                    chan_tools = server.handle_message({"jsonrpc": "2.0", "id": chan_idx * 10 + 1, "method": "tools/list"})
                    assert chan_tools is not None
                    expected_count = 26 if chan_name == "dev" else 25
                    self.assertEqual(len(chan_tools["result"]["tools"]), expected_count)
                    chan_res = server.handle_message({"jsonrpc": "2.0", "id": chan_idx * 10 + 2, "method": "resources/list"})
                    assert chan_res is not None
                    self.assertEqual(len(chan_res["result"]["resources"]), 2)

            # 4. rc channel + explicit opt-out AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP=0 disables HUD (fleet_* stays on unless also disabled)
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {"AGYIS_RELEASE_CHANNEL": "rc", "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "0"},
            ):
                server = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir)
                self.assertEqual(
                    {t["name"] for t in server.handle_message({"jsonrpc": "2.0", "id": 12, "method": "tools/list"})["result"]["tools"]},  # type: ignore[index]
                    _ALL_FLEET_TOOLS,
                )
                self.assertEqual(
                    server.handle_message({"jsonrpc": "2.0", "id": 13, "method": "resources/list"})["result"]["resources"],  # type: ignore[index]
                    [],
                )

    def test_non_ui_client_filtering_regent_tools_and_size_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws_dir, state_dir = tmp_path / "ws", tmp_path / "state"
            ws_dir.mkdir()
            state_dir.mkdir()
            brain_dir = _write_sample_brain(tmp_path, "convo-ui-0001", step_count=3)
            rekb = ws_dir / "map.rekb"
            rekb.write_text(json.dumps({"symbols": [{"va": "0x140042a10", "symbol_name": "main_fn"}]}), encoding="utf-8")
            bad_json = ws_dir / "map.json"
            bad_json.write_text("{}", encoding="utf-8")

            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                # Non-UI client (agy CLI) omits io.modelcontextprotocol/ui
                cli_srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)
                cli_srv.handle_message({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
                })
                cli_tools = cli_srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert cli_tools is not None
                names = {t["name"] for t in cli_tools["result"]["tools"]}
                self.assertEqual(
                    names,
                    {
                        "open_trajectory_hud",
                        "show_mcp_savings_card",
                        "show_obligation_card",
                        "show_fleet_card",
                        "get_watchtower_state",
                        "run_watchtower_brief",
                        *_ALL_FLEET_TOOLS,
                    },
                )
                for tool in cli_tools["result"]["tools"]:
                    self.assertNotIn("_meta", tool)
                self.assertEqual(
                    cli_srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})["result"]["resources"],  # type: ignore[index]
                    [],
                )
                blocked = cli_srv.handle_message({
                    "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "app_load_re_overlay", "arguments": {}},
                })
                assert blocked is not None
                self.assertTrue(blocked["result"]["isError"])

                # UI-capable client calls all Regent tools
                ui_srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=state_dir)
                ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
                })
                mut = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "app_re_overlay_mutate", "arguments": {"action": "upsert_annotation", "va": "0x140042a10", "symbol_name": "pkt_hdr", "summary": "Header"}},
                })
                assert mut is not None
                self.assertTrue(mut["result"]["structuredContent"]["ok"])

                re_res = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "app_load_re_overlay", "arguments": {"query": "pkt"}},
                })
                assert re_res is not None
                self.assertEqual(re_res["result"]["structuredContent"]["counts"]["annotations"], 1)

                art_ok = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "view_re_artifact", "arguments": {"uri": f"file://{rekb}"}},
                })
                assert art_ok is not None
                self.assertEqual(art_ok["result"]["structuredContent"]["active_tab"], "re_artifact")

                art_host = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 41, "method": "tools/call",
                    "params": {
                        "name": "view_re_artifact",
                        "arguments": {
                            "file": {
                                "name": "firmware.rekb",
                                "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/firmware.rekb",
                            }
                        },
                    },
                })
                assert art_host is not None
                self.assertFalse(art_host["result"].get("isError", False))
                sc_host = art_host["result"]["structuredContent"]
                self.assertEqual(sc_host["active_tab"], "re_artifact")
                self.assertEqual(sc_host["artifact_source"], "host_resource")
                self.assertEqual(sc_host["format"], "rekb")
                self.assertEqual(sc_host["file"]["resourceUri"], "antigravity-file://11111111-2222-3333-4444-555555555555/firmware.rekb")

                art_host_bad = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 42, "method": "tools/call",
                    "params": {
                        "name": "view_re_artifact",
                        "arguments": {
                            "file": {
                                "name": "secrets.json",
                                "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/secrets.json",
                            }
                        },
                    },
                })
                assert art_host_bad is not None
                self.assertTrue(art_host_bad["result"]["isError"])

                # Valid query/fragment URIs and extra file descriptor keys are accepted
                art_host_qf = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 43, "method": "tools/call",
                    "params": {
                        "name": "view_re_artifact",
                        "arguments": {
                            "file": {
                                "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/symbols.ghidramap?v=2#sec",
                                "mimeType": "text/plain",
                            }
                        },
                    },
                })
                assert art_host_qf is not None
                self.assertFalse(art_host_qf["result"].get("isError", False))
                sc_qf = art_host_qf["result"]["structuredContent"]
                self.assertEqual(sc_qf["format"], "ghidramap")
                self.assertEqual(sc_qf["file"]["name"], "symbols.ghidramap")

                # Spoofed pairs, mismatched extensions, query/fragment tricks, and empty paths rejected
                spoof_cases = [
                    {"name": "decoy.rekb", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/secrets.json"},
                    {"name": "decoy.rekb", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/secrets.json?ext=.rekb#.rekb"},
                    {"name": "decoy.ghidramap", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/firmware.rekb"},
                    {"name": "decoy.json", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/firmware.rekb"},
                    {"name": "firmware.rekb", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555/"},
                    {"name": "firmware.rekb", "resourceUri": "antigravity-file://11111111-2222-3333-4444-555555555555"},
                    {"name": "firmware.rekb", "resourceUri": "antigravity-file://"},
                ]
                for idx_sp, bad_file in enumerate(spoof_cases, start=44):
                    sp_resp = ui_srv.handle_message({
                        "jsonrpc": "2.0", "id": idx_sp, "method": "tools/call",
                        "params": {"name": "view_re_artifact", "arguments": {"file": bad_file}},
                    })
                    assert sp_resp is not None
                    self.assertTrue(sp_resp["result"].get("isError"), f"Expected rejection for {bad_file!r}")

                art_bad = ui_srv.handle_message({
                    "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "view_re_artifact", "arguments": {"path": str(bad_json)}},
                })
                assert art_bad is not None
                self.assertTrue(art_bad["result"]["isError"])

                for idx, tool_name, t_args in (
                    (6, "show_mcp_savings_card", {}),
                    (7, "show_obligation_card", {}),
                    (8, "app_load_mcp_telemetry", {}),
                    (9, "app_load_observatory", {"section": "fleet"}),
                    (10, "app_load_observatory", {"section": "obligations"}),
                    (11, "app_load_observatory", {"section": "policy"}),
                    (12, "app_save_cockpit_prefs", {"active_tab": "re"}),
                ):
                    r = ui_srv.handle_message({
                        "jsonrpc": "2.0", "id": idx, "method": "tools/call",
                        "params": {"name": tool_name, "arguments": t_args},
                    })
                    assert r is not None
                    self.assertNotIn("isError", r["result"], tool_name)

            # <950 KiB result budget guard trims oversized payloads deterministically
            huge_payload = {"steps": [{"text": "x" * 10000} for _ in range(150)]}
            trimmed = _enforce_result_budget(huge_payload)
            self.assertTrue(trimmed.get("truncated"))
            self.assertLess(len(json.dumps(trimmed).encode("utf-8")), MAX_TOOL_RESULT_BYTES)

    def test_get_watchtower_state_tool_contract_and_size_cap(self) -> None:
        from harness.watchtower.engine import SCHEMA_VERSION, WatchtowerEngine

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir, state_dir = root / "ws", root / "state"
            ws_dir.mkdir()
            state_dir.mkdir()
            brain_dir = _write_sample_brain(root, "convo-wt-0001", step_count=3)
            engine = WatchtowerEngine(
                brain_dir=brain_dir,
                state_dir=state_dir,
                telemetry_db=root / "missing_telemetry.db",
                opencode_db=root / "missing_opencode.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )
            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                tools_resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}
                wt_tool = tools["get_watchtower_state"]
                self.assertTrue(wt_tool["annotations"]["readOnlyHint"])
                self.assertFalse(wt_tool["annotations"]["destructiveHint"])
                self.assertTrue(wt_tool["annotations"]["idempotentHint"])
                self.assertFalse(wt_tool["annotations"]["openWorldHint"])
                self.assertEqual(wt_tool["_meta"], {"ui": {"visibility": ["model", "app"]}})

                call_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_watchtower_state", "arguments": {"refresh": True}},
                })
                assert call_resp is not None
                self.assertNotIn("isError", call_resp["result"])
                sc = call_resp["result"]["structuredContent"]
                txt_summary = call_resp["result"]["content"][0]["text"]
                self.assertIn(f"({sc['counts']['p0']} P0, {sc['counts']['p1']} P1,", txt_summary)
                self.assertNotIn("P0 Blockers:", txt_summary)
                self.assertIn("24h:", txt_summary)
                self.assertEqual(sc["schema_version"], SCHEMA_VERSION)
                self.assertIn("counts", sc)
                self.assertIn("live", sc)
                self.assertLess(len(json.dumps(call_resp["result"]).encode("utf-8")), MAX_TOOL_RESULT_BYTES)

                # Oversized synthetic state must still serialize strictly under 950 KiB
                large_items = [
                    {
                        "id": f"thread:big-{idx}",
                        "kind": "thread",
                        "tier": "p1",
                        "badge": "P1 · ACTIVE",
                        "title": f"Item {idx}",
                        "sub": "x" * 20000,
                        "age_s": idx,
                        "age": f"{idx}s",
                        "remediation": {"task": "y" * 25000, "summary": "z" * 10000},
                    }
                    for idx in range(40)
                ]
                engine._cached_state["items"] = large_items
                big_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "get_watchtower_state", "arguments": {"refresh": False}},
                })
                assert big_resp is not None
                self.assertNotIn("isError", big_resp["result"])
                encoded = json.dumps(big_resp["result"]).encode("utf-8")
                self.assertLess(len(encoded), MAX_TOOL_RESULT_BYTES)
                self.assertEqual(big_resp["result"]["structuredContent"]["schema_version"], SCHEMA_VERSION)

            # Disabled watchtower_v2 feature flag blocks get_watchtower_state, app_watchtower_autoheal, run_watchtower_brief
            with _IsolatedMCPFeatureEnv(
                state_dir,
                {"AGYIS_RELEASE_CHANNEL": "stable", "AGYIS_FEATURE_WATCHTOWER_V2": "0"},
            ):
                gated_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                for req_id, tname, targs in (
                    (4, "get_watchtower_state", {}),
                    (5, "app_watchtower_autoheal", {"action": "dry_run"}),
                    (6, "run_watchtower_brief", {"backend": "heuristic"}),
                ):
                    gated = gated_srv.handle_message({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": "tools/call",
                        "params": {"name": tname, "arguments": targs},
                    })
                    assert gated is not None
                    self.assertTrue(gated["result"]["isError"], tname)

    def test_watchtower_autoheal_and_run_brief_mcp_tools(self) -> None:
        from harness.watchtower.engine import WatchtowerEngine

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir, state_dir = root / "ws", root / "state"
            ws_dir.mkdir()
            state_dir.mkdir()
            brain_dir = _write_sample_brain(root, "convo-wt-0002", step_count=2)
            engine = WatchtowerEngine(
                brain_dir=brain_dir,
                state_dir=state_dir,
                telemetry_db=root / "missing_telemetry.db",
                opencode_db=root / "missing_opencode.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )
            # Prime state and inject one eligible health P0 + one ineligible repo P0
            engine.get_state(force_slow=True)
            eligible_item = {
                "id": "health:telemetry_db_stall",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALTH",
                "title": "agyis telemetry.db ingestion stalled",
                "sub": "Last session row 3h behind latest transcript",
                "age_s": 10800,
                "age": "3h",
                "remediation": {
                    "eligible": True,
                    "target_project": "agyis-harness",
                    "role": "investigator",
                    "title": "Auto-Heal: telemetry stall",
                    "summary": "telemetry lag",
                    "task": "Inspect agyis-sync.service",
                },
            }
            repo_item = {
                "id": "repo:~/Dev/dirty",
                "kind": "repo",
                "tier": "p0",
                "badge": "P0 · STALE WIP",
                "title": "~/Dev/dirty",
                "sub": "main@1234 · 3 dirty",
                "age_s": 4000,
                "age": "1h",
            }
            engine._all_items = [eligible_item, repo_item]
            engine._cached_state["items"] = [eligible_item, repo_item]
            engine._cached_state["counts"] = {"p0": 2, "p1": 0, "p2": 0, "retired": 0, "priority": 2}

            def _fake_handoff(**kwargs: Any) -> dict:
                dry = bool(kwargs.get("dry_run"))
                return {
                    "success": True,
                    "status": "dry_run" if dry else "dispatched",
                    "blocked": False,
                    "sandbox_blocked": False,
                    "dry_run": dry,
                    "conversation_id": None if dry else "aaaa1111-2222-3333-4444-555566667777",
                    "hop": 1,
                    "max_hops": 2,
                    "target": {"status": "resolved", "name": "agyis-harness"},
                    "redaction": {"dirtyroom_detected": False, "has_blocked_refs": False, "blocked_categories": []},
                }

            with _IsolatedMCPFeatureEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
                })

                # Verify get_watchtower_state text summary reports non-zero P0/P1 counts and isolates P0 Blockers
                wt_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "get_watchtower_state", "arguments": {"refresh": False}},
                })
                assert wt_resp is not None
                wt_txt = wt_resp["result"]["content"][0]["text"]
                self.assertIn("(2 P0, 0 P1,", wt_txt)
                self.assertIn("P0 Blockers:", wt_txt)
                self.assertIn("[AUTO-HEAL]", wt_txt)

                # 1. Policy updates: arm, pause, resume, disarm
                for req_id, act, exp_armed, exp_paused in (
                    (10, "arm", True, False),
                    (11, "pause", True, True),
                    (12, "resume", True, False),
                    (13, "disarm", False, False),
                ):
                    resp = srv.handle_message({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": "tools/call",
                        "params": {"name": "app_watchtower_autoheal", "arguments": {"action": act}},
                    })
                    assert resp is not None
                    self.assertNotIn("isError", resp["result"])
                    sc = resp["result"]["structuredContent"]
                    self.assertTrue(sc["ok"])
                    self.assertEqual(sc["policy"]["armed"], exp_armed)
                    self.assertEqual(sc["policy"]["paused"], exp_paused)
                    self.assertIn("watchtower", sc)

                # 2. Scoped dry_run and send on eligible health P0
                with patch("harness.crosstalk.autoheal.handoff_conversation", side_effect=_fake_handoff):
                    dry_resp = srv.handle_message({
                        "jsonrpc": "2.0",
                        "id": 20,
                        "method": "tools/call",
                        "params": {
                            "name": "app_watchtower_autoheal",
                            "arguments": {"action": "dry_run", "item_id": "health:telemetry_db_stall"},
                        },
                    })
                    assert dry_resp is not None
                    self.assertNotIn("isError", dry_resp["result"])
                    dry_sc = dry_resp["result"]["structuredContent"]
                    self.assertEqual(dry_sc["report"]["results"][0]["action"], "DRY_RUN_OK")

                    send_resp = srv.handle_message({
                        "jsonrpc": "2.0",
                        "id": 21,
                        "method": "tools/call",
                        "params": {
                            "name": "app_watchtower_autoheal",
                            "arguments": {"action": "send", "item_id": "health:telemetry_db_stall"},
                        },
                    })
                    assert send_resp is not None
                    self.assertNotIn("isError", send_resp["result"])
                    send_sc = send_resp["result"]["structuredContent"]
                    self.assertEqual(send_sc["report"]["results"][0]["action"], "DISPATCHED")
                    # Refreshed watchtower state reflects HEALING badge from dispatch_ledger.json
                    wt_items = {it["id"]: it for it in send_sc["watchtower"]["items"]}
                    self.assertEqual(wt_items["health:telemetry_db_stall"]["badge"], "P0 · HEALING")

                # 3. Allowlist rejection on ineligible repo P0 returns isError=True
                rej_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 22,
                    "method": "tools/call",
                    "params": {
                        "name": "app_watchtower_autoheal",
                        "arguments": {"action": "send", "item_id": "repo:~/Dev/dirty"},
                    },
                })
                assert rej_resp is not None
                self.assertTrue(rej_resp["result"]["isError"])
                self.assertIn("not eligible", rej_resp["result"]["content"][0]["text"])

                # 4. run_watchtower_brief persists macro_verdict.json and returns bounded payload
                brief_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 30,
                    "method": "tools/call",
                    "params": {"name": "run_watchtower_brief", "arguments": {"refresh": False, "backend": "heuristic"}},
                })
                assert brief_resp is not None
                self.assertNotIn("isError", brief_resp["result"])
                self.assertLess(len(json.dumps(brief_resp["result"]).encode("utf-8")), MAX_TOOL_RESULT_BYTES)
                brief_sc = brief_resp["result"]["structuredContent"]
                self.assertTrue(brief_sc["ok"])
                self.assertEqual(brief_sc["brief"]["backend"], "heuristic")
                self.assertEqual(brief_sc["brief"]["tick"], 1)
                self.assertEqual(brief_sc["brief"]["cost_usd"], 0.0)
                self.assertEqual(brief_sc["watchtower"]["macro"]["tick"], 1)
                self.assertTrue((state_dir / "macro_verdict.json").is_file())

                # 5. Injected watchtower_engine._state_dir takes precedence over server.state_dir
                alt_srv_state = root / "other_server_state"
                alt_srv_state.mkdir()
                split_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=alt_srv_state,
                    watchtower_engine=engine,
                )
                split_srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
                })
                split_brief = split_srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 31,
                    "method": "tools/call",
                    "params": {"name": "run_watchtower_brief", "arguments": {"backend": "heuristic"}},
                })
                assert split_brief is not None
                self.assertEqual(split_brief["result"]["structuredContent"]["brief"]["tick"], 2)
                self.assertEqual(split_brief["result"]["structuredContent"]["watchtower"]["macro"]["tick"], 2)
                self.assertFalse((alt_srv_state / "macro_verdict.json").exists())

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
            if os.name != "nt":
                mode = stat.S_IMODE(os.stat(canonical_mcp).st_mode)
                self.assertEqual(mode, 0o600)

            sync_surfaces_impl([surface_dir], cfg_dir, dry_run=False)
            self.assertTrue((surface_dir / "mcp_config.json").is_file())
            if os.name != "nt":
                self.assertTrue((surface_dir / "mcp_config.json").is_symlink())

                # Tighten existing 0o644 mcp_config.json back to 0o600
                os.chmod(canonical_mcp, 0o644)
                self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o644)
                sync_surfaces_impl([surface_dir], cfg_dir, dry_run=False)
                self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o600)

            # copy_distributable_tree replaces existing symlink at target/mcp_config.json
            copy_dst = tmp_path / "copy_replace_target"
            copy_dst.mkdir(parents=True, exist_ok=True)
            symlink_or_skip(self, copy_dst / "mcp_config.json", tmp_path / "dangling_target.json")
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
        self.assertIn('data-agyis-version="__AGYIS_VERSION__"', html)
        self.assertIn("appInfo: { name: \"agyis-hud\", version: APP_VERSION }", html)
        self.assertNotIn("2.1.0", html)
        self.assertIn("MAX_IN_FLIGHT = 4", html)
        self.assertIn("MAX_QUEUE_SIZE = 16", html)
        self.assertNotIn("2.0.0-rc1", html)
        self.assertIn("REQUEST_TTL_MS", html)
        self.assertIn("evictExpiredRequests", html)

        # Verify MCPAppServer.resources/read injects live harness.__version__
        with tempfile.TemporaryDirectory() as vtmp:
            vpath = Path(vtmp)
            with _IsolatedMCPFeatureEnv(vpath / "state", {"AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1"}):
                vsrv = MCPAppServer(brain_dir=vpath, workspace_root=vpath)
                vread = vsrv.handle_message({"jsonrpc": "2.0", "id": 99, "method": "resources/read", "params": {"uri": HUD_RESOURCE_URI}})
                assert vread is not None
                served_html = vread["result"]["contents"][0]["text"]
                self.assertIn(f'data-agyis-version="{harness.__version__}"', served_html)
                self.assertNotIn("__AGYIS_VERSION__", served_html)

        script_match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        self.assertIsNotNone(script_match)
        node_bin = require_node()

        harness_js = r"""
const posted = [];
const listeners = {};
const elements = {};
const appliedVars = {};
function makeEl(id) {
  return {
    id, textContent: "", innerHTML: "", value: "", className: "", dataset: {},
    style: { setProperty(k, v) { appliedVars[k] = v; } },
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
  if (!initMsg || initMsg.params.appInfo.version !== "2.2") {
    throw new Error("Bad appInfo version: " + JSON.stringify(initMsg));
  }
  if (initMsg.params.protocolVersion !== "2026-01-26") {
    throw new Error("Bad SEP-1865 protocolVersion: " + JSON.stringify(initMsg.params));
  }
  if (!initMsg.params.appCapabilities || typeof initMsg.params.appCapabilities !== "object" || ("capabilities" in initMsg.params)) {
    throw new Error("Bad SEP-1865 appCapabilities: " + JSON.stringify(initMsg.params));
  }
  onMsg({ data: { jsonrpc: "2.0", id: 555, method: "ping" } });
  const pingReply = posted.find((m) => m.id === 555);
  if (!pingReply || !pingReply.result || Object.keys(pingReply.result).length !== 0) {
    throw new Error("Expected {} ping reply: " + JSON.stringify(pingReply));
  }
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: {
    hostCapabilities: {},
    hostContext: { theme: "dark", styles: { variables: { "--color-ring-primary": "#dc143c" } } }
  } } });
  await Promise.resolve();
  if (global.document.documentElement.dataset.theme !== "dark" || appliedVars["--color-ring-primary"] !== "#dc143c") {
    throw new Error("Failed to apply nested result.hostContext");
  }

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

  // Flood calls without host replies: at most 4 in flight (rest queued <=16), then TTL eviction drains queue
  const selectEl = elements["convo-select"];
  const onChange = listeners["el:convo-select:change"][0];
  const base = posted.length;
  for (let i = 0; i < 40; i++) {
    selectEl.value = "cid-" + i;
    onChange();
  }
  const inFlightPosted = posted.length - base;
  if (inFlightPosted > 4) {
    throw new Error("Expected <=4 in-flight calls, got " + inFlightPosted);
  }
  nowMs += 31000;
  selectEl.value = "cid-after-ttl";
  onChange();
  if (posted.length <= base + inFlightPosted) {
    throw new Error("Expected TTL eviction to drain queued calls after 30s");
  }
  console.log("HUD_RUNTIME_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin, "-"], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("HUD_RUNTIME_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
