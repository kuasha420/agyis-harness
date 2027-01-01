#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for Live Telemetry Extractor v2 (Wave 1 Builder 4):
- classify_intervention signal separation (credentials false-positive fix, collaborative vs corrective HITL)
- classify_intervention_category mapping
- Distinguishing loop candidate detection for paginated reads, multi-hunk edits, identical retries & repeated errors
- Turn-level preceding_tool_failed preservation across intermediate succeeding tools
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pytest

from harness.telemetry import extractor_steps
from harness.telemetry.extractor import (
    classify_intervention,
    classify_intervention_category,
    extract_session,
)

pytestmark = pytest.mark.unit


def _write_transcript(root: Path, session_id: str, steps: list[dict]) -> Path:
    t_dir = root / session_id / ".system_generated" / "logs"
    t_dir.mkdir(parents=True, exist_ok=True)
    t_file = t_dir / "transcript.jsonl"
    t_file.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return t_file


class TestClassifyInterventionV2(unittest.TestCase):
    """Verifies intervention classification separation and credential false-positive elimination."""

    def test_token_workflow_messages_not_classified_as_credentials(self) -> None:
        self.assertEqual(classify_intervention("/pause token limit approaches", False), "LIFECYCLE_CMD")
        self.assertNotEqual(
            classify_intervention("Watch the token budget and trigger compaction before context token hits 80%", False),
            "CREDENTIALS",
        )
        self.assertNotEqual(
            classify_intervention("set token budget to 120000 for compaction", False),
            "CREDENTIALS",
        )
        self.assertEqual(
            classify_intervention('Please use api_key="sk-proj-1234567890abcdef" in .env', False),
            "CREDENTIALS",
        )
        self.assertEqual(
            classify_intervention("Enter password for sudo and use token=ghp_1234567890abcdef", False),
            "CREDENTIALS",
        )

    def test_collaborative_hitl_types_and_categories(self) -> None:
        cases = [
            ("/pause checkpoint now", False, "", "LIFECYCLE_CMD"),
            ("/resume from checkpoint", False, "", "LIFECYCLE_CMD"),
            ("/compact context window", False, "", "LIFECYCLE_CMD"),
            ("/crosstalk send baton to repo-b", False, "", "LIFECYCLE_CMD"),
            ("/summarize steps 10..40", False, "", "LIFECYCLE_CMD"),
            ("/swarm status", False, "", "LIFECYCLE_CMD"),
            ("/goal run overnight suite", False, "", "LIFECYCLE_CMD"),
            ("/plan migrate telemetry extractor", False, "", "PLAN_INITIATION"),
            ("/boost audit extractor", False, "", "BOOST_ORCHESTRATION"),
            ("/agent-builder create reviewer", False, "", "AGENT_BUILDER_INVOCATION"),
            ("continue", True, "HTTP 429 Too Many Requests: rate limit exceeded", "QUOTA_RECOVERY"),
            ("retry", True, "quota exhausted; cooldown active", "QUOTA_RECOVERY"),
            ("1", False, "", "CONFIRMATION"),
            ("yes", False, "", "CONFIRMATION"),
            ("ok", False, "", "CONFIRMATION"),
            ("lgtm", False, "", "CONFIRMATION"),
            ("proceed", False, "", "CONFIRMATION"),
            ("Let's use dependency injection instead of global state", False, "", "COLLABORATIVE_STEER"),
            ("Focus on keeping the parser pure and deterministic", False, "", "COLLABORATIVE_STEER"),
            ("continue", False, "", "CONTINUATION"),
        ]
        for text, failed, err, expected in cases:
            with self.subTest(text=text, failed=failed):
                itype = classify_intervention(text, failed, preceding_error=err)
                self.assertEqual(itype, expected)
                self.assertEqual(classify_intervention_category(itype), "collaborative")

    def test_corrective_intervention_types_and_categories(self) -> None:
        cases = [
            ("Please fix the trailing whitespace error", True, "ruff exited with code 1", "ERROR_RECOVERY"),
            ("That edit is wrong, you introduced a regression in auth", False, "", "DEFECT_CORRECTION"),
            ("Undo that change, it broke the tests", False, "", "DEFECT_CORRECTION"),
            ("Stop looping on the same file, you're stuck", False, "", "STALL_NUDGE"),
            ("Wake up, you are in an infinite loop", False, "", "STALL_NUDGE"),
        ]
        for text, failed, err, expected in cases:
            with self.subTest(text=text, failed=failed):
                itype = classify_intervention(text, failed, preceding_error=err)
                self.assertEqual(itype, expected)
                self.assertEqual(classify_intervention_category(itype), "corrective")

        # Legacy STEERING label in v1 telemetry DBs maps to corrective
        self.assertEqual(classify_intervention_category("STEERING"), "corrective")

    def test_two_arg_backwards_compatibility(self) -> None:
        self.assertEqual(classify_intervention("proceed", False), "CONFIRMATION")
        self.assertEqual(classify_intervention("fix the error", True), "ERROR_RECOVERY")
        self.assertEqual(classify_intervention("check the logs", True), "ERROR_RECOVERY")

    def test_recovered_turn_does_not_false_flag_error_recovery(self) -> None:
        # Recovered turn (preceding_failed=True, last_tool_failed=False) with praise / steering / new tasks
        praise = classify_intervention("Excellent work. Fireball fixed. <3", True, last_tool_failed=False)
        self.assertNotEqual(praise, "ERROR_RECOVERY")
        self.assertEqual(classify_intervention_category(praise), "collaborative")

        confirmed = classify_intervention("All works and confirmed. 🔥", True, last_tool_failed=False)
        self.assertNotEqual(confirmed, "ERROR_RECOVERY")
        self.assertEqual(classify_intervention_category(confirmed), "collaborative")

        self.assertEqual(
            classify_intervention("Let's fork and ready a PR with description", True, last_tool_failed=False),
            "COLLABORATIVE_STEER",
        )
        maintainer = classify_intervention(
            "We have feedback from the repo maintainer. Let's have a look.", True, last_tool_failed=False
        )
        self.assertNotEqual(maintainer, "ERROR_RECOVERY")
        self.assertEqual(classify_intervention_category(maintainer), "collaborative")

        caption = classify_intervention(
            "Draft a semi serious longer social caption for the release", True, last_tool_failed=False
        )
        self.assertNotEqual(caption, "ERROR_RECOVERY")
        self.assertEqual(classify_intervention_category(caption), "collaborative")

        # Recovered turn with genuine error/fix cue MUST still classify as ERROR_RECOVERY
        self.assertEqual(
            classify_intervention("Please fix the failing assertion", True, last_tool_failed=False),
            "ERROR_RECOVERY",
        )
        self.assertEqual(
            classify_intervention("Excellent work, now please fix the failing assertion", True, last_tool_failed=False),
            "ERROR_RECOVERY",
        )

        # Unrecovered turn (preceding_failed=True, last_tool_failed=True) MUST still classify as ERROR_RECOVERY
        self.assertEqual(
            classify_intervention("Let's fork and ready a PR with description", True, last_tool_failed=True),
            "ERROR_RECOVERY",
        )
        self.assertEqual(
            classify_intervention("check the logs", True, last_tool_failed=True),
            "ERROR_RECOVERY",
        )


class TestLoopCandidateDetectionV2(unittest.TestCase):
    """Verifies paginated reads & multi-hunk edits are not false-flagged while retries & errors are."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_paginated_reads_and_multihunk_edits_not_flagged_as_loops(self) -> None:
        steps = [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Inspect and update app.py"},
            {
                "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z",
                "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 1, "EndLine": 100}}],
            },
            {"step_index": 2, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:02Z", "content": "lines 1..100"},
            {
                "step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:03Z",
                "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 101, "EndLine": 200}}],
            },
            {"step_index": 4, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:04Z", "content": "lines 101..200"},
            {
                "step_index": 5, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:05Z",
                "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 101, "EndLine": 200, "ByteOffset": 4096}}],
            },
            {"step_index": 6, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:06Z", "content": "offset chunk"},
            {
                "step_index": 7, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:07Z",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "def a():\n    return 1", "Replacement": "def a():\n    return 2"}}],
            },
            {"step_index": 8, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:08Z", "content": "Applied 1 edit"},
            {
                "step_index": 9, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:09Z",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "def b():\n    return 3", "Replacement": "def b():\n    return 4"}}],
            },
            {"step_index": 10, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:10Z", "content": "Applied 1 edit"},
            {
                "step_index": 11, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:11Z",
                "tool_calls": [{"name": "replace_file_content", "args": {"TargetFile": "/repo/app.py", "StartLine": 10, "EndLine": 12, "TargetContent": "x = 1", "ReplacementContent": "x = 2"}}],
            },
            {"step_index": 12, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:12Z", "content": "Replaced"},
            {
                "step_index": 13, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:13Z",
                "tool_calls": [{"name": "replace_file_content", "args": {"TargetFile": "/repo/app.py", "StartLine": 40, "EndLine": 42, "TargetContent": "y = 1", "ReplacementContent": "y = 2"}}],
            },
            {"step_index": 14, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:14Z", "content": "Replaced"},
        ]
        tp = _write_transcript(self.root, "sess-no-loop", steps)
        res = extract_session(tp)
        self.assertIsNotNone(res)
        _, _, tool_rows, _ = res
        self.assertEqual(len(tool_rows), 7)
        for row in tool_rows:
            self.assertEqual(row["status"], "SUCCESS")
            self.assertEqual(row["is_loop_candidate"], 0, f"Unexpected loop flag on {row['tool_name']} at step {row['step_index']}")

    def test_identical_retries_and_repeated_failures_are_flagged_as_loops(self) -> None:
        steps = [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Run task"},
            # Exact identical read_file repeated twice -> 2nd flagged
            {
                "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z",
                "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 1, "EndLine": 50}}],
            },
            {"step_index": 2, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:02Z", "content": "ok"},
            {
                "step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:03Z",
                "tool_calls": [{"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 1, "EndLine": 50}}],
            },
            {"step_index": 4, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:04Z", "content": "ok"},
            # Repeated failing edit_file on same resource with different Target -> 2nd failure flagged
            {
                "step_index": 5, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:05Z",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "bad1", "Replacement": "fix1"}}],
            },
            {"step_index": 6, "type": "TOOL_RESULT", "status": "ERROR", "error": "Target not found", "created_at": "2026-12-11T10:00:06Z", "content": ""},
            {
                "step_index": 7, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:07Z",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "bad2", "Replacement": "fix2"}}],
            },
            {"step_index": 8, "type": "TOOL_RESULT", "status": "ERROR", "error": "Target not found", "created_at": "2026-12-11T10:00:08Z", "content": ""},
            # Subsequent successful edit clears failure streak -> not flagged
            {
                "step_index": 9, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:09Z",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "good", "Replacement": "better"}}],
            },
            {"step_index": 10, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:10Z", "content": "Applied"},
        ]
        tp = _write_transcript(self.root, "sess-true-loop", steps)
        res = extract_session(tp)
        self.assertIsNotNone(res)
        _, _, tool_rows, _ = res
        self.assertEqual([r["is_loop_candidate"] for r in tool_rows], [0, 1, 0, 1, 0])

    def test_direct_extractor_steps_signature_and_fail_tracker(self) -> None:
        sig_read_1 = extractor_steps._build_tool_args_signature(
            "read_file", {"Path": "/repo/app.py", "StartLine": 1, "EndLine": 50}, "/repo/app.py", None
        )
        sig_read_2 = extractor_steps._build_tool_args_signature(
            "read_file", {"Path": "/repo/app.py", "StartLine": 51, "EndLine": 100}, "/repo/app.py", None
        )
        self.assertNotEqual(sig_read_1, sig_read_2)

        sig_edit_1 = extractor_steps._build_tool_args_signature(
            "edit_file", {"Path": "/repo/app.py", "Target": "a", "Replacement": "b"}, "/repo/app.py", None
        )
        sig_edit_2 = extractor_steps._build_tool_args_signature(
            "edit_file", {"Path": "/repo/app.py", "Target": "c", "Replacement": "d"}, "/repo/app.py", None
        )
        self.assertNotEqual(sig_edit_1, sig_edit_2)

        _, projected = extractor_steps._project_step_tools([
            {"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "a", "Replacement": "b"}},
            {"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "c", "Replacement": "d"}},
        ])
        self.assertIsNotNone(projected)
        assert projected is not None
        res_by_idx = {
            2: ("ERROR", 0, 0, None, None, None, None, True, "Target missing", False, False, False, "Target missing"),
            3: ("ERROR", 0, 0, None, None, None, None, True, "Target missing", False, False, False, "Target missing"),
        }
        fail_tracker: dict = {}
        row1, last_sig, rep_cnt, *_ = extractor_steps.extract_tool_call_from_step(
            "s-direct", 1, 0, projected[0], res_by_idx, None, 0, lambda _: None, fail_tracker=fail_tracker
        )
        row2, *_ = extractor_steps.extract_tool_call_from_step(
            "s-direct", 1, 1, projected[1], res_by_idx, last_sig, rep_cnt, lambda _: None, fail_tracker=fail_tracker
        )
        self.assertEqual(row1["is_loop_candidate"], 0)
        self.assertEqual(row2["is_loop_candidate"], 1)

        with self.subTest("workspace_path_prose_punctuation_and_normalization"):
            self.assertIsNone(extractor_steps._normalize_workspace_path(""))
            self.assertIsNone(extractor_steps._normalize_workspace_path("  .,;:)  "))
            self.assertEqual(extractor_steps._normalize_workspace_path("/"), "/")
            self.assertEqual(
                extractor_steps._normalize_workspace_path("/home/alice/Dev/immortal/"),
                "/home/alice/Dev/immortal",
            )
            for punct in (".", ",", ";", ":", ")", ".)", "/."):
                raw_prose = f"Inspecting /home/alice/Dev/immortal{punct} next step"
                step = extractor_steps._project_transcript_step({
                    "step_index": 0, "type": "USER_INPUT", "content": raw_prose,
                })
                self.assertEqual(step["s_workspace"], "/home/alice/Dev/immortal")

                raw_hdr = f"Active Workspaces:\n- /home/alice/Dev/immortal{punct}\n"
                step_hdr = extractor_steps._project_transcript_step({
                    "step_index": 0, "type": "SYSTEM_MESSAGE", "content": raw_hdr,
                })
                self.assertEqual(step_hdr["s_workspace"], "/home/alice/Dev/immortal")

            dotted = extractor_steps._project_transcript_step({
                "step_index": 0, "type": "USER_INPUT",
                "content": "Repo at /home/alice/Dev/my.repo. works cleanly.",
            })
            self.assertEqual(dotted["s_workspace"], "/home/alice/Dev/my.repo")

        with self.subTest("workspace_path_partial_prefix_and_real_dir_reconciliation"):
            self.assertTrue(extractor_steps._is_partial_prefix("/home/a/Dev/imm", "/home/a/Dev/immortal"))
            self.assertFalse(extractor_steps._is_partial_prefix("/home/a/Dev/imm", "/home/a/Dev/imm"))
            self.assertFalse(extractor_steps._is_partial_prefix("/home/a/Dev/immortal", "/home/a/Dev/imm"))
            self.assertFalse(extractor_steps._is_partial_prefix("/home/a/Dev/imm", "/home/a/Dev/imm/sub"))

            # Truncated prefix in step 0 reconciled against longer path in step 1
            tp_prefix = _write_transcript(self.root, "sess-ws-prefix", [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Check /home/alice/Dev/imm..."},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z", "content": "Opened /home/alice/Dev/immortal."},
            ])
            res_prefix = extract_session(tp_prefix)
            self.assertIsNotNone(res_prefix)
            assert res_prefix is not None
            self.assertEqual(res_prefix[0]["workspace_path"], "/home/alice/Dev/immortal")

            # Truncated prefix in step 0 reconciled against tool call path in step 1
            tp_tool = _write_transcript(self.root, "sess-ws-tool-prefix", [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Fix /home/alice/Dev/agyis"},
                {
                    "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z",
                    "content": "",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/home/alice/Dev/agyis-harness/README.md"}}],
                },
            ])
            res_tool = extract_session(tp_tool)
            self.assertIsNotNone(res_tool)
            assert res_tool is not None
            self.assertEqual(res_tool[0]["workspace_path"], "/home/alice/Dev/agyis-harness")

            # Unrelated tool path does not hijack an unrelated session workspace
            tp_unrel = _write_transcript(self.root, "sess-ws-unrelated-tool", [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Work in /home/alice/Dev/alpha"},
                {
                    "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z",
                    "content": "",
                    "tool_calls": [{"name": "read_file", "args": {"Path": "/home/alice/Dev/beta-other/README.md"}}],
                },
            ])
            res_unrel = extract_session(tp_unrel)
            self.assertIsNotNone(res_unrel)
            assert res_unrel is not None
            self.assertEqual(res_unrel[0]["workspace_path"], "/home/alice/Dev/alpha")

            # Real directory preferred over non-existent truncated path; real short dir preserved
            real_immortal = self.root / "Dev" / "immortal"
            real_immortal.mkdir(parents=True)
            ghost_imm = self.root / "Dev" / "imm"
            tp_real = _write_transcript(self.root, "sess-ws-real-dir", [
                {"step_index": 0, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-11T10:00:00Z", "content": f"Active Workspaces:\n- {ghost_imm}\n"},
                {"step_index": 1, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-11T10:00:01Z", "content": f"Command Working Directory: {real_immortal}.\n"},
            ])
            res_real = extract_session(tp_real)
            self.assertIsNotNone(res_real)
            assert res_real is not None
            self.assertEqual(res_real[0]["workspace_path"], str(real_immortal))

            real_short = self.root / "Dev" / "app"
            real_long = self.root / "Dev" / "app-web"
            real_short.mkdir(parents=True)
            real_long.mkdir(parents=True)
            tp_both_real = _write_transcript(self.root, "sess-ws-both-real", [
                {"step_index": 0, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-11T10:00:00Z", "content": f"Active Workspaces:\n- {real_short}\n"},
                {"step_index": 1, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-11T10:00:01Z", "content": f"Command Working Directory: {real_long}\n"},
            ])
            res_both_real = extract_session(tp_both_real)
            self.assertIsNotNone(res_both_real)
            assert res_both_real is not None
            self.assertEqual(res_both_real[0]["workspace_path"], str(real_short))

            # Explicit header wins over prose when neither is a prefix of the other
            tp_hdr_wins = _write_transcript(self.root, "sess-ws-hdr-wins", [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Mentioned /home/alice/Dev/other-repo."},
                {"step_index": 1, "type": "SYSTEM_MESSAGE", "created_at": "2026-12-11T10:00:01Z", "content": "Active Workspaces:\n- /home/alice/Dev/main-repo,\n"},
            ])
            res_hdr = extract_session(tp_hdr_wins)
            self.assertIsNotNone(res_hdr)
            assert res_hdr is not None
            self.assertEqual(res_hdr[0]["workspace_path"], "/home/alice/Dev/main-repo")


class TestTurnFailurePreservationV2(unittest.TestCase):
    """Verifies _collect_steps_telemetry preserves turn-level tool failure across intermediate successes."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_turn_failure_preserved_past_intermediate_success_and_parallel_tools(self) -> None:
        steps = [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-11T10:00:00Z", "content": "Run checks"},
            # Turn 1: parallel tools where tool 0 fails and tool 1 succeeds
            {
                "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:01Z",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "pytest tests/"}},
                    {"name": "read_file", "args": {"Path": "/repo/app.py", "StartLine": 1, "EndLine": 20}},
                ],
            },
            {"step_index": 2, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:02Z", "content": "Command failed with exit code: 1\nAssertionError"},
            {"step_index": 3, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:03Z", "content": "file content"},
            {"step_index": 4, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-11T10:00:04Z", "content": "Please fix the failing assertion"},
            # Turn 2: clean success followed by steering -> preceding_tool_failed must reset to 0
            {
                "step_index": 5, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:05Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/"}}],
            },
            {"step_index": 6, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:06Z", "content": "Command exited with code 0\n5 passed"},
            {"step_index": 7, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-11T10:00:07Z", "content": "Let's also add a helper for caching"},
            # Turn 3: 429 error followed by continue -> QUOTA_RECOVERY
            {
                "step_index": 8, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:08Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "curl https://api.example"}}],
            },
            {"step_index": 9, "type": "TOOL_RESULT", "status": "ERROR", "error": "HTTP 429 rate limit exceeded", "created_at": "2026-12-11T10:00:09Z", "content": ""},
            {"step_index": 10, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-11T10:00:10Z", "content": "continue"},
            # Turn 4: failure then recovery pass in same turn, followed by lgtm -> CONFIRMATION
            {
                "step_index": 11, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:11Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/"}}],
            },
            {"step_index": 12, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:12Z", "content": "Command failed with exit code: 1"},
            {
                "step_index": 13, "type": "PLANNER_RESPONSE", "created_at": "2026-12-11T10:00:13Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/"}}],
            },
            {"step_index": 14, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-11T10:00:14Z", "content": "Command exited with code 0\n5 passed"},
            {"step_index": 15, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-11T10:00:15Z", "content": "lgtm, proceed"},
        ]
        tp = _write_transcript(self.root, "sess-turn-fail", steps)
        res = extract_session(tp)
        self.assertIsNotNone(res)
        _, _, _, interv_rows = res
        self.assertEqual(len(interv_rows), 4)

        # Verify update_richer_existing_metadata enriches missing lineage without clobbering existing parent
        import sqlite3
        from harness.telemetry.extractor import ensure_telemetry_schema, upsert_session_telemetry

        dbp = self.root / "richer_meta.db"
        conn = sqlite3.connect(dbp)
        ensure_telemetry_schema(conn)
        upsert_session_telemetry(
            conn,
            {
                "session_id": "rich-meta-1",
                "total_steps": 10,
                "model": "gemini-4-pro",
                "source_kind": "transcript_full",
                "remote_synced_at": "2026-12-01T00:00:00Z",
                "local_dirty": 0,
                "parent_conversation_id": None,
                "is_subagent": 0,
                "nesting_depth": 0,
            },
            [], [], [],
        )
        conn.execute("UPDATE sessions SET local_dirty = 0 WHERE session_id = 'rich-meta-1'")
        conn.commit()
        upsert_session_telemetry(
            conn,
            {
                "session_id": "rich-meta-1",
                "total_steps": 5,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": "root-rich",
                "is_subagent": 1,
                "nesting_depth": 2,
            },
            [], [], [],
        )
        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id = 'rich-meta-1'"
            ).fetchone(),
            ("root-rich", 1, 2, 1),
        )
        conn.execute("UPDATE sessions SET local_dirty = 0 WHERE session_id = 'rich-meta-1'")
        conn.commit()
        upsert_session_telemetry(
            conn,
            {
                "session_id": "rich-meta-1",
                "total_steps": 5,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": "other-root",
                "is_subagent": 0,
                "nesting_depth": 1,
            },
            [], [], [],
        )
        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id = 'rich-meta-1'"
            ).fetchone(),
            ("root-rich", 1, 2, 0),
        )
        conn.close()

        self.assertEqual(interv_rows[0]["preceding_tool_failed"], 1)
        self.assertEqual(interv_rows[0]["preceding_tool_name"], "run_command")
        self.assertEqual(interv_rows[0]["intervention_type"], "ERROR_RECOVERY")

        self.assertEqual(interv_rows[1]["preceding_tool_failed"], 0)
        self.assertEqual(interv_rows[1]["preceding_tool_name"], "")
        self.assertEqual(interv_rows[1]["intervention_type"], "COLLABORATIVE_STEER")

        self.assertEqual(interv_rows[2]["preceding_tool_failed"], 1)
        self.assertEqual(interv_rows[2]["intervention_type"], "QUOTA_RECOVERY")

        self.assertEqual(interv_rows[3]["preceding_tool_failed"], 1)
        self.assertEqual(interv_rows[3]["intervention_type"], "CONFIRMATION")


class TestTelemetrySlugAndQuotaCapture(unittest.TestCase):
    """Verifies sanitized workspace_slug persistence and 429/QUOTA_RECOVERY capture."""

    def test_workspace_slug_persisted_and_preserved_across_redaction(self) -> None:
        from harness.telemetry.db import get_db_connection
        from harness.telemetry.extractor import ensure_telemetry_schema, upsert_session_telemetry
        from harness.telemetry.models import derive_workspace_slug
        from harness.telemetry.sync.push import _sanitize_batch_sessions

        self.assertEqual(derive_workspace_slug("/home/alice/Dev/demo-repo"), "demo-repo")
        self.assertEqual(derive_workspace_slug("/home/alice/Dev/agyis-harness/"), "agyis-harness")
        self.assertIsNone(derive_workspace_slug("[WORKSPACE_ROOT]"))
        self.assertIsNone(derive_workspace_slug("/home/alice"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t_file = _write_transcript(
                root,
                "sess-slug-1",
                [
                    {"step_index": 0, "type": "USER_INPUT", "content": "Active Workspaces:\n- /home/dev/private-rust-repo\n"},
                    {"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Done."},
                ],
            )
            res = extract_session(t_file)
            self.assertIsNotNone(res)
            s_row, st_rows, tc_rows, ui_rows = res
            self.assertEqual(s_row["workspace_slug"], "private-rust-repo")

            db_path = root / "telemetry.db"
            conn = get_db_connection(db_path, row_factory=False)
            ensure_telemetry_schema(conn)
            upsert_session_telemetry(conn, s_row, st_rows, tc_rows, ui_rows)
            slug_db = conn.execute(
                "SELECT workspace_slug FROM sessions WHERE session_id = 'sess-slug-1'"
            ).fetchone()[0]
            self.assertEqual(slug_db, "private-rust-repo")

            # Push sanitization redacts workspace_path to [WORKSPACE_ROOT] while preserving workspace_slug
            sanitized = _sanitize_batch_sessions(
                [s_row, {"session_id": "sess-legacy-ws", "workspace_path": "/home/dev/legacy-repo"}],
                {"sess-slug-1": ("/home/dev/private-rust-repo",), "sess-legacy-ws": ("/home/dev/legacy-repo",)},
                "/home/dev/private-rust-repo",
            )
            self.assertEqual(sanitized[0]["workspace_path"], "[WORKSPACE_ROOT]")
            self.assertEqual(sanitized[0]["workspace_slug"], "private-rust-repo")
            self.assertEqual(sanitized[1]["workspace_path"], "[WORKSPACE_ROOT]")
            self.assertEqual(sanitized[1]["workspace_slug"], "legacy-repo")
            conn.close()

    def test_429_captured_from_error_field_and_quota_recovery_interventions(self) -> None:
        from harness.telemetry.db import get_db_connection
        from harness.telemetry.extractor import ensure_telemetry_schema, upsert_session_telemetry
        from harness.trajectory.safety_classifier import classify_transcript_errors
        from pipeline.classify_failures import run_classification_audit

        steps = [
            {"step_index": 0, "type": "USER_INPUT", "content": "Run QA"},
            # Turn 1: 429 stored only in error dict (empty content), followed by "continue"
            {"step_index": 1, "type": "PLANNER_RESPONSE", "status": "ERROR", "content": "", "error": {"message": "RESOURCE_EXHAUSTED: HTTP 429"}},
            {"step_index": 2, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "continue"},
            # Turn 2: operator surfaces 429 directly via QUOTA_RECOVERY without an error step
            {"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Recovered."},
            {"step_index": 4, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "retry after 429 quota cooldown"},
        ]
        err_cls = classify_transcript_errors(steps)
        self.assertEqual(err_cls.quota_429_errors, 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t_file = _write_transcript(root, "sess-q429", steps)
            res = extract_session(t_file)
            self.assertIsNotNone(res)
            s_row, st_rows, tc_rows, ui_rows = res

            self.assertEqual(s_row["quota_429_count"], 2)
            self.assertEqual([u["intervention_type"] for u in ui_rows], ["QUOTA_RECOVERY", "QUOTA_RECOVERY"])
            self.assertIn("HTTP 429", st_rows[1]["content_snippet"])

            db_path = root / "telemetry.db"
            conn = get_db_connection(db_path, row_factory=False)
            ensure_telemetry_schema(conn)
            upsert_session_telemetry(conn, s_row, st_rows, tc_rows, ui_rows)
            # Add a synthetic session with only QUOTA_RECOVERY intervention (no 429 step snippet)
            conn.execute(
                "INSERT INTO sessions (session_id, total_steps, tool_call_count, tool_error_count, intervention_count, model, workspace_path) "
                "VALUES ('sess-ui-only', 2, 0, 0, 1, 'gemini', '[WORKSPACE_ROOT]')"
            )
            conn.execute(
                "INSERT INTO user_interventions (session_id, step_index, created_at, prompt_text, prompt_length, intervention_type) "
                "VALUES ('sess-ui-only', 1, '2026-12-01T00:00:00Z', 'continue', 8, 'QUOTA_RECOVERY')"
            )
            # Multi-turn paired 429 + QUOTA_RECOVERY session must count 2 (not 3)
            conn.execute(
                "INSERT INTO sessions (session_id, total_steps, tool_call_count, tool_error_count, intervention_count, model, workspace_path) "
                "VALUES ('sess-paired-2', 25, 0, 0, 2, 'gemini', '[WORKSPACE_ROOT]')"
            )
            conn.executemany(
                "INSERT INTO steps (session_id, step_index, step_type, status, content_snippet, tool_count) VALUES (?, ?, ?, ?, ?, 0)",
                [
                    ("sess-paired-2", 10, "USER_INPUT", "DONE", "start"),
                    ("sess-paired-2", 11, "ERROR_MESSAGE", "ERROR", "HTTP 429 quota exceeded"),
                    ("sess-paired-2", 20, "USER_INPUT", "DONE", "next"),
                    ("sess-paired-2", 21, "ERROR_MESSAGE", "ERROR", "HTTP 429 quota exceeded"),
                ],
            )
            conn.executemany(
                "INSERT INTO user_interventions (session_id, step_index, created_at, prompt_text, prompt_length, intervention_type) VALUES (?, ?, '2026-12-01T00:00:00Z', 'continue', 8, 'QUOTA_RECOVERY')",
                [("sess-paired-2", 12), ("sess-paired-2", 22)],
            )
            conn.commit()
            conn.close()

            audit = run_classification_audit(db_path)
            self.assertEqual(audit["error_classification"]["quota_429_errors"], 5)


if __name__ == "__main__":
    unittest.main()
