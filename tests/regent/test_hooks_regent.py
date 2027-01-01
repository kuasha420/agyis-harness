# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Agyis Harness ADR-037 Regent hook guards & role pinning."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from harness.hooks.anti_loop_classifiers import _is_regent_readonly_observation
from harness.hooks.anti_loop_hook import (
    MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS,
    check_anti_loop,
)
from harness.hooks.drift_auditor import (
    check_auditor_write_block,
    check_crosstalk_role_guard,
)
from harness.hooks.output_compactor_hook import (
    MAX_OUTPUT_CHARS,
    RE_CLI_MAX_OUTPUT_CHARS,
    process_payload,
)
from harness.hooks.role_pinning import (
    classify_agent_role_details,
    save_sticky_role_state,
)
from harness.trajectory.health import ROLE_FORENSIC_AUDITOR, normalize_role_str


class TestRegentAntiLoop(unittest.TestCase):
    """Tests F3: read-only Regent probe budget and wakeup cycle exemptions."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_classifier_accepts_only_readonly_regent_verbs(self) -> None:
        for cmd in (
            "agyis regent probe",
            "agyis regent status --json",
            "./agyis regent ledger --tail 20",
            "python3 -m harness.cli regent brief",
            "python3 -m harness.cli regent probe --cid abc",
        ):
            with self.subTest(cmd=cmd):
                self.assertTrue(_is_regent_readonly_observation("run_command", {"CommandLine": cmd}))

        for cmd in (
            "agyis regent steer --cid abc --msg hi",
            "agyis regent watch --interval 300",
            "agyis regent arm",
            "agyis regent disarm",
            "agyis regent retire",
            "agyis regent probe && agyis regent steer --cid abc",
            "agyis regent probe && rm -rf /tmp/foo",
            "agyis status",
        ):
            with self.subTest(cmd=cmd):
                self.assertFalse(_is_regent_readonly_observation("run_command", {"CommandLine": cmd}))

        self.assertFalse(
            _is_regent_readonly_observation("read_file", {"Path": "agyis regent probe"})
        )

    def test_sixteen_consecutive_regent_probes_allowed_then_denied(self) -> None:
        self.assertEqual(MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS, 16)
        args = {"CommandLine": "agyis regent probe --json"}
        for idx in range(MAX_REGENT_OBSERVATION_FREQUENCY_REPEATS):
            verdict = check_anti_loop(
                "run_command",
                args,
                conv_id="regent-budget",
                state_dir=self.state_dir,
            )
            self.assertEqual(verdict["decision"], "allow", msg=f"call {idx + 1} denied")

        blocked = check_anti_loop(
            "run_command",
            args,
            conv_id="regent-budget",
            state_dir=self.state_dir,
        )
        self.assertEqual(blocked["decision"], "deny")
        self.assertIn("ANTI-LOOP", blocked["reason"])

    def test_mutating_regent_steer_keeps_normal_anti_loop(self) -> None:
        args = {"CommandLine": "agyis regent steer --cid worker-1 --msg check"}
        decisions = [
            check_anti_loop("run_command", args, conv_id="regent-steer", state_dir=self.state_dir)["decision"]
            for _ in range(4)
        ]
        self.assertEqual(decisions[:3], ["allow", "allow", "allow"])
        self.assertEqual(decisions[3], "deny")

    def test_probe_schedule_period2_cycle_exempt(self) -> None:
        probe = ("run_command", {"CommandLine": "agyis regent probe"})
        sched = ("schedule", {"DurationSeconds": 300, "Prompt": "regent tick"})
        for cycle in range(5):
            for name, args in (probe, sched):
                verdict = check_anti_loop(name, args, conv_id="regent-p2", state_dir=self.state_dir)
                self.assertEqual(verdict["decision"], "allow", msg=f"cycle {cycle} {name} denied")

    def test_probe_focus_schedule_period3_cycle_exempt(self) -> None:
        probe = ("run_command", {"CommandLine": "python3 -m harness.cli regent status"})
        focus = ("update_focus", {"focus": "Monitoring overnight swarm"})
        sched = ("schedule", {"DurationSeconds": 300, "Prompt": "regent tick"})
        for cycle in range(4):
            for name, args in (probe, focus, sched):
                verdict = check_anti_loop(name, args, conv_id="regent-p3", state_dir=self.state_dir)
                self.assertEqual(verdict["decision"], "allow", msg=f"cycle {cycle} {name} denied")


class TestRegentOutputCompactor(unittest.TestCase):
    """Tests F4: Regent readonly CLI output gets 8192-char ceiling instead of 2048."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_regent_probe_5000_chars_preserved_and_9000_compacted(self) -> None:
        self.assertEqual(MAX_OUTPUT_CHARS, 2048)
        self.assertEqual(RE_CLI_MAX_OUTPUT_CHARS, 8192)

        body_5k = "BOARD_DELTA: ok\n" + ("COORD: active\n" * 356)
        self.assertGreater(len(body_5k), 4900)
        self.assertLess(len(body_5k), RE_CLI_MAX_OUTPUT_CHARS)
        rec_5k = process_payload(
            {
                "conversationId": "regent-compactor",
                "stepIdx": 1,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis regent probe"}},
                "output": body_5k,
            },
            state_dir=self.state_dir,
        )
        self.assertFalse(rec_5k["wasCompacted"])
        self.assertEqual(rec_5k["compactedOutput"], body_5k)

        body_9k = "HOT_WORKERS:\n" + ("worker-x status ok\n" * 480)
        self.assertGreater(len(body_9k), RE_CLI_MAX_OUTPUT_CHARS)
        rec_9k = process_payload(
            {
                "conversationId": "regent-compactor",
                "stepIdx": 2,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis regent probe"}},
                "output": body_9k,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_9k["wasCompacted"])

    def test_non_regent_command_still_capped_at_2048(self) -> None:
        body_3k = "x\n" * 1600
        self.assertGreater(len(body_3k), MAX_OUTPUT_CHARS)
        rec = process_payload(
            {
                "conversationId": "regent-compactor",
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hello"}},
                "output": body_3k,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec["wasCompacted"])


class TestRegentRoleAndZeroMutationFence(unittest.TestCase):
    """Tests Turn-0 [AGYIS-ROLE: regent], zero-mutation fence, and crosstalk exemption."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.ws_dir = self.state_dir / "repo"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_role_normalization_exact_and_no_theme_collision(self) -> None:
        for token in ("regent", "regent_governor", "regent-governor", "agyis_regent"):
            self.assertEqual(normalize_role_str(token), ROLE_FORENSIC_AUDITOR)
        self.assertIsNone(normalize_role_str("crimson_regent"))

    def test_turn0_regent_marker_pins_sticky_across_delegation_and_compaction(self) -> None:
        cid = "regent-cid-1001"
        role, meta = classify_agent_role_details(
            {
                "conversationId": cid,
                "prompt": "[AGYIS-ROLE: regent] Watch overnight swarm.",
            },
            conversation_id=cid,
            workspace_dir=self.ws_dir,
        )
        self.assertEqual(role, ROLE_FORENSIC_AUDITOR)
        self.assertEqual(meta["source"], "crosstalk_role")
        self.assertEqual(meta["crosstalk_role"], "regent")

        ckpt_dir = self.ws_dir / ".agents" / "artifacts" / "checkpoints" / cid
        save_sticky_role_state(
            ckpt_dir,
            {
                "conversation_id": cid,
                "pinned_role": ROLE_FORENSIC_AUDITOR,
                "role": ROLE_FORENSIC_AUDITOR,
                "agent_name": "regent",
                "source": "crosstalk_role",
                "sticky_origin": "crosstalk_role",
                "crosstalk_role": "regent",
                "has_delegated": True,
                "is_fallback": False,
            },
        )
        role_after, meta_after = classify_agent_role_details(
            {
                "conversationId": cid,
                "prompt": "Continue supervising.",
            },
            conversation_id=cid,
            workspace_dir=self.ws_dir,
            is_post_compaction=True,
        )
        self.assertEqual(role_after, ROLE_FORENSIC_AUDITOR)
        self.assertEqual(meta_after["crosstalk_role"], "regent")

    def test_regent_blocks_repo_mutations_allows_artifacts_scratch_and_crosstalk(self) -> None:
        repo_file = "/workspace/repo/harness/cli.py"
        for tool_name in ("edit_file", "write_file"):
            verdict = check_auditor_write_block(
                {
                    "conversationId": "regent-fence",
                    "role": "regent",
                    "toolCall": {
                        "name": tool_name,
                        "args": {"Path": repo_file},
                    },
                }
            )
            self.assertIsNotNone(verdict)
            self.assertEqual(verdict["decision"], "deny")

        mut_cmd = check_auditor_write_block(
            {
                "conversationId": "regent-fence",
                "role": "regent",
                "workspacePath": str(self.ws_dir),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "echo hi > harness/cli.py"},
                },
            }
        )
        self.assertIsNotNone(mut_cmd)
        self.assertEqual(mut_cmd["decision"], "deny")

        artifact_ok = check_auditor_write_block(
            {
                "conversationId": "regent-fence",
                "role": "regent",
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": "/home/user/.gemini/antigravity/brain/abc/regent_summary.md"},
                },
            }
        )
        self.assertIsNone(artifact_ok)

        scratch_ok = check_auditor_write_block(
            {
                "conversationId": "regent-fence",
                "role": "regent",
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": "/home/user/.gemini/antigravity/brain/abc/scratch/note.py"},
                },
            }
        )
        self.assertIsNone(scratch_ok)

        for cmd in (
            "agyis crosstalk send --to coord-1 --msg status",
            "agyis crosstalk handoff --to coord-1",
            "agyis regent steer --cid coord-1 --msg nudge",
            "agyis fleet post --msg checkpoint",
        ):
            with self.subTest(cmd=cmd):
                guard_res = check_crosstalk_role_guard(
                    {
                        "conversationId": "regent-fence",
                        "role": "regent",
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                    },
                    role="regent",
                )
                self.assertIsNone(guard_res)

        auditor_guard = check_crosstalk_role_guard(
            {
                "conversationId": "auditor-fence",
                "role": "auditor",
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agyis crosstalk send --to coord-1 --msg status"},
                },
            },
            role="auditor",
        )
        self.assertIsNotNone(auditor_guard)
        self.assertIn("AGYIS CROSSTALK ROLE ADVISORY", auditor_guard.get("reason", ""))


if __name__ == "__main__":
    unittest.main()
