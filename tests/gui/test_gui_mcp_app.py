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
import unittest
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands.gui import cmd_gui
from harness.delivery.constants import DISTRIBUTABLE_ITEMS, DeliveryMode
from harness.delivery.copy_install import copy_distributable_tree
from harness.delivery.installer import PluginInstaller
from harness.delivery.surfaces import sync_surfaces_impl
from harness.gui.mcp_app import (
    HUD_MIME_TYPE,
    HUD_RESOURCE_URI,
    MAX_TOOL_RESULT_BYTES,
    MCPAppServer,
)
from harness.gui.server import _ALLOWED_PLAYBACK_ASSETS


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
            server = MCPAppServer(brain_dir=Path(tmp))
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
            custom_html = Path(tmp) / "custom_hud.html"
            custom_html.write_text("<html><body>dev-override</body></html>", encoding="utf-8")
            server = MCPAppServer(brain_dir=Path(tmp), dev_html_path=custom_html)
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
            brain_dir = _write_sample_brain(Path(tmp), "convo-alpha-1111", step_count=7)
            server = MCPAppServer(brain_dir=brain_dir)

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


if __name__ == "__main__":
    unittest.main()
