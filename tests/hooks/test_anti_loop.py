#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for harness/hooks/anti_loop_hook.py
"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


from harness.hooks.anti_loop_hook import check_anti_loop, main as anti_loop_main

from harness.hooks.anti_loop_classifiers import (
    _extract_task_log_id,
    _format_tool_label,
    _is_task_log_inspection,
)
from harness.hooks.anti_loop_hook import (
    MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS,
    OBSERVATION_CYCLE_MIN_REPEATS,
    _is_mcp_readonly_observation,
)



class TestAntiLoopHook(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_state_dir_resolution_ignores_legacy_psl(self):
        """Verifies get_state_dir honors AGYIS_HARNESS_STATE_DIR and ignores legacy PSL_HARNESS_STATE_DIR."""
        from harness.hooks.anti_loop_hook import get_state_dir
        with tempfile.TemporaryDirectory() as td_agyis, tempfile.TemporaryDirectory() as td_psl:
            with patch.dict(os.environ, {
                "AGYIS_HARNESS_STATE_DIR": td_agyis,
                "PSL_HARNESS_STATE_DIR": td_psl,
            }):
                self.assertEqual(get_state_dir(), Path(td_agyis))

            with patch.dict(os.environ, {
                "PSL_HARNESS_STATE_DIR": td_psl,
            }, clear=False):
                os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
                self.assertNotEqual(get_state_dir(), Path(td_psl))

    def test_under_threshold_allowed(self):
        """Calls 1, 2, and 3 with identical arguments must be allowed when max_repeats=3."""
        tool_name = "view_file"
        tool_args = {"AbsolutePath": "/workspace/file.py"}
        conv_id = "test-conv-1"

        # 1st call
        res1 = check_anti_loop(tool_name, tool_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1["decision"], "allow")

        # 2nd call
        res2 = check_anti_loop(tool_name, tool_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2["decision"], "allow")

        # 3rd call
        res3 = check_anti_loop(tool_name, tool_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "allow")

    def test_threshold_tripped_denies_execution(self):
        """When 3 identical previous calls exist, the 4th identical call must be denied."""
        tool_name = "grep_search"
        tool_args = {"Query": "def parse", "SearchPath": "/workspace"}
        conv_id = "test-conv-trip"

        for _ in range(3):
            res = check_anti_loop(tool_name, tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        # 4th call trips the breaker
        tripped = check_anti_loop(tool_name, tool_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", tripped["reason"])
        self.assertIn("identical consecutive executions", tripped["reason"])
        self.assertIn("grep_search", tripped["reason"])

    def test_argument_mutation_resets_counter(self):
        """Mutating tool arguments breaks the consecutive repeat streak."""
        conv_id = "test-conv-mutate-args"

        # 2 identical calls
        check_anti_loop("view_file", {"AbsolutePath": "/workspace/a.py"}, conv_id=conv_id, state_dir=self.state_dir)
        check_anti_loop("view_file", {"AbsolutePath": "/workspace/a.py"}, conv_id=conv_id, state_dir=self.state_dir)

        # Mutate argument
        mutated = check_anti_loop("view_file", {"AbsolutePath": "/workspace/b.py"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(mutated["decision"], "allow")

        # Now calling a.py again should only have 1 repeat behind it
        res = check_anti_loop("view_file", {"AbsolutePath": "/workspace/a.py"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res["decision"], "allow")

    def test_tool_name_mutation_resets_counter(self):
        """Changing tool name breaks consecutive repeat streak."""
        conv_id = "test-conv-mutate-tool"

        # 2 identical view_file calls
        args = {"Path": "/workspace/test.py"}
        check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)
        check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)

        # Call another tool
        other = check_anti_loop("run_command", {"CommandLine": "ls"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(other["decision"], "allow")

        # Resume view_file -> streak was broken
        res = check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res["decision"], "allow")

    def test_conversation_isolation(self):
        """Redundant executions in conv_1 do not trigger denials in conv_2."""
        tool_name = "grep_search"
        tool_args = {"Query": "iso_query", "SearchPath": "/workspace"}

        # Trip conv_1
        for _ in range(3):
            check_anti_loop(tool_name, tool_args, conv_id="conv-1", state_dir=self.state_dir)
        trip_conv1 = check_anti_loop(tool_name, tool_args, conv_id="conv-1", state_dir=self.state_dir)
        self.assertEqual(trip_conv1["decision"], "deny")

        # conv_2 is clean
        res_conv2 = check_anti_loop(tool_name, tool_args, conv_id="conv-2", state_dir=self.state_dir)
        self.assertEqual(res_conv2["decision"], "allow")

    def test_corrupted_history_gracefully_handled(self):
        """Corrupted JSON in state file is safely recovered without crashing."""
        conv_id = "test-corrupt"
        history_file = self.state_dir / f"history_{conv_id}.json"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        history_file.write_text("NOT_VALID_JSON{[[", encoding="utf-8")

        res = check_anti_loop("view_file", {"AbsolutePath": "/a.py"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res["decision"], "allow")

    def test_cli_subprocess_contract(self):
        """Verify the script executed correctly consumes stdin and emits valid JSON."""
        payload = {
            "conversationId": "cli-test-conv",
            "toolCall": {
                "name": "view_file",
                "args": {"AbsolutePath": "/workspace/main.py"},
            },
        }

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")

    def test_rolling_frequency_window_detection(self):
        """Tool signature appearing >= 4 times within 15 calls is denied by frequency breaker."""
        conv_id = "test-freq-conv"
        tool_a = ("grep_search", {"Query": "pattern", "SearchPath": "/workspace"})

        # Call A 3 times interleaved with unique calls so consecutive repeat is not tripped
        res1 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1["decision"], "allow")

        res_b1 = check_anti_loop("view_file", {"AbsolutePath": "/a.txt"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_b1["decision"], "allow")

        res2 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2["decision"], "allow")

        res_b2 = check_anti_loop("view_file", {"AbsolutePath": "/b.txt"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_b2["decision"], "allow")

        res3 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "allow")

        res_b3 = check_anti_loop("view_file", {"AbsolutePath": "/c.txt"}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_b3["decision"], "allow")

        # 4th occurrence of tool_a within 7 calls trips rolling frequency window!
        res4 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res4["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res4["reason"])
        self.assertIn("sliding window", res4["reason"])
        self.assertIn("grep_search", res4["reason"])

    def test_ngram_cyclic_detection_period_2(self):
        """A -> B -> A -> B repeating sequence (period 2) is detected and denied on second B."""
        conv_id = "test-ngram-p2"
        tool_a = ("run_command", {"CommandLine": "git status"})
        tool_b = ("view_file", {"AbsolutePath": "/workspace/log.txt"})

        # 1. A
        res1 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1["decision"], "allow")
        # 2. B
        res2 = check_anti_loop(tool_b[0], tool_b[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2["decision"], "allow")
        # 3. A
        res3 = check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "allow")
        # 4. B completes 2nd cycle of [A, B] -> trips cyclic detector!
        res4 = check_anti_loop(tool_b[0], tool_b[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res4["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res4["reason"])
        self.assertIn("cyclic tool execution pattern of period 2", res4["reason"])
        self.assertIn("run_command -> view_file", res4["reason"])

    def test_ngram_cyclic_detection_period_3(self):
        """A -> B -> C -> A -> B -> C repeating sequence (period 3) is detected and denied on second C."""
        conv_id = "test-ngram-p3"
        tool_a = ("grep_search", {"Query": "target"})
        tool_b = ("view_file", {"AbsolutePath": "/src/main.py"})
        tool_c = ("run_command", {"CommandLine": "python3 -m unittest"})

        # Cycle 1: A -> B -> C
        self.assertEqual(check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop(tool_b[0], tool_b[1], conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop(tool_c[0], tool_c[1], conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")

        # Cycle 2: A -> B -> C (trips on C)
        self.assertEqual(check_anti_loop(tool_a[0], tool_a[1], conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop(tool_b[0], tool_b[1], conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        res_c2 = check_anti_loop(tool_c[0], tool_c[1], conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_c2["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res_c2["reason"])
        self.assertIn("cyclic tool execution pattern of period 3", res_c2["reason"])
        self.assertIn("grep_search -> view_file -> run_command", res_c2["reason"])

    def test_history_window_expands_to_30(self):
        """Verifies history window holds up to 30 items."""
        conv_id = "test-history-30"
        for i in range(35):
            check_anti_loop("run_command", {"CommandLine": f"echo {i}"}, conv_id=conv_id, state_dir=self.state_dir)

        history_file = self.state_dir / f"history_{conv_id}.json"
        history = json.loads(history_file.read_text(encoding="utf-8"))
        self.assertEqual(len(history), 30)
        self.assertEqual(history[0]["args"]["CommandLine"], "echo 5")
        self.assertEqual(history[-1]["args"]["CommandLine"], "echo 34")

    def test_task_log_single_inspection_allowed(self):
        """Single or up to 2 task log inspections are permitted (e.g. for diagnosing failure)."""
        conv_id = "test-task-inspect-allow"
        cmd = "cat /home/dev/.gemini/antigravity/brain/123/.system_generated/tasks/task-1.log"

        res1 = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1["decision"], "allow")

        res2 = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2["decision"], "allow")

    def test_consecutive_task_log_polling_denied(self):
        """3 consecutive task log inspections trip the anti-polling breaker."""
        conv_id = "test-task-inspect-deny"
        cmd1 = "cat /workspace/.system_generated/tasks/task-1.log"
        cmd2 = "tail -n 10 /workspace/.system_generated/tasks/task-1.log"
        cmd3 = "python3 -c 'open(/workspace/.system_generated/tasks/task-1.log)'"

        self.assertEqual(check_anti_loop("run_command", {"CommandLine": cmd1}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": cmd2}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")

        res3 = check_anti_loop("run_command", {"CommandLine": cmd3}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res3["reason"])
        self.assertIn("consecutive background task inspections", res3["reason"])

    def test_rolling_task_log_polling_denied(self):
        """Interleaved task inspections appearing >= 3 times in 10 calls are denied."""
        conv_id = "test-task-rolling-deny"
        log_cmd = "tail -n 5 /workspace/.system_generated/tasks/task-2.log"

        # 1st inspection
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": log_cmd}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        # Interleaved generic command
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": "git status"}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        # 2nd inspection
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": log_cmd}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        # Interleaved generic command
        self.assertEqual(check_anti_loop("run_command", {"CommandLine": "ls -l"}, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        # 3rd inspection within sliding window of 10
        res = check_anti_loop("run_command", {"CommandLine": log_cmd}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res["reason"])
        self.assertIn("sliding window", res["reason"])

    def test_view_file_task_log_polling_denied(self):
        """view_file tool calls targeting task logs are also intercepted."""
        conv_id = "test-task-view-deny"
        args = {"AbsolutePath": "/home/user/.gemini/antigravity/brain/session/.system_generated/tasks/task-9.log"}

        self.assertEqual(check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        res3 = check_anti_loop("view_file", args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res3["reason"])

    def test_task_path_source_files_not_misclassified_as_task_logs(self):
        """Legitimate source files or commands referencing task directories without .log are not treated as background task logs."""
        conv_id = "test-task-source-files"

        # 3 consecutive distinct view_file calls on source files under /tasks/
        for fname in ["task-queue.ts", "task-worker.ts", "task-runner.ts"]:
            res = check_anti_loop("view_file", {"AbsolutePath": f"/workspace/src/tasks/{fname}"}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow", f"Failed to allow source file {fname}")

        # 3 consecutive distinct commands inspecting source files under /tasks/
        for fname in ["task-runner.py", "task-worker.py", "task-scheduler.py"]:
            res = check_anti_loop("run_command", {"CommandLine": f"cat /workspace/app/tasks/{fname}"}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow", f"Failed to allow source file command {fname}")

        # 3 consecutive commands containing .system_generated/tasks without .log (e.g. database query, directory check)
        for subcmd in ["COUNT(*)", "DISTINCT session_id", "MIN(step_index)"]:
            cmd = f"python3 -c \"SELECT {subcmd} FROM logs WHERE path LIKE '%.system_generated/tasks%'\""
            res = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow", f"Failed to allow SQL command {cmd}")

    def test_grep_search_task_log_polling_denied(self):
        """grep_search targeting task log paths or task directory is denied on 3 consecutive inspections."""
        conv_id = "test-task-grep-deny"
        args1 = {"SearchPath": "/home/user/.gemini/antigravity/brain/session/.system_generated/tasks/task-531.log", "Query": "server.js"}
        args2 = {"SearchPath": "/home/user/.gemini/antigravity/brain/session/.system_generated/tasks/task-531.log", "Query": "FAIL"}
        args3 = {"SearchPath": "/home/user/.gemini/antigravity/brain/session/.system_generated/tasks/task-531.log", "Query": "skip"}

        self.assertEqual(check_anti_loop("grep_search", args1, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("grep_search", args2, conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")
        res3 = check_anti_loop("grep_search", args3, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res3["reason"])

    def test_grep_search_repo_query_not_misclassified(self):
        """grep_search querying task string in repository source code is not treated as task log polling."""
        conv_id = "test-task-grep-repo-allow"
        for q in ["task-", ".system_generated/tasks", "background_task"]:
            args = {"SearchPath": "/workspace/harness/hooks", "Query": q}
            res = check_anti_loop("grep_search", args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

    def test_system_generated_logs_polling_denied(self):
        """Repeated .log inspections inside .system_generated/logs/ are denied across run_command, view_file, and grep_search."""
        # 1. run_command
        conv_cmd = "test-sg-logs-cmd"
        for tool_cmd in [
            "cat /home/user/.gemini/brain/s1/.system_generated/logs/worker.log",
            "tail -n 20 /home/user/.gemini/brain/s1/.system_generated/logs/worker.log",
        ]:
            self.assertEqual(
                check_anti_loop("run_command", {"CommandLine": tool_cmd}, conv_id=conv_cmd, state_dir=self.state_dir)["decision"],
                "allow",
            )
        res_cmd = check_anti_loop(
            "run_command",
            {"CommandLine": "head -n 5 /home/user/.gemini/brain/s1/.system_generated/logs/worker.log"},
            conv_id=conv_cmd,
            state_dir=self.state_dir,
        )
        self.assertEqual(res_cmd["decision"], "deny")
        self.assertIn(".system_generated/logs/", res_cmd["reason"])

        # 2. view_file
        conv_view = "test-sg-logs-view"
        view_args = {"AbsolutePath": "/home/user/.gemini/brain/s1/.system_generated/logs/build.log"}
        self.assertEqual(check_anti_loop("view_file", view_args, conv_id=conv_view, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("view_file", view_args, conv_id=conv_view, state_dir=self.state_dir)["decision"], "allow")
        res_view = check_anti_loop("view_file", view_args, conv_id=conv_view, state_dir=self.state_dir)
        self.assertEqual(res_view["decision"], "deny")

        # 3. grep_search on .system_generated/logs/ directory or .log file
        conv_grep = "test-sg-logs-grep"
        for i, q in enumerate(["ERR", "WARN"]):
            res_g = check_anti_loop(
                "grep_search",
                {"SearchPath": "/home/user/.gemini/brain/s1/.system_generated/logs/", "Query": q},
                conv_id=conv_grep,
                state_dir=self.state_dir,
            )
            self.assertEqual(res_g["decision"], "allow", f"Step {i} should be allowed")
        res_grep = check_anti_loop(
            "grep_search",
            {"SearchPath": "/home/user/.gemini/brain/s1/.system_generated/logs/runner.log", "Query": "FAIL"},
            conv_id=conv_grep,
            state_dir=self.state_dir,
        )
        self.assertEqual(res_grep["decision"], "deny")

    def test_non_system_logs_and_jsonl_not_misclassified(self):
        """Workspace /logs/*.log files and .system_generated/logs/transcript.jsonl are not treated as task log polling."""
        conv_id = "test-sg-logs-false-positive"
        for fname in ["app.log", "worker.log", "server.log"]:
            res = check_anti_loop(
                "view_file",
                {"AbsolutePath": f"/workspace/logs/{fname}"},
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
            self.assertEqual(res["decision"], "allow")

        for idx in range(1, 4):
            res = check_anti_loop(
                "view_file",
                {"AbsolutePath": "/home/user/.gemini/brain/s1/.system_generated/logs/transcript.jsonl", "StartLine": idx * 10, "EndLine": idx * 10 + 5},
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
            self.assertEqual(res["decision"], "allow")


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


class TestAntiLoopSwarmAndCuaObservationCycles(unittest.TestCase):
    """Paper-cut #3: swarm_wait -> read_board and CUA observation cycle relaxation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_swarm_wait_read_board_period_2_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "swarm-p2-cycle"
        # Canonical period-2 wakeup cycle (swarm_wait <-> read_board) is exempt from cyclic denial
        # (P1-4); per-tool frequency window (MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS=10) still bounds spam.
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS + 1):
            r_wait = check_anti_loop("swarm_wait", {"since": 403}, conv_id=cid, state_dir=self.state_dir)
            r_read = check_anti_loop("read_board", {"since": 403}, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(r_wait["decision"], "allow", f"cycle {cycle + 1} swarm_wait denied: {r_wait}")
            self.assertEqual(r_read["decision"], "allow", f"cycle {cycle + 1} read_board denied: {r_read}")

    def test_swarm_wait_read_board_status_period_3_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "swarm-p3-cycle"
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS - 1):
            for name, args in (("swarm_wait", {"since": 328}), ("read_board", {"since": 328}), ("swarm", {"action": "status"})):
                res = check_anti_loop(name, args, conv_id=cid, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow", f"cycle {cycle + 1} {name} denied: {res}")

        self.assertEqual(check_anti_loop("swarm_wait", {"since": 328}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("read_board", {"since": 328}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        tripped = check_anti_loop("swarm", {"action": "status"}, conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn("period 3", tripped["reason"])

    def test_cua_readonly_observation_cycle_allowed_for_3_cycles_denied_on_4th(self) -> None:
        cid = "cua-p2-cycle"
        for cycle in range(OBSERVATION_CYCLE_MIN_REPEATS - 1):
            r1 = check_anti_loop("mcp_cua_driver_get_window_state", {"app": "IDE"}, conv_id=cid, state_dir=self.state_dir)
            r2 = check_anti_loop("mcp_cua_driver_get_desktop_state", {}, conv_id=cid, state_dir=self.state_dir)
            self.assertEqual(r1["decision"], "allow", f"cycle {cycle + 1} r1 denied: {r1}")
            self.assertEqual(r2["decision"], "allow", f"cycle {cycle + 1} r2 denied: {r2}")

        self.assertEqual(check_anti_loop("mcp_cua_driver_get_window_state", {"app": "IDE"}, conv_id=cid, state_dir=self.state_dir)["decision"], "allow")
        tripped = check_anti_loop("mcp_cua_driver_get_desktop_state", {}, conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn(f"repeating >= {OBSERVATION_CYCLE_MIN_REPEATS} consecutive cycles", tripped["reason"])

    def test_consecutive_read_board_and_non_swarm_cycles_remain_strictly_blocked(self) -> None:
        # 1. Consecutive identical read_board polling without swarm_wait still blocked after 3 repeats
        cid_poll = "read-board-consec"
        for _ in range(3):
            self.assertEqual(check_anti_loop("read_board", {"since": 5}, conv_id=cid_poll, state_dir=self.state_dir)["decision"], "allow")
        denied_poll = check_anti_loop("read_board", {"since": 5}, conv_id=cid_poll, state_dir=self.state_dir)
        self.assertEqual(denied_poll["decision"], "deny")
        self.assertIn("identical consecutive executions", denied_poll["reason"])

        # 2. Non-swarm cycle edit_file -> run_command x2 identical still blocked at 2 cycles
        cid_edit = "edit-run-p2"
        edit_args = {"Path": "/workspace/a.py", "Target": "x = 1", "Replacement": "x = 2"}
        run_args = {"CommandLine": "echo check"}
        self.assertEqual(check_anti_loop("edit_file", edit_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("run_command", run_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("edit_file", edit_args, conv_id=cid_edit, state_dir=self.state_dir)["decision"], "allow")
        denied_edit = check_anti_loop("run_command", run_args, conv_id=cid_edit, state_dir=self.state_dir)
        self.assertEqual(denied_edit["decision"], "deny")
        self.assertIn("repeating >= 2 consecutive cycles", denied_edit["reason"])

        # 3. Mutating swarm cycle post_message -> read_board x2 identical still blocked at 2 cycles
        cid_post = "post-read-p2"
        for _ in range(1):
            self.assertEqual(check_anti_loop("post_message", {"text": "ping"}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
            self.assertEqual(check_anti_loop("read_board", {"since": 9}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
        self.assertEqual(check_anti_loop("post_message", {"text": "ping"}, conv_id=cid_post, state_dir=self.state_dir)["decision"], "allow")
        denied_post = check_anti_loop("read_board", {"since": 9}, conv_id=cid_post, state_dir=self.state_dir)
        self.assertEqual(denied_post["decision"], "deny")
        self.assertIn("repeating >= 2 consecutive cycles", denied_post["reason"])


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import contextlib
import io
from unittest import mock
from harness.hooks import anti_loop_hook, wire_compat
from harness.hooks.anti_drift_hook import check_flight_director_write_guard
from harness.hooks.anti_loop_hook import _compact_history_args, check_anti_loop
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.wire_compat import drain_pending_advisories

def _xt_isolated_env(state_dir: Path, **extra: str) -> dict[str, str]:
    home = str(state_dir.parent)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": home,
        "USERPROFILE": home,
        "AGYIS_HARNESS_STATE_DIR": str(state_dir),
    }
    env.update(extra)
    return env


class TestAntiLoopBrandingUnifiedAgyis(unittest.TestCase):
    """Unified [AGYIS ANTI-LOOP] banner and warning prefix contracts."""

    def test_anti_loop_banners(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp)
            for _ in range(4):
                res = check_anti_loop("read_file", {"Path": "a.py"}, conv_id="loop-c", state_dir=sd)
            self.assertEqual(res["decision"], "deny")
            self.assertTrue(res["reason"].startswith("[AGYIS ANTI-LOOP] "))

            err = io.StringIO()
            with patch("sys.stderr", err), patch("harness.hooks.anti_loop_hook.save_history", side_effect=OSError("ro")):
                check_anti_loop("read_file", {"Path": "b.py"}, conv_id="loop-err", state_dir=sd)
            self.assertIn("[AGYIS ANTI-LOOP] Warning:", err.getvalue())



class TestAntiLoopSwarmAndCrosstalkThresholds(unittest.TestCase):
    """Swarm parallel mutations and crosstalk same-subcommand threshold checks."""

    def test_swarm_parallel_mutations_and_crosstalk_same_subcmd_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(sd)}):
                for i in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "add", "name": f"worker-{i}", "brief": "go"}, conv_id="sw", state_dir=sd, step_count=i)["decision"],
                        "allow",
                    )
                for i in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "kill", "name": f"worker-{i}"}, conv_id="sw", state_dir=sd, step_count=5 + i)["decision"],
                        "allow",
                    )

                # Single-shot status + list -> 0 advisories
                r1 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=1)
                r2 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk list"}, conv_id="xt", state_dir=sd, step_count=2)
                self.assertNotIn("reason", r1)
                self.assertNotIn("reason", r2)
                # 2nd status -> still 0 advisories; 3rd status -> advisory (still allow)
                r3 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=3)
                self.assertNotIn("reason", r3)
                r4 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=4)
                self.assertEqual(r4["decision"], "allow")
                self.assertIn("[AGYIS:LOOP", r4.get("reason", ""))

                # Named add/kill with same (tool, action, name) match even when brief differs
                for b_idx in range(3):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "add", "name": "same-w", "brief": f"b-{b_idx}"}, conv_id="sw-same", state_dir=sd, step_count=b_idx)["decision"],
                        "allow",
                    )
                    check_anti_loop("run_command", {"CommandLine": f"echo sep-{b_idx}"}, conv_id="sw-same", state_dir=sd, step_count=10 + b_idx)
                self.assertEqual(
                    check_anti_loop("swarm", {"action": "add", "name": "same-w", "brief": "b-final"}, conv_id="sw-same", state_dir=sd, step_count=20)["decision"],
                    "deny",
                )

                # swarm post/read/model/title with distinct args must remain distinct
                for idx in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "post", "message": f"msg-{idx}"}, conv_id="sw2", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "read", "since": idx}, conv_id="sw3", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "title", "name": "w1", "title": f"t-{idx}"}, conv_id="sw4", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )



class TestAntiLoopV240(unittest.TestCase):
    """Tests tightened edit_file/read_file thresholds and tool-specific recovery guidance."""

    def test_read_file_and_edit_file_deny_on_third_identical_call(self) -> None:
        from harness.hooks.anti_loop_hook import check_anti_loop

        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            read_args = {"Path": "/tmp/a.py", "StartLine": 1, "EndLine": 20}
            self.assertEqual(check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)["decision"], "allow")
            res_r = check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)
            self.assertEqual(res_r["decision"], "deny")
            self.assertIn("StartLine/EndLine/ByteOffset", res_r["reason"])
            # Paginated read_file with different StartLine is allowed
            self.assertEqual(
                check_anti_loop("read_file", {"Path": "/tmp/a.py", "StartLine": 21, "EndLine": 40}, "cid-r", state_dir=sd)["decision"],
                "allow",
            )

            edit_args = {"Path": "/tmp/a.py", "Target": "x = 1", "Replacement": "x = 2"}
            self.assertEqual(check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)["decision"], "allow")
            res_e = check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)
            self.assertEqual(res_e["decision"], "deny")
            self.assertIn("Target", res_e["reason"])

            # view_file preserves MAX_REPEATS = 3
            view_args = {"AbsolutePath": "/tmp/a.py", "StartLine": 1, "EndLine": 10}
            for _ in range(3):
                self.assertEqual(check_anti_loop("view_file", view_args, "cid-v", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("view_file", view_args, "cid-v", state_dir=sd)["decision"], "deny")



class TestAntiLoopHistoryCompactionAndStickyLookup(unittest.TestCase):
    """Anti-loop oversized history compaction and live brain sticky lookup."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_anti_loop_compacts_history_args_and_catches_oversized_loops(self) -> None:
        big_text = "A" * 800
        compacted = _compact_history_args({"Content": big_text, "ok": "short"})
        self.assertTrue(compacted["Content"].startswith("__sha256:"))
        self.assertIn(":800:", compacted["Content"])
        self.assertEqual(compacted["ok"], "short")

        state_dir = self.root / "loop_state"
        for _ in range(3):
            res = check_anti_loop(
                "write_file",
                {"TargetFile": "foo.py", "CodeContent": big_text},
                conv_id="conv-loop-big",
                state_dir=state_dir,
            )
            self.assertEqual(res["decision"], "allow")
        blocked = check_anti_loop(
            "write_file",
            {"TargetFile": "foo.py", "CodeContent": big_text},
            conv_id="conv-loop-big",
            state_dir=state_dir,
        )
        self.assertEqual(blocked["decision"], "deny")
        saved = json.loads((state_dir / "history_conv-loop-big.json").read_text(encoding="utf-8"))
        self.assertTrue(saved[-1]["args"]["CodeContent"].startswith("__sha256:"))


    def test_anti_loop_live_brain_sticky_lookup_and_fd_guard_cid_parity(self) -> None:
        app_dir = self.root / "app"
        brain_dir = app_dir / "brain"
        state_dir = self.root / "state"
        ws_dir = self.root / "ws"
        state_dir.mkdir(parents=True)

        cid_exec = "exec-sticky-001"
        cid_fd = "fd-sticky-002"
        cid_ws = "ws-sticky-003"
        cid_legacy = "legacy-sticky-005"
        for cid, role in ((cid_exec, "deep_execution"),):
            agyis_dir = brain_dir / cid / ".agyis"
            agyis_dir.mkdir(parents=True)
            (agyis_dir / f"role_state_{cid}.json").write_text(
                json.dumps({"conversation_id": cid, "checkpoint": 0, "role": role, "source": "pillar_1"}),
                encoding="utf-8",
            )
        # Legacy persisted sticky role_state_<cid>.json with "epoch" key (backwards-compat fallback)
        for cid, role in ((cid_fd, "flight_director"), (cid_legacy, "deep_execution")):
            agyis_dir = brain_dir / cid / ".agyis"
            agyis_dir.mkdir(parents=True)
            (agyis_dir / f"role_state_{cid}.json").write_text(
                json.dumps({"conversation_id": cid, "epoch": 0, "role": role, "source": "pillar_1"}),
                encoding="utf-8",
            )
        ws_cp = ws_dir / ".agents" / "artifacts" / "checkpoints" / cid_ws
        ws_cp.mkdir(parents=True)
        (ws_cp / f"role_state_{cid_ws}.json").write_text(
            json.dumps({"conversation_id": cid_ws, "checkpoint": 0, "role": "deep_execution"}),
            encoding="utf-8",
        )

        env = {
            "HOME": str(self.root),
            "USERPROFILE": str(self.root),
            "AGYIS_APP_DATA_DIR": str(app_dir),
            "AGYIS_HARNESS_STATE_DIR": str(state_dir),
        }
        with contextlib.redirect_stderr(io.StringIO()), patch.dict(os.environ, env, clear=True):
            res_exec = check_anti_loop(
                "grep_search",
                {"Query": "foo"},
                conv_id=cid_exec,
                step_count=85,
                state_dir=None,
            )
            self.assertEqual(res_exec["decision"], "allow")
            # Deduplicated horizon injection path: anti_loop never enqueues duplicate horizon advisories
            exec_advisories = drain_pending_advisories(cid_exec, state_dir=state_dir)
            self.assertEqual(exec_advisories, [])

            # Verify legacy "epoch" sticky state is honored in pre_invocation_hook & role_pinning
            res_legacy_pre = evaluate_pre_invocation(
                {"conversationId": cid_legacy, "step_count": 80},
                workspace_dir=ws_dir,
            )
            legacy_msgs = [
                s.get("systemMessage", {}).get("systemMessage", "")
                for s in res_legacy_pre.get("injectSteps", [])
                if isinstance(s.get("systemMessage"), dict)
            ]
            self.assertEqual(len(legacy_msgs), 1)
            self.assertIn("[AGYIS:HORIZON step=80/80 action=verify_diff_and_checkpoint]", legacy_msgs[0])
            self.assertFalse(any("RESTORE" in m for m in legacy_msgs))

            res_fd = check_anti_loop(
                "grep_search",
                {"Query": "foo"},
                conv_id=cid_fd,
                step_count=85,
                state_dir=None,
            )
            self.assertEqual(res_fd["decision"], "allow")
            self.assertEqual(drain_pending_advisories(cid_fd, state_dir=state_dir), [])

            self.assertEqual(
                resolve_hook_role_and_agent({"conversationId": cid_ws, "workspacePaths": [str(ws_dir)]}),
                ("deep_execution", None),
            )

            live_fd_cid = "fd-live-parity-004"
            with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": live_fd_cid}, clear=False):
                for idx in range(4):
                    check_flight_director_write_guard({
                        "role": "flight_director",
                        "toolCall": {"name": "write_file", "args": {"TargetFile": f"src/m{idx}.py"}},
                    })
                self.assertTrue((state_dir / f"cockpit_direct_edits_{live_fd_cid}.json").is_file())
                fd_advisories = drain_pending_advisories(live_fd_cid, state_dir=state_dir)
                self.assertTrue(any("[AGYIS FLIGHT DIRECTOR] Advisory" in m for m in fd_advisories))



class TestAntiLoopCrosstalkPollingAdvisoryOnly(unittest.TestCase):
    """D6 advisory-only crosstalk polling vs hard-denied background task logs."""

    def test_anti_loop_crosstalk_polling_is_advisory_only_while_task_logs_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            cid = "cid-poll-1"
            poll_args = {"CommandLine": "curl -s http://127.0.0.1:42/exa.language_server_pb.ConversationService/GetConversation -d '{}'"}
            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                res1 = anti_loop_hook.check_anti_loop("run_command", poll_args, conv_id=cid, state_dir=state_dir)
                self.assertEqual(res1["decision"], "allow")
                for attempt in range(4):
                    err_buf = io.StringIO()
                    with mock.patch("sys.stderr", err_buf):
                        res_n = anti_loop_hook.check_anti_loop("run_command", poll_args, conv_id=cid, state_dir=state_dir)
                    self.assertEqual(res_n["decision"], "allow", f"Attempt {attempt + 2} should never deny GetConversation polling")
                    self.assertIn("GetConversation/ListConversations", res_n.get("reason", ""))
                    self.assertIn("AGYIS ANTI-LOOP", err_buf.getvalue())
                drained = wire_compat.drain_pending_advisory_steps(cid, state_dir=state_dir)
                self.assertTrue(any("user_markdown" in s.get("systemMessage", {}).get("metadata", {}) for s in drained))

                list_sig = {"name": "run_command", "args": {"CommandLine": "curl -s http://127.0.0.1:42/exa.language_server_pb.ConversationService/ListConversations -d '{}'"}}
                self.assertTrue(anti_loop_hook._is_background_poll(list_sig))
                for _ in range(4):
                    self.assertEqual(
                        anti_loop_hook.check_anti_loop("run_command", list_sig["args"], conv_id="cid-poll-list", state_dir=state_dir)["decision"],
                        "allow",
                    )

                # Existing background task log inspection still hard-denies on >=3 consecutive calls
                task_args = {"CommandLine": "tail -n 20 .system_generated/tasks/worker1.log"}
                for _ in range(2):
                    self.assertEqual(
                        anti_loop_hook.check_anti_loop("run_command", task_args, conv_id="cid-task-1", state_dir=state_dir)["decision"],
                        "allow",
                    )
                self.assertEqual(
                    anti_loop_hook.check_anti_loop("run_command", task_args, conv_id="cid-task-1", state_dir=state_dir)["decision"],
                    "deny",
                )


if __name__ == "__main__":
    unittest.main()
