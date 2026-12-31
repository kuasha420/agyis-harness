# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for read-only vs mutating MCP anti-loop observation budgets."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness.hooks.anti_loop_hook import (
    MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS,
    OBSERVATION_CYCLE_MIN_REPEATS,
    _is_mcp_readonly_observation,
    check_anti_loop,
)


class TestMcpReadonlyAntiLoop(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_readonly_mcp_classifier_allows_canonical_observations(self) -> None:
        readonly_subtools = (
            "fleet_status",
            "fleet_read",
            "get_watchtower_state",
            "get_issue",
            "list_pages",
            "inspect_dom",
            "read_query",
            "search_code",
            "query_db",
            "query-docs",
            "resolve-library-id",
            "check_health",
            "health_report",
            "verify_state",
        )
        for sub in readonly_subtools:
            with self.subTest(call_mcp_tool=sub):
                self.assertTrue(
                    _is_mcp_readonly_observation("call_mcp_tool", {"ServerName": "agyis", "ToolName": sub})
                )

        readonly_direct = (
            "mcp_agyis-harness_fleet_status",
            "mcp_agyis_harness_fleet_read",
            "mcp_fleet_status",
            "mcp_fleet_read",
            "mcp_context7_query-docs",
            "mcp_context7_resolve-library-id",
            "mcp_google_workspace_search_gmail_messages",
            "mcp_cua-driver_verify_state",
        )
        for direct in readonly_direct:
            with self.subTest(direct=direct):
                self.assertTrue(_is_mcp_readonly_observation(direct, {}))

    def test_mutating_and_compound_prefixed_mcp_tools_rejected(self) -> None:
        mutating_subtools = (
            "fleet_add",
            "fleet_kill",
            "fleet_post",
            "fleet_land",
            "fleet_plan",
            "fleet_init_session",
            "click",
            "type_text",
            "write_file",
            "delete_file",
            "create_issue",
            "edit_file",
            # Compound read-only-prefixed mutating subtools (auditor #478 regression suite)
            "get_and_delete",
            "get_delete_all",
            "get_or_create_item",
            "search_and_replace",
            "list_and_remove",
            "read_and_write",
            "query-delete",
            "check_and_apply",
            "inspect_and_patch",
            "get_and_destroy",
            "list_and_wipe",
            "read_and_truncate",
            "check_and_unlink",
            "inspect_and_terminate",
            "query_and_abort",
            "get_bash_exec",
            "check_sudo_run",
            "get_shell_output",
            "",
            "get_",
        )
        for sub in mutating_subtools:
            with self.subTest(call_mcp_tool=sub):
                args = {"ServerName": "agyis", "ToolName": sub} if sub else {}
                self.assertFalse(_is_mcp_readonly_observation("call_mcp_tool", args))

        mutating_direct = (
            "mcp_agyis_fleet_add",
            "mcp_cua-driver_click",
            "mcp_read_server_delete_file",
            "mcp_fs_write_get_config",
            "mcp_foo_get_and_delete",
            "mcp_foo_get_write_file",
            "mcp_foo_inspect_and_patch",
            "mcp_foo_adb_shell_get_prop",
            "mcp_foo_adb-shell_get_prop",
            "mcp_adb_shell_get_prop",
            "mcp_foo_bar_destroy_get_x",
            "mcp_foo_bar-destroy_get_x",
            "mcp_srv_bash_get_status",
            "mcp_srv_sudo_read_file",
        )
        for direct in mutating_direct:
            with self.subTest(direct=direct):
                self.assertFalse(_is_mcp_readonly_observation(direct, {}))

    def test_consecutive_identical_readonly_mcp_blocked_at_3(self) -> None:
        ro_args = {"ServerName": "agyis", "ToolName": "fleet_status", "Arguments": {}}
        for _ in range(3):
            res = check_anti_loop("call_mcp_tool", ro_args, conv_id="mcp-consec", state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")
        denied = check_anti_loop("call_mcp_tool", ro_args, conv_id="mcp-consec", state_dir=self.state_dir)
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("identical consecutive executions", denied["reason"])

    def test_readonly_mcp_window_10_vs_mutating_and_compound_window_4(self) -> None:
        ro_status = {"ServerName": "agyis", "ToolName": "fleet_status", "Arguments": {}}
        for idx, (tool_name, tool_args) in enumerate((
            ("call_mcp_tool", ro_status),
            ("mcp_agyis_fleet_read", {"since": 1}),
        )):
            cid = f"mcp-ro-win-{idx}"
            for i in range(MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS):
                res = check_anti_loop(tool_name, tool_args, conv_id=cid, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow", f"{tool_name} call {i + 1}: {res}")
                if i % 3 == 2:
                    check_anti_loop(
                        "run_command", {"CommandLine": f"echo step-{i}"}, conv_id=cid, state_dir=self.state_dir
                    )
            denied = check_anti_loop(tool_name, tool_args, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(denied["decision"], "deny")
            self.assertIn(f"threshold is {MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS}", denied["reason"])

        mutating_calls = (
            ("call_mcp_tool", {"ServerName": "agyis", "ToolName": "fleet_add"}),
            ("call_mcp_tool", {"ServerName": "agyis", "ToolName": "fleet_kill"}),
            ("call_mcp_tool", {"ServerName": "agyis", "ToolName": "fleet_post"}),
            ("call_mcp_tool", {"ServerName": "agyis", "ToolName": "fleet_land"}),
            ("call_mcp_tool", {"ServerName": "cua-driver", "ToolName": "click"}),
            ("call_mcp_tool", {"ServerName": "fs", "ToolName": "write_file"}),
            ("call_mcp_tool", {"ServerName": "fs", "ToolName": "delete_file"}),
            ("call_mcp_tool", {"ServerName": "foo", "ToolName": "get_delete_all"}),
            ("call_mcp_tool", {"ServerName": "foo", "ToolName": "search_and_replace"}),
            ("call_mcp_tool", {"ServerName": "foo", "ToolName": "read_and_write"}),
            ("mcp_foo_get_and_delete", {}),
            ("mcp_foo_adb_shell_get_prop", {}),
            ("mcp_foo_bar_destroy_get_x", {}),
        )
        for idx, (tool_name, tool_args) in enumerate(mutating_calls):
            with self.subTest(mutating=tool_name, args=tool_args):
                cid = f"mcp-mut-win-{idx}"
                for i in range(3):
                    self.assertEqual(
                        check_anti_loop(tool_name, tool_args, conv_id=cid, state_dir=self.state_dir)["decision"],
                        "allow",
                    )
                    check_anti_loop(
                        "run_command", {"CommandLine": f"echo u-{i}"}, conv_id=cid, state_dir=self.state_dir
                    )
                denied = check_anti_loop(tool_name, tool_args, conv_id=cid, state_dir=self.state_dir)
                self.assertEqual(denied["decision"], "deny")
                self.assertIn("threshold is 4", denied["reason"])

    def test_readonly_mcp_cycle_4_vs_mutating_and_compound_cycle_2(self) -> None:
        ro_status = {"ServerName": "agyis", "ToolName": "fleet_status"}
        ro_read = {"ServerName": "agyis", "ToolName": "fleet_read", "Arguments": {"since": 1}}
        for _ in range(OBSERVATION_CYCLE_MIN_REPEATS - 1):
            self.assertEqual(
                check_anti_loop("call_mcp_tool", ro_status, conv_id="mcp-ro-cyc", state_dir=self.state_dir)["decision"],
                "allow",
            )
            self.assertEqual(
                check_anti_loop("call_mcp_tool", ro_read, conv_id="mcp-ro-cyc", state_dir=self.state_dir)["decision"],
                "allow",
            )
        self.assertEqual(
            check_anti_loop("call_mcp_tool", ro_status, conv_id="mcp-ro-cyc", state_dir=self.state_dir)["decision"],
            "allow",
        )
        ro_cyc_deny = check_anti_loop("call_mcp_tool", ro_read, conv_id="mcp-ro-cyc", state_dir=self.state_dir)
        self.assertEqual(ro_cyc_deny["decision"], "deny")
        self.assertIn(f"repeating >= {OBSERVATION_CYCLE_MIN_REPEATS} consecutive cycles", ro_cyc_deny["reason"])

        for idx, mut_args in enumerate((
            {"ServerName": "agyis", "ToolName": "fleet_post", "Arguments": {"text": "hi"}},
            {"ServerName": "foo", "ToolName": "get_and_delete", "Arguments": {"id": 1}},
        )):
            with self.subTest(mut_cycle=mut_args["ToolName"]):
                cid = f"mcp-mut-cyc-{idx}"
                for args in (mut_args, ro_read, mut_args):
                    self.assertEqual(
                        check_anti_loop("call_mcp_tool", args, conv_id=cid, state_dir=self.state_dir)["decision"],
                        "allow",
                    )
                mut_cyc_deny = check_anti_loop("call_mcp_tool", ro_read, conv_id=cid, state_dir=self.state_dir)
                self.assertEqual(mut_cyc_deny["decision"], "deny")
                self.assertIn("repeating >= 2 consecutive cycles", mut_cyc_deny["reason"])


if __name__ == "__main__":
    unittest.main()
