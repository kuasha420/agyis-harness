# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Surface 4B snake_case Remote Agent wire_compat adapter (v2.2 D11)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks import composite_dispatch as cd
from harness.hooks.wire_compat import (
    REMOTE_AGENT_TOOL_ALIASES,
    is_remote_agent_4b_payload,
    normalize_hook_payload,
    normalize_tool_name,
)


class TestWireCompatSurface4B(unittest.TestCase):
    def test_normalize_tool_name_aliases_and_passthrough(self) -> None:
        expected = {
            "code_execution": "run_command",
            "view_file": "read_file",
            "write_to_file": "write_file",
            "replace_file_content": "edit_file",
            "list_dir": "list_dir",
            "delete_file": "delete_file",
        }
        self.assertEqual(REMOTE_AGENT_TOOL_ALIASES, expected)
        for src, dst in expected.items():
            self.assertEqual(normalize_tool_name(src), dst)
            self.assertEqual(normalize_tool_name(f"  {src.upper()} "), dst)

        for passthrough in ("run_command", "read_file", "edit_file", "invoke_subagent", "mcp_cua-driver_click"):
            self.assertEqual(normalize_tool_name(passthrough), passthrough)
        self.assertEqual(normalize_tool_name(""), "")
        self.assertEqual(normalize_tool_name(None), "")

    def test_normalize_surface_4b_snake_case_payloads(self) -> None:
        pre_4b = {
            "hook_event": "pre_tool_execution",
            "environment_id": "env_cloud_01",
            "tool_call": {"id": "tc_1", "name": "code_execution", "args": {"command": "git status"}},
            "step_idx": 4,
            "workspace_paths": ["/workspace/repo"],
        }
        self.assertTrue(is_remote_agent_4b_payload(pre_4b))
        norm_pre = normalize_hook_payload(pre_4b)
        self.assertEqual(norm_pre["hookEventName"], "PreToolUse")
        self.assertEqual(norm_pre["toolName"], "run_command")
        self.assertEqual(norm_pre["rawToolName"], "code_execution")
        self.assertEqual(norm_pre["toolCall"], {"id": "tc_1", "name": "run_command", "args": {"command": "git status"}})
        self.assertEqual(norm_pre["toolInput"], {"command": "git status"})
        self.assertEqual(norm_pre["conversationId"], "env_cloud_01")
        self.assertEqual(norm_pre["stepIdx"], 4)
        self.assertEqual(norm_pre["workspacePaths"], ["/workspace/repo"])

        post_4b = {
            "event": "post_tool_execution",
            "environment_id": "env_cloud_02",
            "tool_name": "replace_file_content",
            "tool_input": {"TargetFile": "/workspace/a.py", "TargetContent": "x = 1"},
            "tool_output": "Replaced 1 block",
            "exit_code": 0,
        }
        self.assertTrue(is_remote_agent_4b_payload(post_4b))
        norm_post = normalize_hook_payload(post_4b)
        self.assertEqual(norm_post["hookEventName"], "PostToolUse")
        self.assertEqual(norm_post["toolName"], "edit_file")
        self.assertEqual(norm_post["rawToolName"], "replace_file_content")
        self.assertEqual(norm_post["toolCall"]["name"], "edit_file")
        self.assertEqual(norm_post["toolInput"]["TargetFile"], "/workspace/a.py")
        self.assertEqual(norm_post["toolOutput"], "Replaced 1 block")
        self.assertEqual(norm_post["toolResponse"], "Replaced 1 block")
        self.assertEqual(norm_post["exitCode"], 0)
        self.assertEqual(norm_post["conversationId"], "env_cloud_02")

        # Remaining 4B container tools + hook_event_name + tool_call.input aliases
        for raw_tool, expected_tool in (
            ("view_file", "read_file"),
            ("write_to_file", "write_file"),
            ("list_dir", "list_dir"),
            ("delete_file", "delete_file"),
        ):
            norm = normalize_hook_payload({"tool_name": raw_tool, "tool_input": {"path": "x"}})
            self.assertEqual(norm["toolName"], expected_tool)
            self.assertEqual(norm["toolCall"]["name"], expected_tool)

        hook_ev_name_payload = {
            "hook_event_name": "pre_tool_execution",
            "environment_id": "env_cloud_03",
            "tool_call": {"name": "view_file", "input": {"Path": "/workspace/README.md"}},
        }
        self.assertTrue(is_remote_agent_4b_payload(hook_ev_name_payload))
        norm_ev = normalize_hook_payload(hook_ev_name_payload)
        self.assertEqual(norm_ev["hookEventName"], "PreToolUse")
        self.assertEqual(norm_ev["toolName"], "read_file")
        self.assertEqual(norm_ev["toolInput"], {"Path": "/workspace/README.md"})
        self.assertEqual(norm_ev["toolCall"]["args"], {"Path": "/workspace/README.md"})

    def test_normalize_standard_desktop_camelcase_and_invalid_inputs(self) -> None:
        desktop = {
            "hookEventName": "PostToolUse",
            "conversationId": "cid-desktop",
            "toolName": "edit_file",
            "toolInput": {"Path": "/repo/app.py", "Target": "a"},
            "toolResponse": {"output": "Made 1 replacement"},
        }
        self.assertFalse(is_remote_agent_4b_payload(desktop))
        norm = normalize_hook_payload(desktop)
        self.assertEqual(norm["hookEventName"], "PostToolUse")
        self.assertEqual(norm["toolName"], "edit_file")
        self.assertEqual(norm["toolCall"], {"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "a"}})
        self.assertEqual(norm["toolResponse"], {"output": "Made 1 replacement"})
        self.assertEqual(norm["conversationId"], "cid-desktop")

        # JSON string and bytes inputs + fail-open on garbage
        self.assertEqual(
            normalize_hook_payload(json.dumps({"hook_event": "pre_tool_execution", "tool_name": "view_file"}))["toolName"],
            "read_file",
        )
        self.assertEqual(
            normalize_hook_payload(b'{"tool_name": "code_execution"}')["toolName"],
            "run_command",
        )
        self.assertEqual(normalize_hook_payload("not-json"), {})
        self.assertEqual(normalize_hook_payload(None), {})

    def test_composite_dispatch_handles_surface_4b_payloads_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(root / "state")}, clear=False):
                # 1. Surface 4B pre_tool_execution code_execution -> command-safety adds PAGER=cat
                pre_4b = json.dumps({
                    "hook_event": "pre_tool_execution",
                    "environment_id": "env_dispatch_1",
                    "tool_call": {"name": "code_execution", "args": {"command": "git status"}},
                    "workspace_paths": [str(root)],
                })
                with patch("harness.hooks.command_safety_hook.sys.platform", "linux"):
                    pre_res = cd.run_pre_tool_use(pre_4b)
                self.assertEqual(pre_res.get("decision"), "allow")
                self.assertIn("PAGER=cat", pre_res.get("overwrite", {}).get("CommandLine", ""))

                # 2. Surface 4B post_tool_execution replace_file_content -> edit-guard catches broken .py
                bad_py = root / "broken_4b.py"
                bad_py.write_text("def broken(:\n", encoding="utf-8")
                post_4b = json.dumps({
                    "hook_event": "post_tool_execution",
                    "environment_id": "env_dispatch_1",
                    "tool_name": "replace_file_content",
                    "tool_input": {"TargetFile": str(bad_py)},
                    "tool_output": "Replaced 1 block",
                    "workspace_paths": [str(root)],
                })
                post_res = cd.run_post_tool_use(post_4b)
                self.assertIn("overwriteResult", post_res)
                self.assertIn("[AGYIS:SYNTAX_ERR ", post_res["overwriteResult"])


if __name__ == "__main__":
    unittest.main()
