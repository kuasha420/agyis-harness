# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for GUI systemd service units, checkpoint partitioning, and 4-row context bar/inspector (split from test_gui.py).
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


class TestGUISystemdService(unittest.TestCase):
    """Tests systemd user path and service management for 'agyis gui --service'."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.unit_dir = Path(self.temp_dir.name) / "systemd" / "user"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_generate_gui_systemd_units_content(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XDG_CONFIG_HOME", None)
            path_unit = generate_gui_systemd_path_unit()
        self.assertIn("PathChanged=%h/.config/Antigravity/DevToolsActivePort", path_unit)
        self.assertIn("Unit=antigravity-trajectory.service", path_unit)

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/custom-xdg"}, clear=False):
            xdg_path_unit = generate_gui_systemd_path_unit()
        self.assertIn("PathChanged=/tmp/custom-xdg/Antigravity/DevToolsActivePort", xdg_path_unit)

        service_unit = generate_gui_systemd_service_unit(working_dir="/tmp/agyis-work")
        self.assertIn("WorkingDirectory=/tmp/agyis-work\n", service_unit)
        self.assertNotIn('WorkingDirectory="/tmp/agyis-work"', service_unit)
        self.assertIn("MemoryHigh=512M", service_unit)
        self.assertIn("MemoryMax=1G", service_unit)
        self.assertIn("gui --no-popup --wait 15.0", service_unit)

    @patch("harness.commands.gui._run_gui_systemctl")
    def test_handle_gui_service_lifecycle(self, mock_systemctl: MagicMock) -> None:
        mock_systemctl.return_value = MagicMock(returncode=0, stdout="active", stderr="")

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            # 1. Install (including into a non-existent nested unit_dir to verify mkdir)
            nested_unit_dir = self.unit_dir / "nested" / "systemd"
            self.assertEqual(handle_gui_service_command(action="install", unit_dir=nested_unit_dir), 0)
            self.assertTrue((nested_unit_dir / "antigravity-trajectory.path").exists())

            code = handle_gui_service_command(action="install", unit_dir=self.unit_dir)
            self.assertEqual(code, 0)
            path_file = self.unit_dir / "antigravity-trajectory.path"
            service_file = self.unit_dir / "antigravity-trajectory.service"
            self.assertTrue(path_file.exists())
            self.assertTrue(service_file.exists())

            # 2. Status
            code_status = handle_gui_service_command(action="status", unit_dir=self.unit_dir)
            self.assertEqual(code_status, 0)

            # 3. Start
            code_start = handle_gui_service_command(action="start", unit_dir=self.unit_dir)
            self.assertEqual(code_start, 0)

            # 4. Stop
            code_stop = handle_gui_service_command(action="stop", unit_dir=self.unit_dir)
            self.assertEqual(code_stop, 0)

            # 4b. Restart (stop -> daemon-reload -> start)
            mock_systemctl.reset_mock()
            code_restart = handle_gui_service_command(action="restart", unit_dir=self.unit_dir)
            self.assertEqual(code_restart, 0)
            restart_cmds = [c.args[0] for c in mock_systemctl.call_args_list]
            self.assertEqual(
                restart_cmds,
                [
                    ["stop", "antigravity-trajectory.path"],
                    ["daemon-reload"],
                    ["start", "antigravity-trajectory.path"],
                ],
            )

            # 5. Uninstall
            code_uninstall = handle_gui_service_command(action="uninstall", unit_dir=self.unit_dir)
            self.assertEqual(code_uninstall, 0)
            self.assertFalse(path_file.exists())
            self.assertFalse(service_file.exists())

    def test_handle_gui_service_status_when_not_installed(self) -> None:
        empty_dir = Path(self.temp_dir.name) / "empty"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = handle_gui_service_command(action="status", unit_dir=empty_dir)
        self.assertEqual(code, 1)

    @patch("harness.commands.gui._run_gui_systemctl")
    def test_handle_gui_service_fails_when_systemctl_fails(self, mock_systemctl: MagicMock) -> None:
        mock_systemctl.return_value = MagicMock(returncode=1, stdout="", stderr="Access denied")
        # Install should fail and return 1 when systemctl fails
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = handle_gui_service_command(action="install", unit_dir=self.unit_dir)
        self.assertEqual(code, 1)

    @patch("shutil.which")
    def test_handle_gui_service_fails_when_systemctl_missing(self, mock_which: MagicMock) -> None:
        mock_which.return_value = None
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = handle_gui_service_command(action="install", unit_dir=self.unit_dir)
        self.assertEqual(code, 1)

    def test_cli_parser_gui_service_option(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["gui", "--service", "install"])
        self.assertEqual(args.service, "install")

        args_status = parser.parse_args(["gui", "--service", "status"])
        self.assertEqual(args_status.service, "status")

        args_restart = parser.parse_args(["gui", "--service", "restart"])
        self.assertEqual(args_restart.service, "restart")

    def test_handle_gui_service_restart_when_not_installed(self) -> None:
        empty_dir = Path(self.temp_dir.name) / "empty-restart"
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = handle_gui_service_command(action="restart", unit_dir=empty_dir)
        self.assertEqual(code, 1)


class TestCheckpointPartitioning(unittest.TestCase):
    """Tests disjoint Option B trajectory partitioning into checkpoint windows (ADR-014 / PSL-INV-007)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create_convo_transcript(self, convo_id: str, steps: list[dict]) -> None:
        log_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        t_file = log_dir / "transcript.jsonl"
        with open(t_file, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

    def test_checkpoint_partitioning_no_checkpoints(self) -> None:
        convo_id = "convo-no-cp"
        steps = [{"source": "user", "content": f"msg {i}"} for i in range(5)]
        self._create_convo_transcript(convo_id, steps)

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        checkpoints = data.get("checkpoints", [])
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual(checkpoints[0]["checkpoint_index"], 0)
        self.assertEqual(checkpoints[0]["start_index"], 0)
        self.assertEqual(checkpoints[0]["end_index"], 4)
        self.assertEqual(checkpoints[0]["step_count"], 5)
        self.assertFalse(checkpoints[0]["has_checkpoint"])
        self.assertEqual(checkpoints[0]["summary"], "Initial Trajectory")
        self.assertEqual(data["checkpoint_index"], 0)
        self.assertEqual(data["checkpoint_steps"], 5)

    def test_checkpoint_partitioning_single_checkpoint(self) -> None:
        convo_id = "convo-single-cp"
        steps = []
        for i in range(10):
            if i == 4:
                steps.append({"type": "CHECKPOINT", "compaction_summary": "Compacted at 4"})
            else:
                steps.append({"source": "model", "content": f"Step {i}"})
        self._create_convo_transcript(convo_id, steps)

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        checkpoints = data.get("checkpoints", [])
        self.assertEqual(len(checkpoints), 2)

        # Window 0: steps 0..3 (disjoint pre-checkpoint Initial Trajectory)
        self.assertEqual(checkpoints[0]["checkpoint_index"], 0)
        self.assertEqual(checkpoints[0]["start_index"], 0)
        self.assertEqual(checkpoints[0]["end_index"], 3)
        self.assertEqual(checkpoints[0]["step_count"], 4)
        self.assertFalse(checkpoints[0]["has_checkpoint"])
        self.assertEqual(checkpoints[0]["summary"], "Initial Trajectory")

        # Window 1: steps 4..9 (checkpoint c0..N-1)
        self.assertEqual(checkpoints[1]["checkpoint_index"], 1)
        self.assertEqual(checkpoints[1]["start_index"], 4)
        self.assertEqual(checkpoints[1]["end_index"], 9)
        self.assertEqual(checkpoints[1]["step_count"], 6)
        self.assertTrue(checkpoints[1]["has_checkpoint"])
        self.assertEqual(checkpoints[1]["summary"], "Compacted at 4")
        self.assertEqual(data["checkpoint_index"], 1)
        self.assertEqual(data["checkpoint_steps"], 6)

    def test_checkpoint_partitioning_multiple_checkpoints(self) -> None:
        convo_id = "convo-multi-cp"
        steps = []
        for i in range(12):
            if i == 3:
                steps.append({"type": "CHECKPOINT", "compaction_summary": "First summary"})
            elif i == 7:
                steps.append({"type": "CHECKPOINT", "compaction_summary": "Second summary"})
            else:
                steps.append({"source": "model", "content": f"Step {i}"})
        self._create_convo_transcript(convo_id, steps)

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        checkpoints = data.get("checkpoints", [])
        self.assertEqual(len(checkpoints), 3)

        self.assertEqual((checkpoints[0]["start_index"], checkpoints[0]["end_index"]), (0, 2))
        self.assertEqual(checkpoints[0]["step_count"], 3)
        self.assertFalse(checkpoints[0]["has_checkpoint"])
        self.assertEqual(checkpoints[0]["summary"], "Initial Trajectory")

        self.assertEqual((checkpoints[1]["start_index"], checkpoints[1]["end_index"]), (3, 6))
        self.assertEqual(checkpoints[1]["step_count"], 4)
        self.assertTrue(checkpoints[1]["has_checkpoint"])
        self.assertEqual(checkpoints[1]["summary"], "First summary")

        self.assertEqual((checkpoints[2]["start_index"], checkpoints[2]["end_index"]), (7, 11))
        self.assertEqual(checkpoints[2]["step_count"], 5)
        self.assertTrue(checkpoints[2]["has_checkpoint"])
        self.assertEqual(checkpoints[2]["summary"], "Second summary")

    def test_checkpoint_partitioning_first_step_checkpoint(self) -> None:
        convo_id = "convo-first-cp"
        steps = [
            {"type": "CHECKPOINT", "compaction_summary": "Compacted at start"},
            {"source": "user", "content": "msg 1"},
            {"source": "model", "content": "reply 2"},
        ]
        self._create_convo_transcript(convo_id, steps)

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        checkpoints = data.get("checkpoints", [])
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual((checkpoints[0]["start_index"], checkpoints[0]["end_index"]), (0, 2))
        self.assertEqual(checkpoints[0]["step_count"], 3)
        self.assertTrue(checkpoints[0]["has_checkpoint"])
        self.assertEqual(checkpoints[0]["summary"], "Compacted at start")
        self.assertEqual(data["checkpoint_index"], 0)

    def test_checkpoint_partitioning_last_step_checkpoint(self) -> None:
        convo_id = "convo-last-cp"
        steps = []
        for i in range(5):
            if i == 4:
                steps.append({"type": "CHECKPOINT", "compaction_summary": "Summary at end"})
            else:
                steps.append({"source": "user", "content": f"msg {i}"})
        self._create_convo_transcript(convo_id, steps)

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        checkpoints = data.get("checkpoints", [])
        self.assertEqual(len(checkpoints), 2)
        self.assertEqual((checkpoints[0]["start_index"], checkpoints[0]["end_index"]), (0, 3))
        self.assertEqual(checkpoints[0]["step_count"], 4)
        self.assertFalse(checkpoints[0]["has_checkpoint"])
        self.assertEqual((checkpoints[1]["start_index"], checkpoints[1]["end_index"]), (4, 4))
        self.assertEqual(checkpoints[1]["step_count"], 1)
        self.assertTrue(checkpoints[1]["has_checkpoint"])
        self.assertEqual(checkpoints[1]["summary"], "Summary at end")
        self.assertEqual(data["checkpoint_index"], 1)

    def test_checkpoint_partitioning_empty(self) -> None:
        convo_id = "convo-empty"
        self._create_convo_transcript(convo_id, [])

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        self.assertEqual(data.get("checkpoints", []), [])
        self.assertEqual(data["checkpoint_index"], 0)


class TestDynamic4RowContextBarAndPrettifiedInspector(unittest.TestCase):
    """Tests dynamic 4-row 64k context bar and upgraded markdown inspector in HUD script."""

    def test_hud_script_contains_dynamic_4_row_logic(self) -> None:
        sample_data = {
            "conversation_id": "test-4row",
            "steps": [
                {"step_index": 0, "type": "USER_INPUT", "tokens": 4000, "content": "Hello"},
                {"step_index": 1, "type": "MODEL_OUTPUT", "tokens": 12000, "content": "World"},
            ],
            "max_context_tokens": 256000,
            "checkpoints": [
                {"checkpoint_index": 0, "start_index": 0, "end_index": 1, "step_count": 2, "has_checkpoint": False, "summary": "Initial"}
            ],
        }
        script = build_trajectory_hud_script(
            convo_id="test-4row",
            trajectory_data=sample_data,
            conversations=[],
            open_view=True,
            toggle=False,
        )

        # 4-row dynamic calculation & capacity definitions
        self.assertIn("ROW_CAPACITY = Math.max(64000, Math.ceil(maxTokens / 4))", script)
        self.assertIn("Math.min(4, Math.max(1, Math.ceil(activeTokensSum / ROW_CAPACITY)))", script)
        self.assertIn("agyis-context-row-wrap", script)
        self.assertIn("agyis-context-row-label", script)
        self.assertIn("agyis-context-row-track", script)
        self.assertIn("Math.round((rIdx * ROW_CAPACITY) / 1000)", script)

    def test_hud_script_contains_checkpoint_switcher(self) -> None:
        sample_data = {"conversation_id": "test-cp", "steps": []}
        script = build_trajectory_hud_script("test-cp", sample_data, [], open_view=True)

        self.assertIn("agyis-checkpoint-prev", script)
        self.assertIn("agyis-checkpoint-next", script)
        self.assertIn("Prev Checkpoint", script)
        self.assertIn("Next Checkpoint", script)

    def test_hud_script_contains_pagination_and_debouncing(self) -> None:
        sample_data = {"conversation_id": "test-page", "steps": []}
        script = build_trajectory_hud_script("test-page", sample_data, [], open_view=True)

        self.assertIn("pageSize = 50", script)
        self.assertIn("agyis-page-prev", script)
        self.assertIn("agyis-page-next", script)
        self.assertIn("agyis-page-jump-selected", script)
        self.assertIn("searchDebounceTimer", script)
        self.assertIn("setTimeout", script)
        self.assertIn("150", script)

    def test_hud_script_contains_sync_to_latest_state(self) -> None:
        """BUILD-TOGGLE-LATEST-CHECKPOINT-STEP-PAGE-001: Assert syncToLatestState exists and is called across entrypoints."""
        sample_data = {
            "conversation_id": "test-sync-latest",
            "steps": [{"step_index": i, "type": "USER_PROMPT"} for i in range(105)],
            "checkpoints": [
                {"checkpoint_index": 0, "start_index": 0, "end_index": 49},
                {"checkpoint_index": 1, "start_index": 50, "end_index": 99},
                {"checkpoint_index": 2, "start_index": 100, "end_index": 104},
            ],
        }
        script = build_trajectory_hud_script("test-sync-latest", sample_data, [], open_view=True, toggle=True)

        # 1. Assert helper function is defined
        self.assertIn("function syncToLatestState(state)", script)
        self.assertIn("state.activeCheckpointIndex = checkpoints.length > 0 ? checkpoints.length - 1 : -1;", script)
        self.assertIn("state.selectedIndex = Math.max(0, steps.length - 1);", script)
        self.assertIn("const totalPages = Math.max(1, Math.ceil(totalSteps / pageSize));", script)
        self.assertIn("state.tablePage = totalPages - 1;", script)

        # 2. Assert toggle branch calls syncToLatestState
        self.assertIn("if (existingHud && isToggle)", script)
        self.assertIn("syncToLatestState(state);", script)
        self.assertIn("if (typeof renderHud === \"function\") renderHud();", script)

        # 3. Assert initial state initialization sets latest checkpoint, step, and table page and syncs
        self.assertIn("window.__agyis_hud_state = {", script)
        self.assertIn("activeCheckpointIndex: checkpoints.length > 0 ? checkpoints.length - 1 : -1,", script)
        self.assertIn("tablePage: Math.max(0, Math.ceil(steps.length / 50) - 1),", script)
        self.assertIn("syncToLatestState(window.__agyis_hud_state);", script)

        # 4. Assert __agyis_hud_load_convo calls syncToLatestState(state)
        self.assertIn("window.__agyis_hud_load_convo", script)
        self.assertIn("syncToLatestState(state);", script)

        # 5. Assert hotkey listener syncs to latest state
        self.assertIn("window.__agyis_hud_active_listener", script)

        # 6. Assert scrollIntoView on selected step element and display timing
        self.assertIn("selEl.scrollIntoView({ block: \"nearest\" })", script)
        # Verify display timing: display flex is set before scrollIntoView
        display_pos = script.find('existingHud.style.display = isHidden ? "flex" : "none";')
        scroll_pos = script.find('selEl.scrollIntoView({ block: "nearest" });')
        self.assertTrue(display_pos != -1 and scroll_pos != -1 and display_pos < scroll_pos)

    def test_sync_to_latest_state_node_evaluation(self) -> None:
        """BUILD-TOGGLE-LATEST-CHECKPOINT-STEP-PAGE-001: Execute real hud_utils.js syncToLatestState in node."""
        import subprocess

        utils_js = importlib.resources.files("harness.gui.assets").joinpath("hud_utils.js").read_text(encoding="utf-8")
        js_harness = (
            "global.window = {};\n"
            + utils_js
            + """
        const cases = [
            { currentData: { steps: [], checkpoints: [] } },
            { currentData: { steps: new Array(30).fill({}), checkpoints: [{ checkpoint_index: 0 }] } },
            { currentData: { steps: new Array(50).fill({}), checkpoints: [{ checkpoint_index: 0 }] } },
            { currentData: { steps: new Array(51).fill({}), checkpoints: [{ checkpoint_index: 0 }, { checkpoint_index: 1 }] } },
            { currentData: { steps: new Array(220).fill({}), checkpoints: [{ checkpoint_index: 0 }, { checkpoint_index: 1 }, { checkpoint_index: 2 }] } }
        ];

        const results = cases.map(st => {
            window.__agyis_utils.syncToLatestState(st);
            return {
                activeCheckpointIndex: st.activeCheckpointIndex,
                selectedIndex: st.selectedIndex,
                tablePage: st.tablePage,
                timelinePage: st.timelinePage
            };
        });

        console.log(JSON.stringify(results));
        """
        )
        try:
            res = subprocess.run(["node", "-e", js_harness], capture_output=True, text=True, check=True)
            results = json.loads(res.stdout.strip())
            self.assertEqual(results[0], {"activeCheckpointIndex": -1, "selectedIndex": 0, "tablePage": 0, "timelinePage": 0})
            self.assertEqual(results[1], {"activeCheckpointIndex": 0, "selectedIndex": 29, "tablePage": 0, "timelinePage": 0})
            self.assertEqual(results[2], {"activeCheckpointIndex": 0, "selectedIndex": 49, "tablePage": 0, "timelinePage": 0})
            self.assertEqual(results[3], {"activeCheckpointIndex": 1, "selectedIndex": 50, "tablePage": 1, "timelinePage": 0})
            self.assertEqual(results[4], {"activeCheckpointIndex": 2, "selectedIndex": 219, "tablePage": 4, "timelinePage": 1})
        except FileNotFoundError:
            pass

    def test_hud_script_contains_prettified_inspector_features(self) -> None:
        sample_data = {"conversation_id": "test-insp", "steps": []}
        script = build_trajectory_hud_script("test-insp", sample_data, [], open_view=True)

        # Thought Process disclosure block
        self.assertIn("Thought Process", script)
        self.assertIn("agyis-thinking-block", script)
        # XML Callouts
        self.assertIn("agyis-xml-callout", script)
        self.assertIn("USER_REQUEST", script)
        self.assertIn("CONTEXT_SUMMARY", script)
        self.assertIn("SYSTEM_MESSAGE", script)
        # GitHub Alerts
        self.assertIn("agyis-github-alert", script)
        self.assertIn("NOTE", script)
        self.assertIn("WARNING", script)
        # Code Copy Buttons & JSON parsing
        self.assertIn("agyis-copy-code-btn", script)
        self.assertIn("JSON.parse", script)

    def test_hud_script_cleanroom_parity_features(self) -> None:
        sample_data = {
            "conversation_id": "test-parity",
            "steps": [
                {
                    "step_index": 0,
                    "type": "RUN_COMMAND",
                    "command": "python3 test.py",
                    "exitCode": 0,
                    "output": "PASS",
                },
                {
                    "step_index": 1,
                    "type": "CHECKPOINT",
                    "sessionSummary": "Compacted 10k tokens",
                    "cacheReadTokens": 10000,
                    "checkpointInputTokens": 2000,
                },
            ],
            "system_prompt_slices": [
                {"name": "Identity", "tokens": 400, "color": "#6366f1"},
                {"name": "Guidelines", "tokens": 300, "color": "#e879f9"},
            ],
            "tool_def_slices": [
                {"name": "Filesystem Tools", "tokens": 200, "color": "#06b6d4"},
                {"name": "Terminal Tools", "tokens": 150, "color": "#0891b2"},
            ],
        }
        script = build_trajectory_hud_script("test-parity", sample_data, [], open_view=True)

        # Context Window Granular Slices
        self.assertIn("system_prompt_slices", script)
        self.assertIn("tool_def_slices", script)
        self.assertIn("Filesystem Tools", script)
        self.assertIn("Terminal Tools", script)
        self.assertIn("#06b6d4", script)
        self.assertIn("#0891b2", script)

        # Step Inspector Specialized Cards
        self.assertIn("agyis-terminal-card", script)
        self.assertIn("agyis-file-card", script)
        self.assertIn("agyis-diff-card", script)
        self.assertIn("agyis-subagent-card", script)
        self.assertIn("agyis-checkpoint-card", script)
        self.assertIn("Compaction Checkpoint", script)
        self.assertIn("Jump to Previous Checkpoint", script)
        self.assertIn("agyis-jump-prev-checkpoint", script)

        # Timing Header Guard
        self.assertIn("isModelStep && totalDurationMs > 0", script)

        # Invocation & Execution Polish
        self.assertIn("No tool calls executed in this step", script)
        self.assertIn("Status Transitions", script)
        self.assertIn("Model Usage Metrics", script)

if __name__ == "__main__":
    unittest.main()
