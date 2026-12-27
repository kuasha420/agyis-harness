# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic precision regression tests for P1-4 anti_loop_hook false-positive fixes."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness.hooks.anti_loop_classifiers import (
    _extract_task_log_id,
    _format_tool_label,
    _is_task_log_inspection,
)
from harness.hooks.anti_loop_hook import (
    MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS,
    check_anti_loop,
)


class TestP1AntiLoopPrecision(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mcp_keying_and_diagnostics_expand_server_and_tool(self) -> None:
        # Distinct server/tool calls never collide even with identical Arguments
        cid = "mcp-distinct-key"
        for srv, tool in (
            ("agyis", "fleet_read"),
            ("sheets", "get_cells"),
            ("docs", "get_cells"),
            ("agyis", "fleet_status"),
        ):
            res = check_anti_loop(
                "call_mcp_tool",
                {"ServerName": srv, "ToolName": tool, "Arguments": {}},
                conv_id=cid,
                state_dir=self.state_dir,
            )
            self.assertEqual(res["decision"], "allow", f"{srv}:{tool} unexpectedly denied: {res}")

        # Case-insensitive key normalization matches on consecutive repeat and formats server:tool
        cid_rep = "mcp-diag-label"
        call_a = {"ServerName": "sheets", "ToolName": "get_cells", "Arguments": {"range": "A1:B2"}}
        call_b = {"server_name": "sheets", "tool_name": "get_cells", "Arguments": {"range": "A1:B2"}}
        self.assertEqual(check_anti_loop("call_mcp_tool", call_a, conv_id=cid_rep, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("call_mcp_tool", call_b, conv_id=cid_rep, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("call_mcp_tool", call_a, conv_id=cid_rep, state_dir=self.state_dir)["decision"], "allow")
        denied = check_anti_loop("call_mcp_tool", call_b, conv_id=cid_rep, state_dir=self.state_dir)
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("call_mcp_tool(sheets:get_cells)", denied["reason"])

        # Frequency budget for read-only get_cells is MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS (10)
        cid_freq = "mcp-get-cells-freq"
        for i in range(MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS):
            self.assertEqual(
                check_anti_loop("call_mcp_tool", call_a, conv_id=cid_freq, state_dir=self.state_dir)["decision"],
                "allow",
            )
            if i % 3 == 2:
                check_anti_loop("run_command", {"CommandLine": f"echo step-{i}"}, conv_id=cid_freq, state_dir=self.state_dir)
        freq_denied = check_anti_loop("call_mcp_tool", call_a, conv_id=cid_freq, state_dir=self.state_dir)
        self.assertEqual(freq_denied["decision"], "deny")
        self.assertIn("call_mcp_tool(sheets:get_cells)", freq_denied["reason"])
        self.assertIn(f"threshold is {MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS}", freq_denied["reason"])
        self.assertEqual(_format_tool_label("call_mcp_tool", call_a), "call_mcp_tool(sheets:get_cells)")

    def test_task_log_distinct_task_ids_allowed(self) -> None:
        cid = "task-log-distinct-ids"
        self.assertEqual(
            _extract_task_log_id({"name": "view_file", "args": {"AbsolutePath": "/brain/s/.system_generated/tasks/task-14.log"}}),
            "task-14",
        )
        self.assertEqual(
            _extract_task_log_id({"name": "manage_task", "args": {"Action": "status", "TaskId": "task-99"}}),
            "task-99",
        )
        for tid in ("task-14", "task-113", "task-204"):
            res = check_anti_loop(
                "read_file",
                {"Path": f"/home/u/.gemini/brain/s/.system_generated/tasks/{tid}.log"},
                conv_id=cid,
                state_dir=self.state_dir,
            )
            self.assertEqual(res["decision"], "allow", f"{tid} should be allowed: {res}")

    def test_task_log_targeted_grep_and_chained_work_allowed(self) -> None:
        cid = "task-log-targeted-grep"
        log_path = "/home/u/.gemini/brain/s/.system_generated/tasks/task-77.log"
        for pat in ("ERROR", "TIMEOUT", "AssertionError", "PASS"):
            cmd = f"grep -n '{pat}' {log_path}"
            self.assertFalse(_is_task_log_inspection({"name": "run_command", "args": {"CommandLine": cmd}}))
            res = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow", f"distinct grep '{pat}' should be allowed: {res}")

        # Chained non-log command (e.g. && git add) is exempt from polling denial
        chained = f"tail -n 20 {log_path} && git add harness/utils/state.py"
        self.assertFalse(_is_task_log_inspection({"name": "run_command", "args": {"CommandLine": chained}}))
        for i in range(3):
            res = check_anti_loop(
                "run_command",
                {"CommandLine": f"tail -n {10 + i} {log_path} && git add file_{i}.py"},
                conv_id="task-log-chained",
                state_dir=self.state_dir,
            )
            self.assertEqual(res["decision"], "allow")

        # Exact identical grep repeated 3 times is STILL denied by exact-repeat check
        cid_dup = "task-log-grep-dup"
        dup_cmd = f"grep -n 'ERROR' {log_path}"
        for _ in range(3):
            self.assertEqual(check_anti_loop("run_command", {"CommandLine": dup_cmd}, conv_id=cid_dup, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": dup_cmd}, conv_id=cid_dup, state_dir=self.state_dir)["decision"], "deny")

    def test_same_task_id_polling_and_manage_task_status_strictly_denied(self) -> None:
        cid = "task-log-same-id-poll"
        log_path = "/home/u/.gemini/brain/s/.system_generated/tasks/task-55.log"
        for cmd in (f"tail -n 10 {log_path}", f"cat {log_path}"):
            self.assertEqual(check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        denied = check_anti_loop("run_command", {"CommandLine": f"head -n 20 {log_path}"}, conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("task-55", denied["reason"])

        cid_mt = "manage-task-status-same-id"
        args = {"Action": "status", "TaskId": "task-42"}
        self.assertEqual(check_anti_loop("manage_task", args, conv_id=cid_mt, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("manage_task", args, conv_id=cid_mt, state_dir=self.state_dir)["decision"], "allow")
        denied_mt = check_anti_loop("manage_task", args, conv_id=cid_mt, state_dir=self.state_dir)
        self.assertEqual(denied_mt["decision"], "deny")
        self.assertIn("task-42", denied_mt["reason"])

    def test_swarm_wait_read_board_wakeup_cycle_exempt_but_repeat_denied(self) -> None:
        cid = "swarm-wakeup-exempt"
        for _ in range(5):
            self.assertEqual(check_anti_loop("swarm_wait", {"since": 10}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
            self.assertEqual(check_anti_loop("read_board", {"since": 10}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")

        cid_rev = "swarm-wakeup-reverse"
        for _ in range(5):
            self.assertEqual(check_anti_loop("read_board", {"since": 11}, conv_id=cid_rev, state_dir=self.state_dir)["decision"], "allow")
            self.assertEqual(check_anti_loop("swarm_wait", {"since": 11}, conv_id=cid_rev, state_dir=self.state_dir)["decision"], "allow")

        # Identical consecutive read_board(since=N) without swarm_wait stays strictly denied
        cid_poll = "swarm-read-board-repeat"
        for _ in range(3):
            self.assertEqual(check_anti_loop("read_board", {"since": 99}, conv_id=cid_poll, state_dir=self.state_dir)["decision"], "allow")
        denied = check_anti_loop("read_board", {"since": 99}, conv_id=cid_poll, state_dir=self.state_dir)
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("identical consecutive executions", denied["reason"])


if __name__ == "__main__":
    unittest.main()
