#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for anti_loop_hook relaxations (PSL-SPEC-2026-DRA-001 Phase 2):
1. Peer Heartbeat Exemption (progress.md and teamwork files never denied).
2. Verification Reset Invariant (code edits reset test runner loop counters).
3. Non-Blocking Advisory for Background Tasks (manage_task status returns allow).
4. Read-Only Status Command Relaxation (git status, git branch, stat, pwd allow at least 8 executions).
5. Robust OSError handling on state directory creation.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks.anti_loop_hook import (
    _is_mcp_readonly_observation,
    _is_swarm_readonly_observation,
    check_anti_loop,
    main as anti_loop_main,
    MAX_IDEMPOTENT_FREQUENCY_REPEATS,
    MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS,
    OBSERVATION_CYCLE_MIN_REPEATS,
)


class TestAntiLoopHookPhase2(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    # 1. Peer Heartbeat Exemption
    def test_peer_heartbeat_progress_md_10_consecutive_denials_zero(self):
        """Reading progress.md 10 times consecutively produces 0 PreToolUse hook denials."""
        conv_id = "test-heartbeat-progress"
        tool_args = {"AbsolutePath": "/home/user/Dev/repo/.agents/teamwork/o12_m1_worker/progress.md"}

        denials = 0
        for i in range(10):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            if res.get("decision") != "allow":
                denials += 1
            self.assertEqual(res.get("decision"), "allow", f"Call {i+1} was unexpectedly denied: {res}")

        self.assertEqual(denials, 0, "Reading progress.md 10 times consecutively produced denials")

    def test_peer_heartbeat_teamwork_paths_consecutive_denials_zero(self):
        """Inspections of files within /.agents/teamwork/ or .agents/teamwork/ produce 0 loop denials."""
        conv_id = "test-heartbeat-teamwork"
        paths = [
            "/home/user/Dev/psl-agy-harness/.agents/teamwork/o12_m1_worker/handoff.md",
            "/home/user/Dev/psl-agy-harness/.agents/teamwork/orchestrator_12/DISPATCH.md",
            ".agents/teamwork/o12_m2_worker/progress.md",
            ".agents/teamwork/shared_context.md",
        ]

        for p in paths:
            for _ in range(5):
                res = check_anti_loop("view_file", {"AbsolutePath": p}, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")

    def test_non_heartbeat_view_file_denies_after_threshold(self):
        """Reading standard non-heartbeat files repeatedly still triggers anti-loop denial after 3 repeats."""
        conv_id = "test-normal-file-loop"
        tool_args = {"AbsolutePath": "/workspace/src/app/main.py"}

        for _ in range(3):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        # 4th identical call trips the breaker
        tripped = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", tripped["reason"])

        # Swarm board observation tools still block consecutive identical-argument runaway polling on 4th call
        for idx, (tool_name, sw_args, expect_since_hint) in enumerate((
            ("read_board", {"since": 5}, True),
            ("swarm_wait", {"since": 5}, True),
            ("swarm", {"action": "status"}, False),
        )):
            with self.subTest(swarm_consecutive_tool=tool_name):
                sw_conv = f"test-swarm-consec-{idx}"
                for _ in range(3):
                    res = check_anti_loop(tool_name, sw_args, conv_id=sw_conv, state_dir=self.state_dir)
                    self.assertEqual(res["decision"], "allow")
                sw_tripped = check_anti_loop(tool_name, sw_args, conv_id=sw_conv, state_dir=self.state_dir)
                self.assertEqual(sw_tripped["decision"], "deny")
                self.assertIn("[AGYIS ANTI-LOOP]", sw_tripped["reason"])
                self.assertIn("identical consecutive executions", sw_tripped["reason"])
                if expect_since_hint:
                    self.assertIn("'since'", sw_tripped["reason"])

        with self.subTest("swarm_read_board_advancing_since_allowed"):
            adv_conv = "test-swarm-advancing-since"
            for seq in range(6):
                res = check_anti_loop("read_board", {"since": seq}, conv_id=adv_conv, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")

    # 2. Verification Reset Invariant
    def test_verification_reset_invariant_agyis_test_with_write_to_file(self):
        """Repeated ./agyis test invocations preceded by write_to_file reset counters and do not trip sliding-window denials."""
        conv_id = "test-verify-reset-agyis"
        test_args = {"CommandLine": "./agyis test"}

        for i in range(10):
            # Code edit mutation occurs
            edit_args = {
                "TargetFile": f"/workspace/src/module_{i}.py",
                "CodeContent": f"# version {i}\n",
                "Overwrite": True,
            }
            res_edit = check_anti_loop("write_to_file", edit_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_edit["decision"], "allow")

            # Verification test following code edit must NEVER be blocked as a loop
            res_test = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res_test["decision"],
                "allow",
                f"Iteration {i+1} ./agyis test was blocked despite preceding code edit: {res_test}",
            )

    def test_verification_reset_invariant_harness_cli_test_with_replace_file_content(self):
        """Repeated python3 -m harness.cli test preceded by replace_file_content never trip denials."""
        conv_id = "test-verify-reset-cli"
        test_args = {"CommandLine": "python3 -m harness.cli test"}

        for i in range(10):
            edit_args = {
                "TargetFile": "/workspace/src/core.py",
                "StartLine": 1,
                "EndLine": 2,
                "TargetContent": f"x = {i}\n",
                "ReplacementContent": f"x = {i + 1}\n",
            }
            res_edit = check_anti_loop("replace_file_content", edit_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_edit["decision"], "allow")

            res_test = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res_test["decision"],
                "allow",
                f"Iteration {i+1} harness.cli test was blocked despite preceding replace_file_content: {res_test}",
            )

    def test_verification_reset_invariant_pytest(self):
        """Repeated pytest invocations preceded by write_to_file never trip sliding-window denials."""
        conv_id = "test-verify-reset-pytest"
        test_args = {"CommandLine": "pytest tests/ -v"}

        for i in range(10):
            res_edit = check_anti_loop(
                "write_to_file",
                {"TargetFile": f"/workspace/test_{i}.py", "CodeContent": "def test(): pass\n"},
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
            self.assertEqual(res_edit["decision"], "allow")

            res_test = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_test["decision"], "allow")

    def test_verification_reset_invariant_cargo_and_pnpm(self):
        """Repeated cargo test and pnpm test invocations preceded by code edits never trip sliding-window denials."""
        conv_id = "test-verify-reset-cargo-pnpm"

        for i in range(5):
            # Cargo test following edit
            check_anti_loop(
                "replace_file_content",
                {"TargetFile": "/workspace/src/lib.rs", "TargetContent": f"// {i}", "ReplacementContent": f"// {i+1}"},
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
            res_cargo = check_anti_loop("run_command", {"CommandLine": "cargo test --workspace"}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_cargo["decision"], "allow")

            # Pnpm test following edit
            check_anti_loop(
                "write_to_file",
                {"TargetFile": f"/workspace/src/index_{i}.ts", "CodeContent": "export const x = 1;\n"},
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
            res_pnpm = check_anti_loop("run_command", {"CommandLine": "pnpm test"}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_pnpm["decision"], "allow")

    def test_verification_without_edits_trips_threshold(self):
        """Without preceding code edits, repeating the test command 4 times trips consecutive repeat denials."""
        conv_id = "test-verify-no-edits"
        test_args = {"CommandLine": "./agyis test"}

        for _ in range(3):
            res = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        tripped = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")

    def test_consecutive_failing_tests_after_single_edit_trips_loop_detector(self):
        """A single edit followed by consecutive test commands trips loop detector on 4th test (DEF-01)."""
        conv_id = "test-consecutive-failing-tests-def01"
        edit_args = {
            "TargetFile": "/workspace/src/app.py",
            "CodeContent": "print('fixed')\n",
        }
        res_edit = check_anti_loop("write_to_file", edit_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_edit["decision"], "allow")

        test_args = {"CommandLine": "pytest tests/ -v"}
        for i in range(3):
            res_test = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_test["decision"], "allow", f"Test call {i+1} was unexpectedly denied")

        # 4th consecutive test execution without an intervening edit must be denied
        res_tripped = check_anti_loop("run_command", test_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_tripped["decision"], "deny")
        self.assertIn("identical consecutive executions", res_tripped.get("reason", ""))

    # 3. Strict Background Polling Rate Limit (Denies >= 3 polls)
    def test_manage_task_status_enforces_strict_poll_denial(self):
        """manage_task(Action='status') emits advisory allow on first 2 calls and denies at >= 3 polls."""
        conv_id = "test-manage-task-advisory"
        task_args = {"Action": "status", "TaskId": "task-42"}

        expected_reason = "Advisory: Background tasks notify reactively upon exit. Avoid polling status to conserve steps."

        for i in range(2):
            res = check_anti_loop("manage_task", task_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"Call {i+1} of manage_task status should allow with advisory: {res}",
            )
            self.assertEqual(res.get("reason"), expected_reason)

        denied = check_anti_loop("manage_task", task_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("background task", denied.get("reason", "").lower())

    def test_manage_task_non_status_checked_normally(self):
        """manage_task with Action != 'status' (e.g. Action='kill') is not given the status advisory and trips repeats."""
        conv_id = "test-manage-task-kill"
        kill_args = {"Action": "kill", "TaskId": "task-42"}

        for _ in range(3):
            res = check_anti_loop("manage_task", kill_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        tripped = check_anti_loop("manage_task", kill_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")

    # 4. Read-Only Status Command Relaxation
    def test_idempotent_inspection_commands_allow_at_least_8_executions(self):
        """Idempotent inspection commands (git status, git branch, stat, pwd) allow up to at least 8 executions within the sliding window."""
        commands = [
            "git status",
            "git status -s",
            "git branch",
            "git branch -a",
            "stat /workspace/main.py",
            "pwd",
            "PAGER=cat git status",
        ]

        for cmd in commands:
            conv_id = f"test-idempotent-{hash(cmd) % 100000}"
            # Execute 8 times within the 15-call window (using pairs of cmd and interleaved calls)
            # Pattern: cmd, cmd, dummy, cmd, cmd, dummy, cmd, cmd, dummy, cmd, cmd -> 8 cmd calls in 11 total calls
            for i in range(8):
                res = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(
                    res["decision"],
                    "allow",
                    f"Command '{cmd}' execution {i+1} was unexpectedly denied within sliding window: {res}",
                )
                # Interleave after every pair of calls to keep consecutive repeats <= 2 and keep total calls <= 15
                if i % 2 == 1 and i < 7:
                    check_anti_loop("run_command", {"CommandLine": f"echo 'interleaved {i}'"}, conv_id=conv_id, state_dir=self.state_dir)

            # The 9th execution of cmd within the 15-call window (12 total calls) exceeds threshold of 8 and is denied
            tripped = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                tripped["decision"],
                "deny",
                f"Command '{cmd}' 9th execution was expected to trip frequency window: {tripped}",
            )
            self.assertIn("[AGYIS ANTI-LOOP]", tripped["reason"])
            self.assertIn(f"threshold is {MAX_IDEMPOTENT_FREQUENCY_REPEATS}", tripped["reason"])

        with self.subTest("swarm_readonly_observation_classifier_contracts"):
            self.assertTrue(_is_swarm_readonly_observation("read_board", {}))
            self.assertTrue(_is_swarm_readonly_observation("read_board", {"since": 5}))
            self.assertTrue(_is_swarm_readonly_observation("read_board", {"status": True}))
            self.assertTrue(_is_swarm_readonly_observation("swarm_wait", {"since": 5}))
            self.assertTrue(_is_swarm_readonly_observation("swarm", {"action": "status"}))
            self.assertTrue(_is_swarm_readonly_observation("swarm", {"Action": "models"}))
            self.assertFalse(_is_swarm_readonly_observation("swarm", {"action": "add", "name": "worker-1"}))
            self.assertFalse(_is_swarm_readonly_observation("swarm", {"action": "kill", "name": "worker-1"}))
            self.assertFalse(_is_swarm_readonly_observation("swarm", {}))
            self.assertFalse(_is_swarm_readonly_observation("post_message", {"text": "hello"}))
            self.assertFalse(_is_swarm_readonly_observation("run_command", {"CommandLine": "echo hi"}))

        # Native /swarm read-only observation tools get MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS (10) in the 15-call window
        for idx, (tool_name, sw_args) in enumerate((
            ("read_board", {"status": True}),
            ("swarm_wait", {"since": 12}),
            ("swarm", {"action": "status"}),
        )):
            with self.subTest(swarm_sliding_window_tool=tool_name):
                sw_conv = f"test-swarm-window-{idx}"
                # Pattern: 3 calls + separator repeated -> 10 occurrences in 13 calls (all allowed, max consecutive = 3)
                for i in range(MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS):
                    res = check_anti_loop(tool_name, sw_args, conv_id=sw_conv, state_dir=self.state_dir)
                    self.assertEqual(
                        res["decision"],
                        "allow",
                        f"Swarm observation '{tool_name}' call {i + 1} was unexpectedly denied: {res}",
                    )
                    if i % 3 == 2:
                        sep = check_anti_loop(
                            "run_command",
                            {"CommandLine": f"echo 'swarm-step-{i}'"},
                            conv_id=sw_conv,
                            state_dir=self.state_dir,
                        )
                        self.assertEqual(sep["decision"], "allow")
                # 11th occurrence within the 15-call window (only 2nd consecutive) trips frequency budget
                tripped_sw = check_anti_loop(tool_name, sw_args, conv_id=sw_conv, state_dir=self.state_dir)
                self.assertEqual(tripped_sw["decision"], "deny")
                self.assertIn("[AGYIS ANTI-LOOP]", tripped_sw["reason"])
                self.assertIn("sliding window", tripped_sw["reason"])
                self.assertIn(f"threshold is {MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS}", tripped_sw["reason"])

        with self.subTest("mutating_swarm_tools_keep_standard_frequency_threshold"):
            for m_idx, (m_tool, m_args) in enumerate((
                ("swarm", {"action": "add", "name": "worker-1", "brief": "do task"}),
                ("post_message", {"text": "status update"}),
            )):
                m_conv = f"test-swarm-mutating-{m_idx}"
                for i in range(3):
                    self.assertEqual(check_anti_loop(m_tool, m_args, conv_id=m_conv, state_dir=self.state_dir)["decision"], "allow")
                    check_anti_loop("run_command", {"CommandLine": f"echo unique_{i}"}, conv_id=m_conv, state_dir=self.state_dir)
                tripped_m = check_anti_loop(m_tool, m_args, conv_id=m_conv, state_dir=self.state_dir)
                self.assertEqual(tripped_m["decision"], "deny")
                self.assertIn("threshold is 4", tripped_m["reason"])

    def test_consecutive_idempotent_commands_up_to_8_allowed(self):
        """Calling check_anti_loop with git status 8 times consecutively returns allow, 9th call returns deny."""
        conv_id = "test-consecutive-git-status-8"
        cmd = "git status"

        for i in range(8):
            res = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"Consecutive call {i+1} of '{cmd}' was unexpectedly denied: {res}",
            )

        tripped = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(
            tripped["decision"],
            "deny",
            f"9th consecutive execution of '{cmd}' should be denied: {tripped}",
        )
        self.assertIn("[AGYIS ANTI-LOOP]", tripped["reason"])

    def test_non_idempotent_command_trips_at_threshold_4(self):
        """Standard non-idempotent commands still trip rolling frequency threshold at 4 appearances."""
        conv_id = "test-non-idempotent-freq"
        cmd = "make build"

        for i in range(3):
            res = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")
            check_anti_loop("run_command", {"CommandLine": f"echo unique_{i}"}, conv_id=conv_id, state_dir=self.state_dir)

        # 4th occurrence trips standard threshold of 4
        tripped = check_anti_loop("run_command", {"CommandLine": cmd}, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")
        self.assertIn("threshold is 4", tripped["reason"])

    # 5. Robust Directory Creation
    def test_state_dir_mkdir_handles_oserror(self):
        """check_anti_loop gracefully handles OSError on directory creation without crashing."""
        conv_id = "test-oserror-dir"
        with patch.object(Path, "mkdir", side_effect=OSError("Read-only file system")):
            res = check_anti_loop("view_file", {"AbsolutePath": "/progress.md"}, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

    # 6. CLI Main Contract
    def test_cli_main_peer_heartbeat(self):
        """anti_loop_main processes peer heartbeat inspection payload via stdin and outputs allow."""
        payload = {
            "conversationId": "cli-heartbeat-conv",
            "toolCall": {
                "name": "view_file",
                "args": {"AbsolutePath": "/workspace/.agents/teamwork/worker_1/progress.md"},
            },
        }

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")

    def test_cli_main_manage_task_advisory(self):
        """anti_loop_main processes manage_task status payload and outputs allow with advisory reason."""
        payload = {
            "conversationId": "cli-manage-task-conv",
            "toolCall": {
                "name": "manage_task",
                "args": {"Action": "status", "TaskId": "task-99"},
            },
        }

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")
                self.assertIn("Advisory: Background tasks notify reactively", out.get("reason", ""))


class TestCoordinationExemptionIssue41(unittest.TestCase):
    """
    Unit tests for Issue #41: Anti-Loop Coordination Exemption.
    Ensures peer heartbeat and coordination files (.agents/teamwork/, .agents/ledger/,
    progress.md, dispatch.md, briefing.md, handoff.md, task.md, obligations.json)
    are exempted from sliding-window and consecutive loop denials.
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_progress_md_10_consecutive_denials_zero(self):
        """Reading progress.md 10 times consecutively produces 0 denials."""
        conv_id = "test-issue41-progress-10"
        tool_args = {"AbsolutePath": "/workspace/progress.md"}

        for i in range(10):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"Iteration {i + 1} of progress.md was unexpectedly denied: {res}",
            )

    def test_ledger_obligations_json_10_consecutive_denials_zero(self):
        """Reading .agents/ledger/obligations.json 10 times consecutively produces 0 denials."""
        conv_id = "test-issue41-ledger-obligations-10"
        tool_args = {"AbsolutePath": "/workspace/.agents/ledger/obligations.json"}

        for i in range(10):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"Iteration {i + 1} of obligations.json was unexpectedly denied: {res}",
            )

    def test_teamwork_paths_10_consecutive_denials_zero(self):
        """Reading .agents/teamwork/ paths 10 times produces 0 denials."""
        conv_id = "test-issue41-teamwork-10"
        tool_args = {"AbsolutePath": "/workspace/.agents/teamwork/worker_1/custom_state.yaml"}

        for i in range(10):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"Iteration {i + 1} of teamwork file was unexpectedly denied: {res}",
            )

    def test_path_format_invariance(self):
        """Relative, absolute, canonical paths with forward or backslashes work equally."""
        conv_id = "test-issue41-path-format-invariance"
        test_paths = [
            # Relative paths
            "progress.md",
            ".agents/teamwork/task.md",
            ".agents/ledger/obligations.json",
            # Absolute paths
            "/home/user/workspace/progress.md",
            "/home/user/workspace/.agents/teamwork/dispatch.md",
            "/home/user/workspace/.agents/ledger/obligations.json",
            # Windows-style backslash paths
            r".agents\teamwork\task.md",
            r".agents\ledger\obligations.json",
            r"C:\workspace\progress.md",
            r"C:\workspace\.agents\teamwork\dispatch.md",
            r"C:\workspace\.agents\ledger\obligations.json",
        ]

        for path_str in test_paths:
            # Calling 5 times consecutively for each path must never trigger denial
            for i in range(5):
                res = check_anti_loop(
                    "view_file",
                    {"AbsolutePath": path_str},
                    conv_id=f"{conv_id}-{hash(path_str)}",
                    state_dir=self.state_dir,
                )
                self.assertEqual(
                    res["decision"],
                    "allow",
                    f"Path '{path_str}' call {i + 1} unexpectedly denied: {res}",
                )

    def test_alternate_argument_names_recognized(self):
        """Alternate argument names (TargetFile, file_path, filePath, target_file, path) are recognized."""
        alt_keys = ("TargetFile", "file_path", "filePath", "target_file", "path")

        for key in alt_keys:
            conv_id = f"test-issue41-arg-{key}"
            tool_args = {key: "progress.md"}
            for i in range(5):
                res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(
                    res["decision"],
                    "allow",
                    f"Arg key '{key}' call {i + 1} was unexpectedly denied: {res}",
                )

        # Fallback when earlier keys are empty strings
        conv_id = "test-issue41-arg-fallback"
        tool_args = {"AbsolutePath": "", "Path": "   ", "target_file": ".agents/ledger/obligations.json"}
        for i in range(5):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        # Invalid or non-string argument types should not be exempted
        conv_id = "test-issue41-arg-invalid"
        invalid_args = {"AbsolutePath": 12345, "path": None}
        for _ in range(3):
            res = check_anti_loop("view_file", invalid_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")
        tripped = check_anti_loop("view_file", invalid_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(tripped["decision"], "deny")

    def test_case_insensitive_basename_checks(self):
        """Case-insensitive basename checks (DISPATCH.MD, Briefing.md, OBLIGATIONS.JSON, TASK.MD, Handoff.Md)."""
        cased_basenames = [
            "DISPATCH.MD",
            "Briefing.md",
            "OBLIGATIONS.JSON",
            "TASK.MD",
            "Handoff.Md",
            "progress.md",
        ]

        for bn in cased_basenames:
            conv_id = f"test-issue41-case-{bn}"
            tool_args = {"AbsolutePath": f"/workspace/{bn}"}
            for i in range(5):
                res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(
                    res["decision"],
                    "allow",
                    f"Basename '{bn}' call {i + 1} was unexpectedly denied: {res}",
                )

    def test_production_code_not_exempted(self):
        """Non-coordination source code files (harness/cli.py, /workspace/src/app/main.py) still trigger denials."""
        # Standard production files
        non_coord_files = [
            "harness/cli.py",
            "/workspace/src/app/main.py",
        ]

        for fpath in non_coord_files:
            conv_id = f"test-issue41-prod-{hash(fpath)}"
            tool_args = {"AbsolutePath": fpath}
            for _ in range(3):
                res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")
            tripped = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(tripped["decision"], "deny", f"File '{fpath}' should have tripped anti-loop")

        # Files matching coordination basename but located inside production dirs (harness/, src/, crates/, tests/)
        prod_coord_names = [
            "harness/progress.md",
            "/workspace/src/task.md",
            "/workspace/crates/core/obligations.json",
            "tests/dispatch.md",
        ]

        for fpath in prod_coord_names:
            conv_id = f"test-issue41-prod-coord-{hash(fpath)}"
            tool_args = {"AbsolutePath": fpath}
            for _ in range(3):
                res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")
            tripped = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                tripped["decision"],
                "deny",
                f"Production file with coordination basename '{fpath}' must NOT be exempted",
            )

        # Ensure repo name 'psl-agy-harness' is NOT matched as 'harness/'
        conv_id = "test-issue41-repo-name-not-harness"
        repo_coord_file = "/home/dev/Dev/psl-agy-harness/progress.md"
        tool_args = {"AbsolutePath": repo_coord_file}
        for i in range(10):
            res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                res["decision"],
                "allow",
                f"psl-agy-harness/progress.md iteration {i + 1} was incorrectly denied: {res}",
            )

    def test_non_exact_basenames_not_exempted(self):
        """Files whose basenames merely end with coordination suffixes (e.g., subtask.md) are not exempted."""
        non_exact_files = [
            "/workspace/subtask.md",
            "/workspace/maintask.md",
            "/workspace/myprogress.md",
        ]
        for fpath in non_exact_files:
            conv_id = f"test-issue41-non-exact-{hash(fpath)}"
            tool_args = {"AbsolutePath": fpath}
            for _ in range(3):
                res = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")
            tripped = check_anti_loop("view_file", tool_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(
                tripped["decision"],
                "deny",
                f"Non-exact basename '{fpath}' should not be exempted from anti-loop",
            )

    def test_cli_main_coalesces_none_payload_fields(self):
        """CLI main safely handles None toolCall or None args without raising AttributeError."""
        # toolCall is None
        payload_none_call = {
            "conversationId": "cli-none-call",
            "toolCall": None,
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload_none_call))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")

        # toolCall.args is None
        payload_none_args = {
            "conversationId": "cli-none-args",
            "toolCall": {
                "name": "view_file",
                "args": None,
            },
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload_none_args))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")

        # Coordination file passed via alternate key
        payload_coord_alt_key = {
            "conversationId": "cli-coord-alt-key",
            "toolCall": {
                "name": "view_file",
                "args": {"target_file": ".agents/ledger/obligations.json"},
            },
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload_coord_alt_key))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                anti_loop_main()
                out = json.loads(mock_out.getvalue().strip())
                self.assertEqual(out["decision"], "allow")


class TestAntiLoopReaHarmonization(unittest.TestCase):
    """Hermetic unit tests validating REA cleanroom anti-loop harmonization (Milestone 4)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_spec_file_elevated_sliding_window_quota(self):
        """Cleanroom spec files allow up to 8 calls within a 15-call sliding window."""
        conv_id = "test-spec-elevated"
        spec_args = {"AbsolutePath": "/workspace/docs/specs/architecture.md"}
        other_args = {"AbsolutePath": "/workspace/src/utils.py"}

        # Alternate spec calls with another call to avoid consecutive repeat denial
        for i in range(8):
            res_spec = check_anti_loop("view_file", spec_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res_spec["decision"], "allow", f"Spec call {i+1} was unexpectedly denied")
            # Interleaving call
            if i < 7:
                res_other = check_anti_loop("view_file", {**other_args, "Call": i}, conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res_other["decision"], "allow")

    def test_spec_file_denies_on_9th_call_in_window(self):
        """9th inspection of the same cleanroom spec within 15 calls is denied."""
        conv_id = "test-spec-exceeded"
        spec_args = {"AbsolutePath": "/workspace/docs/specs/architecture.md"}

        # Interleave 6 other calls so total window (14 history + 1 proposed = 15) contains 9 spec calls
        for i in range(8):
            res = check_anti_loop("view_file", spec_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")
            if i < 6:
                check_anti_loop("run_command", {"CommandLine": f"echo {i}"}, conv_id=conv_id, state_dir=self.state_dir)

        # 9th call within the 15-call window must be denied
        res_9th = check_anti_loop("view_file", spec_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_9th["decision"], "deny")
        self.assertIn("[AGYIS ANTI-LOOP]", res_9th["reason"])
        self.assertIn("threshold is 8", res_9th["reason"])

    def test_spec_file_preserves_consecutive_repeat_denial(self):
        """Cleanroom spec files are NOT given blanket immunity: 4 consecutive calls deny on 4th."""
        conv_id = "test-spec-consecutive"
        spec_args = {"AbsolutePath": "/workspace/docs/specs/contract.md"}

        # 3 calls allowed
        for _ in range(3):
            res = check_anti_loop("view_file", spec_args, conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(res["decision"], "allow")

        # 4th identical consecutive call is denied
        res_4th = check_anti_loop("view_file", spec_args, conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res_4th["decision"], "deny")
        self.assertIn("identical consecutive executions", res_4th["reason"])

    def test_rea_cleanroom_verification_commands_reset_counters(self):
        """Cleanroom verification commands (rea verify, rea verify-reconstruction, agyis verify) reset test counters."""
        from harness.hooks.anti_loop_hook import _is_test_verification_command
        commands = [
            {"name": "run_command", "args": {"CommandLine": "rea verify"}},
            {"name": "run_command", "args": {"CommandLine": "rea verify-reconstruction"}},
            {"name": "run_command", "args": {"CommandLine": "rea test"}},
            {"name": "run_command", "args": {"CommandLine": "agyis verify"}},
            {"name": "run_command", "args": {"CommandLine": "./agyis verify --spec"}},
            {"name": "run_command", "args": {"CommandLine": "python3 -m harness.cli verify"}},
        ]
        for cmd_sig in commands:
            self.assertTrue(_is_test_verification_command(cmd_sig), f"Expected verification recognition for: {cmd_sig}")

    def test_mcp_readonly_observation_and_mutating_bounds(self):
        """Read-only MCP observation tools get 10-call window & 4-cycle budget; consecutive=3 & mutating=4/cycle=2 stay strict."""
        ro_cases = [(("call_mcp_tool", {"ServerName": "agyis", "ToolName": s})) for s in ("fleet_status", "fleet_read", "get_watchtower_state", "get_issue", "list_pages", "inspect_dom", "read_query", "search_code", "query_db", "query-docs", "resolve-library-id", "check_health", "health_report", "verify_state")] + [(d, {}) for d in ("mcp_agyis-harness_fleet_status", "mcp_agyis_harness_fleet_read", "mcp_fleet_status", "mcp_context7_query-docs", "mcp_context7_resolve-library-id", "mcp_google_workspace_search_gmail_messages")]
        mut_cases = [("call_mcp_tool", {"ToolName": s} if s else {}) for s in ("fleet_add", "fleet_kill", "fleet_post", "fleet_land", "fleet_plan", "fleet_init_session", "click", "type_text", "write_file", "delete_file", "create_issue", "edit_file", "", "get_")] + [(d, {}) for d in ("mcp_agyis_fleet_add", "mcp_cua-driver_click", "mcp_read_server_delete_file", "mcp_fs_write_get_config")]
        self.assertTrue(all(_is_mcp_readonly_observation(t, a) for t, a in ro_cases))
        self.assertFalse(any(_is_mcp_readonly_observation(t, a) for t, a in mut_cases))
        chk = lambda n, a, c: check_anti_loop(n, a, conv_id=c, state_dir=self.state_dir)
        ro_st, ro_rd = {"ServerName": "agyis", "ToolName": "fleet_status"}, {"ServerName": "agyis", "ToolName": "fleet_read", "Arguments": {"since": 1}}
        self.assertEqual([chk("call_mcp_tool", ro_st, "mcp-consec")["decision"] for _ in range(3)], ["allow"] * 3)
        d_con = chk("call_mcp_tool", ro_st, "mcp-consec")
        self.assertEqual((d_con["decision"], "identical consecutive executions" in d_con["reason"]), ("deny", True))
        for idx, (tn, ta) in enumerate((("call_mcp_tool", ro_st), ("mcp_agyis_fleet_read", {"since": 1}))):
            for i in range(MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS):
                self.assertEqual(chk(tn, ta, f"mcp-ro-{idx}")["decision"], "allow")
                if i % 3 == 2:
                    chk("run_command", {"CommandLine": f"echo step-{i}"}, f"mcp-ro-{idx}")
            d_ro = chk(tn, ta, f"mcp-ro-{idx}")
            self.assertEqual((d_ro["decision"], f"threshold is {MAX_SWARM_OBSERVATION_FREQUENCY_REPEATS}" in d_ro["reason"]), ("deny", True))
        for m_tool in ("fleet_add", "fleet_kill", "fleet_post", "fleet_land", "click", "write_file", "delete_file"):
            cid, m_args = f"mcp-mut-{m_tool}", {"ServerName": "agyis", "ToolName": m_tool}
            self.assertEqual([(chk("call_mcp_tool", m_args, cid)["decision"], chk("run_command", {"CommandLine": f"echo u-{i}"}, cid)["decision"]) for i in range(3)], [("allow", "allow")] * 3)
            d_m = chk("call_mcp_tool", m_args, cid)
            self.assertEqual((d_m["decision"], "threshold is 4" in d_m["reason"]), ("deny", True))
        self.assertEqual([(chk("call_mcp_tool", ro_st, "mcp-rcyc")["decision"], chk("call_mcp_tool", ro_rd, "mcp-rcyc")["decision"]) for _ in range(OBSERVATION_CYCLE_MIN_REPEATS - 1)], [("allow", "allow")] * (OBSERVATION_CYCLE_MIN_REPEATS - 1))
        d_rc = (chk("call_mcp_tool", ro_st, "mcp-rcyc"), chk("call_mcp_tool", ro_rd, "mcp-rcyc"))
        self.assertEqual((d_rc[0]["decision"], d_rc[1]["decision"], f"repeating >= {OBSERVATION_CYCLE_MIN_REPEATS} consecutive cycles" in d_rc[1]["reason"]), ("allow", "deny", True))
        m_post = {"ServerName": "agyis", "ToolName": "fleet_post", "Arguments": {"text": "hi"}}
        m_res = [chk("call_mcp_tool", a, "mcp-mcyc") for a in (m_post, ro_rd, m_post, ro_rd)]
        self.assertEqual(([r["decision"] for r in m_res], "repeating >= 2 consecutive cycles" in m_res[-1]["reason"]), (["allow", "allow", "allow", "deny"], True))


if __name__ == "__main__":
    unittest.main()
