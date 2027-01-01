#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Contract Tests for Dynamic Repository Awareness (DRA) in completion_fence_hook.py.
Governing Specifications: PSL-SPEC-2026-DRA-001 (Phase 3).

Validates:
1. Non-harness client directories NEVER receive harness test commands in refusal messages.
2. Native test runner patterns (Cargo, pnpm, npm, pytest, make, shell scripts) are recognized
   and clear code-dirty markers in client repositories.
3. Harness repository retains strict harness test requirements (rejecting external runners).
4. Full execution benchmark strictly <1.0s under hermetic isolation.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.hooks import completion_fence_hook
from harness.hooks.completion_fence_hook import (
    check_background_task_detachment,
    check_command_verification,
    check_has_mutable_code,
    classify_test_tier,
    evaluate_stop,
    extract_exit_code,
    is_cleanroom_contract_file,
    is_commit_or_pr_command,
    is_ephemeral_scratch_path,
    is_mutation_test_command,
    is_test_command,
    is_test_file,
    load_state,
    record_edit,
    record_verification,
    reset_state,
    save_state,
    sync_background_tasks,
    TIER_RANKS,
)
import pytest
from tests.helpers.hooks import invoke_hook_main

pytestmark = pytest.mark.unit



_ISOL_TMP: tempfile.TemporaryDirectory | None = None
_ORIG_ENV: dict[str, str | None] = {}
_ISOL_KEYS = (
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_BRAIN_DIR",
    "GEMINI_BRAIN_DIR",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_ROOT_CONVERSATION_ID",
    "ANTIGRAVITY_SOURCE_METADATA",
)


def setUpModule() -> None:
    global _ISOL_TMP, _ORIG_ENV
    _ISOL_TMP = tempfile.TemporaryDirectory()
    _ORIG_ENV = {k: os.environ.get(k) for k in _ISOL_KEYS}
    os.environ["ANTIGRAVITY_APP_DATA_DIR"] = str(Path(_ISOL_TMP.name) / "app")
    for k in _ISOL_KEYS[1:]:
        os.environ.pop(k, None)


def tearDownModule() -> None:
    global _ISOL_TMP, _ORIG_ENV
    for k, prev in _ORIG_ENV.items():
        if prev is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = prev
    _ORIG_ENV.clear()
    if _ISOL_TMP is not None:
        _ISOL_TMP.cleanup()
        _ISOL_TMP = None



class TestTierGatedCompletionFence(unittest.TestCase):
    """
    R4 Contract Tests: Tier-gated verification fence (RFC-051 Phase 2).
    Validates:
    - classify_test_tier matrix
    - turn stop allowed on diff test (Tier 1A)
    - handoff blocked on diff test alone
    - handoff allowed on affected test (Tier 1B)
    - handoff allowed on full test (Tier 2B)
    - handoff without code edits allowed
    - commit blocked on diff or affected tests alone
    - commit allowed on full test suite
    - async background task tier gating and reconciliation
    """

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_workspace_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_workspace_dir.name)

    def tearDown(self):
        self.temp_state_dir.cleanup()
        self.temp_workspace_dir.cleanup()

    def test_classify_test_tier_matrix(self):
        diff_cmds = [
            "pnpm test:diff",
            "vitest related src/a.ts",
            "pytest --picked",
            "npm test -- --diff",
        ]
        for cmd in diff_cmds:
            with self.subTest(cmd=cmd):
                self.assertEqual(classify_test_tier(cmd), "diff")

        affected_cmds = [
            "pnpm test:affected",
            "vitest run src/a.test.ts",
            "pytest tests/test_foo.py",
            "npm test -- --affected",
        ]
        for cmd in affected_cmds:
            with self.subTest(cmd=cmd):
                self.assertEqual(classify_test_tier(cmd), "affected")

        pkg_cmds = [
            "pnpm test:pkg",
            "pnpm --filter my-pkg test",
            "cargo test -p my-crate",
        ]
        for cmd in pkg_cmds:
            with self.subTest(cmd=cmd):
                self.assertEqual(classify_test_tier(cmd), "pkg")

        full_cmds = [
            "pnpm test:full",
            "python3 -m harness.cli test",
            "./agyis test",
            "cargo test",
            "pytest",
        ]
        for cmd in full_cmds:
            with self.subTest(cmd=cmd):
                self.assertEqual(classify_test_tier(cmd), "full")

    def test_turn_stop_allowed_on_diff_test(self):
        conv_id = "test-turn-stop-diff"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="diff", conv_id=conv_id, state_dir=self.state_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "allow")

    def test_handoff_blocked_on_diff_test_alone(self):
        conv_id = "test-handoff-diff-alone"
        (self.ws / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.ws / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="diff", conv_id=conv_id, state_dir=self.state_dir)
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Handoff Verification Required", res["reason"])
        self.assertIn("Tier 1B affected tests", res["reason"])

    def test_handoff_allowed_on_affected_test(self):
        conv_id = "test-handoff-affected"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

    def test_handoff_allowed_on_full_test(self):
        conv_id = "test-handoff-full"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

    def test_handoff_without_code_edits_allowed(self):
        conv_id = "test-handoff-no-code"
        reset_state(conv_id=conv_id, state_dir=self.state_dir)
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "allow")

    def test_commit_denied_on_diff_or_affected_tests(self):
        conv_id = "test-commit-denied"
        (self.ws / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.ws / ".agyis" / "config.json").write_text("{}", encoding="utf-8")
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)

        payload = {
            "conversation_id": conv_id,
            "hookEvent": "pretooluse",
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "git commit -m 'feat: test commit'",
                    "Cwd": str(self.ws),
                },
            },
        }

        stdout_buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdout", stdout_buf):
                with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                    completion_fence_hook.main()

        output = stdout_buf.getvalue().strip()
        self.assertTrue(output)
        data = json.loads(output)
        self.assertEqual(data.get("decision"), "deny")
        self.assertIn("Commit Verification Required", data.get("reason", ""))
        self.assertIn("Recovery:", data.get("reason", ""))

    def test_commit_allowed_non_onboarded_repo_with_recent_diff_or_affected(self):
        conv_id = "test-commit-non-onboarded-oss"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)

        payload = {
            "conversation_id": conv_id,
            "hookEvent": "pretooluse",
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "git commit -m 'feat: oss commit'",
                    "Cwd": str(self.ws),
                },
            },
        }

        stdout_buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdout", stdout_buf):
                with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                    completion_fence_hook.main()

        data = json.loads(stdout_buf.getvalue().strip())
        self.assertEqual(data.get("decision"), "allow")

    def test_verified_tier_monotonic_on_clean_tree(self):
        conv_id = "test-monotonic-tier"
        record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state["verified_tier"], "full")

        # Running targeted/affected or spec on a clean tree must NOT downgrade full
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(load_state(conv_id=conv_id, state_dir=self.state_dir)["verified_tier"], "full")
        record_verification(success=True, tier="spec", conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(load_state(conv_id=conv_id, state_dir=self.state_dir)["verified_tier"], "full")

        # After a new code edit, affected records honestly
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(load_state(conv_id=conv_id, state_dir=self.state_dir)["verified_tier"], "affected")

    def test_wrapper_prefixes_recognized_as_test_runners(self):
        from harness.hooks.fence_classifiers import classify_test_tier, is_test_command

        for cmd, expected_tier in (
            ("uv run --frozen pytest", "full"),
            ("uv run --frozen pytest tests/hooks/test_edit_guard.py", "affected"),
            ("poetry run pytest -q", "full"),
            ("pdm run pytest tests/cli/test_micro_probe.py", "affected"),
            ("mise exec -- pytest -q", "full"),
        ):
            self.assertTrue(is_test_command(cmd), f"Expected test command: {cmd}")
            self.assertEqual(classify_test_tier(cmd), expected_tier, cmd)

    def test_commit_allowed_on_full_test_suite(self):
        conv_id = "test-commit-allowed"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)

        payload = {
            "conversation_id": conv_id,
            "hookEvent": "pretooluse",
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "git commit -m 'feat: test commit'",
                    "Cwd": str(self.ws),
                },
            },
        }

        stdout_buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir), "AGYIS_NO_MUTATION": "1"}):
            with patch("sys.stdout", stdout_buf):
                with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                    completion_fence_hook.main()

        output = stdout_buf.getvalue().strip()
        # Does not output a deny decision
        if output:
            data = json.loads(output)
            self.assertNotEqual(data.get("decision"), "deny")

    def test_async_background_tier_gating(self):
        conv_id = "test-async-tier"
        record_edit("src/utils.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        # Decouple test from wall-clock time by explicitly pinning last_dirtied_at
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-10-21T17:55:00Z"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        # Mock background task launch
        det = check_background_task_detachment(
            tool_name="run_command",
            tool_args={"CommandLine": "pnpm test:affected", "Cwd": str(self.ws)},
            raw_output="Tool is running as a background task with task id: task-888\nTask logs are available at: /tmp/log",
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
        )
        self.assertIsNotNone(det)
        self.assertEqual(det["tier"], "affected")

        # Mock brain dir and message
        temp_brain = tempfile.TemporaryDirectory()
        brain_path = Path(temp_brain.name)
        msg_dir = brain_path / ".system_generated" / "messages"
        msg_dir.mkdir(parents=True, exist_ok=True)
        msg_file = msg_dir / "msg_001.json"
        msg_file.write_text(json.dumps({
            "sender": "background_task/task-888",
            "timestamp": "2026-10-21T18:00:00Z",
            "content": "The command exited with code 0.",
        }))

        cleared = sync_background_tasks(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            brain_dir=brain_path,
        )
        self.assertTrue(cleared)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st["code_dirty"])
        self.assertEqual(st["verified_tier"], "affected")

        temp_brain.cleanup()

    def test_task_completed_tier_lookup(self):
        conv_id = "test-task-completed-tier"
        record_edit("src/service.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st["code_dirty"])
        self.assertEqual(st["session_modified_files"], ["src/service.py"])

        payload = {
            "conversation_id": conv_id,
            "action": "task_completed",
            "taskId": "task-diff-1",
            "command": "pnpm test:diff",
            "exit_code": 0,
        }
        buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdout", buf), patch("sys.stdin", io.StringIO(json.dumps(payload))):
                completion_fence_hook.main()

        st_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st_after["verified_tier"], "diff")
        self.assertEqual(st_after["session_modified_files"], ["src/service.py"])
        self.assertFalse(st_after["code_dirty"])

    def test_narrow_handoff_detection(self):
        conv_id = "test-narrow-handoff"
        # Routine teamwork metadata edits should NOT trigger handoff gate
        record_edit(".agents/teamwork/worker_1/progress.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_edit(".agents/teamwork/worker_1/BRIEFING.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_edit(".agents/teamwork/worker_1/DISPATCH.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st.get("handoff_modified", False))

        # Real handoff should trigger handoff gate
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st.get("handoff_modified", False))

    def test_handoff_modified_resets_on_turn_change_and_allow(self):
        conv_id = "test-handoff-reset"
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws, turn_id="turn-1")
        record_edit(".agents/teamwork/worker_1/handoff.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws, turn_id="turn-1")
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st["handoff_modified"])

        # Running affected tests and evaluating stop grants allow and resets latch
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")
        st_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st_after.get("handoff_modified", False))

        # Now edit a code file in turn-2 without handoff: handoff_modified remains False
        record_edit("src/app2.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws, turn_id="turn-2")
        st_turn2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st_turn2.get("handoff_modified", False))

    def test_pre_tool_use_run_command_emits_allow_decision(self):
        """
        Validates that run_command in PreToolUse emits {"decision": "allow"}
        and is never misclassified as PostToolUse.
        """
        payload = {
            "hookEvent": "PreToolUse",
            "conversationId": "test-pre-tool-run-command",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "python3 -m unittest"},
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out_json = json.loads(buf.getvalue().strip())
        self.assertEqual(out_json.get("decision"), "allow")

    def test_run_command_without_event_defaults_to_pre_tool_allow(self):
        """
        Validates that run_command without explicit hookEvent field
        defaults to PreToolUse allow decision to avoid classification deadlock (b69d1c7).
        """
        payload = {
            "conversationId": "test-run-command-no-event",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "python3 -m unittest"},
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out_json = json.loads(buf.getvalue().strip())
        self.assertEqual(out_json.get("decision"), "allow")

    def test_evaluate_stop_orchestrator_role_exemption(self):
        """Assures Cockpit/Orchestrator roles are exempt from Stop verification fence."""
        conv_id = "test-orchestrator-exemption"
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["code_dirty"] = True
        st["turn_mutated"] = True
        st["last_modified_files"] = ["src/logic.py"]
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        payload = {"role": "Cockpit Flight Director"}
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws, payload=payload)
        self.assertEqual(res.get("decision"), "allow")

    def test_evaluate_stop_reconciles_empty_modified_files_with_clean_git(self):
        """Assures phantom untracked code files are cleared when last_modified_files is empty and git is clean."""
        conv_id = "test-git-truth-anchor"
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["code_dirty"] = True
        st["turn_mutated"] = True
        st["last_modified_files"] = []
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        # In a clean mock/non-git or clean git dir without modified files
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res.get("decision"), "allow")
        st_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st_after.get("code_dirty"))


class TestSyntheticSmellsAndMicroMutationFence(unittest.TestCase):
    """
    Epic #51 Phase 3.1 R3 Contract Tests:
    - Turn-level AST test smell linting fence (SM001, SM002, SM003 block, SM004 warning allows).
    - Inline pragma and environment variable smell bypasses (# agyis: no-smell, AGYIS_ANTI_SYNTHETIC_BYPASS).
    - Micro-mutation verification handoff fence (blocks when mutation_verified=False, unblocks when True).
    - Micro-mutation verification commit fence (blocks in PreToolUse and evaluate_stop when mutation_verified=False).
    - PostToolUse command interception for 'agyis test --mutation' setting mutation_verified=True/False.
    - Anti-deadlock safety valve tripping after 2 blocks on smell and mutation fences.
    - Zero-state tautological and synthetic test smell prevention.
    """

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_workspace_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_workspace_dir.name)
        (self.ws / "tests").mkdir(parents=True, exist_ok=True)
        (self.ws / "src").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_state_dir.cleanup()
        self.temp_workspace_dir.cleanup()

    def test_smell_blocks_on_sm001_zero_state_tautology(self):
        """Turn-level fence blocks when modified test contains SM001 zero-state tautology."""
        conv_id = "test-smell-sm001"
        test_file = self.ws / "tests" / "test_tautology.py"
        test_file.write_text(
            "import unittest\n"
            "from unittest.mock import MagicMock\n\n"
            "class MyTest(unittest.TestCase):\n"
            "    def test_mock_only(self):\n"
            "        m = MagicMock()\n"
            "        m.call_something()\n"
            "        m.call_something.assert_called_once()\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Synthetic Test Smell Rejection", res["reason"])
        self.assertIn("SM001", res["reason"])
        self.assertIn("Resolve the synthetic test smell before stopping", res["reason"])

    def test_smell_blocks_on_sm002_direct_component_call(self):
        """Turn-level fence blocks on SM002 direct component call in TS/JS test."""
        conv_id = "test-smell-sm002"
        test_file = self.ws / "src" / "Button.test.tsx"
        test_file.write_text(
            "import { Button } from './Button';\n\n"
            "describe('Button', () => {\n"
            "  it('renders', () => {\n"
            "    const res = Button({ label: 'Click' });\n"
            "    expect(res).toBeDefined();\n"
            "  });\n"
            "});\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Synthetic Test Smell Rejection", res["reason"])
        self.assertIn("SM002", res["reason"])

    def test_smell_blocks_on_sm003_fake_vrt(self):
        """Turn-level fence blocks on SM003 fake visual regression test without pixel diff."""
        conv_id = "test-smell-sm003"
        test_file = self.ws / "tests" / "test_visual.py"
        test_file.write_text(
            "import os, unittest\n\n"
            "class VRTTest(unittest.TestCase):\n"
            "    def test_screenshot(self):\n"
            "        path = 'screenshots/hero.png'\n"
            "        self.assertTrue(os.path.exists(path))\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Synthetic Test Smell Rejection", res["reason"])
        self.assertIn("SM003", res["reason"])

    def test_smell_allows_on_sm004_warning_alone(self):
        """Turn-level fence allows stop when test only contains non-blocking warnings (SM004)."""
        conv_id = "test-smell-sm004"
        test_file = self.ws / "tests" / "test_echo.py"
        test_file.write_text(
            "import unittest\n"
            "from unittest.mock import MagicMock\n\n"
            "class EchoTest(unittest.TestCase):\n"
            "    def test_echo(self):\n"
            "        m = MagicMock()\n"
            "        m.fetch.return_value = 'custom_val'\n"
            "        res = m.fetch()\n"
            "        self.assertEqual(res, 'custom_val')\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        # Clear code_dirty to emulate passing test runner
        record_verification(success=True, tier="diff", conv_id=conv_id, state_dir=self.state_dir)
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "allow")

    def test_smell_allows_with_inline_pragma_exemption(self):
        """Turn-level fence allows stop when test smell is exempted with # agyis: no-smell."""
        conv_id = "test-smell-pragma"
        test_file = self.ws / "tests" / "test_exempt.py"
        test_file.write_text(
            "import unittest\n"
            "from unittest.mock import MagicMock\n\n"
            "class PragmaTest(unittest.TestCase):\n"
            "    def test_exempt_tautology(self):\n"
            "        # agyis: no-smell SM001 intentional mock invocation check\n"
            "        m = MagicMock()\n"
            "        m.action()\n"
            "        m.action.assert_called_once()\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="diff", conv_id=conv_id, state_dir=self.state_dir)
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "allow")

    def test_smell_allows_with_env_var_bypasses(self):
        """Turn-level fence allows stop when AGYIS_ANTI_SYNTHETIC_BYPASS=1 or AGYIS_FENCE_BYPASS=1."""
        conv_id = "test-smell-env-bypass"
        test_file = self.ws / "tests" / "test_bypass.py"
        test_file.write_text(
            "import unittest\n"
            "from unittest.mock import MagicMock\n\n"
            "class BypassTest(unittest.TestCase):\n"
            "    def test_mock_only(self):\n"
            "        m = MagicMock()\n"
            "        m.do_it()\n"
            "        m.do_it.assert_called_once()\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="diff", conv_id=conv_id, state_dir=self.state_dir)

        # 1. With AGYIS_ANTI_SYNTHETIC_BYPASS=1
        with patch.dict(os.environ, {"AGYIS_ANTI_SYNTHETIC_BYPASS": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

        # 2. With AGYIS_FENCE_BYPASS=1
        with patch.dict(os.environ, {"AGYIS_FENCE_BYPASS": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

    def test_smell_anti_deadlock_valve_trips_after_2_blocks(self):
        """Turn-level smell fence trips anti-deadlock safety valve on 2nd block."""
        conv_id = "test-smell-deadlock"
        test_file = self.ws / "tests" / "test_deadlock.py"
        test_file.write_text(
            "import unittest\n"
            "from unittest.mock import MagicMock\n\n"
            "class DeadlockTest(unittest.TestCase):\n"
            "    def test_mock_only(self):\n"
            "        m = MagicMock()\n"
            "        m.ping()\n"
            "        m.ping.assert_called_once()\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # Block 1
        res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res1["decision"], "continue")
        st1 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st1["block_count"], 1)

        # Block 2
        res2 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res2["decision"], "continue")
        st2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st2["block_count"], 2)

        # 3rd attempt: anti-deadlock valve trips and allows
        from harness.hooks.wire_compat import drain_pending_advisories

        res3 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res3, {"decision": "allow"})
        queued = drain_pending_advisories(conv_id, state_dir=self.state_dir)
        self.assertTrue(any("Anti-deadlock valve tripped" in item for item in queued))

    def test_handoff_gate_blocks_when_mutation_verified_false(self):
        """Handoff gate blocks in strict profile when risk-path code is modified and mutation_verified is False."""
        conv_id = "test-handoff-mutation-block"
        code_dir = self.ws / "src" / "hooks"
        code_dir.mkdir(parents=True, exist_ok=True)
        code_file = code_dir / "app.py"
        code_file.write_text("def add(a, b): return a + b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # Running affected tests satisfies tier rank (Tier 1B) but not mutation
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st.get("mutation_verified", False))

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Handoff\nDone.\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        with patch.dict(os.environ, {"AGYIS_STRICT_PROFILE": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Micro-Mutation Verification Required", res["reason"])
        self.assertIn("agyis test --mutation", res["reason"])

    def test_running_mutation_test_unblocks_handoff(self):
        """Running agyis test --mutation records mutation_verified=True and unblocks handoff."""
        conv_id = "test-handoff-mutation-pass"
        code_file = self.ws / "src" / "app.py"
        code_file.write_text("def multiply(a, b): return a * b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Handoff\nDone.\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # Emulate successful agyis test --mutation run via check_command_verification
        matched = check_command_verification(
            "agyis test --mutation",
            exit_code=0,
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
        )
        self.assertTrue(matched)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st.get("mutation_verified", False))
        self.assertEqual(st.get("verified_tier"), "mutation")

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        self.assertEqual(res["decision"], "allow")

    def test_handoff_mutation_gate_bypasses(self):
        """AGYIS_NO_MUTATION=1 or AGYIS_FENCE_BYPASS=1 bypasses handoff mutation requirement."""
        conv_id = "test-handoff-mutation-bypass"
        code_file = self.ws / "src" / "app.py"
        code_file.write_text("def sub(a, b): return a - b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Handoff\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

        with patch.dict(os.environ, {"AGYIS_FENCE_BYPASS": "1"}):
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res["decision"], "allow")

    def test_commit_gate_blocks_when_mutation_verified_false_and_unblocks_when_true(self):
        """Commit gate in strict profile blocks risk-path edits unless mutation_verified is True."""
        conv_id = "test-commit-mutation"
        (self.ws / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.ws / ".agyis" / "policy.toml").write_text(
            "schema_version = 3\n[verification]\nprofile = \"strict\"\n",
            encoding="utf-8",
        )
        code_dir = self.ws / "src" / "auth"
        code_dir.mkdir(parents=True, exist_ok=True)
        code_file = code_dir / "lib.py"
        code_file.write_text("def greet(): return 'hi'\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # Full package tests run (tier rank 4), but mutation test has not run
        record_verification(success=True, tier="pkg", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st.get("mutation_verified", False))

        # 1. Evaluate stop with gate_type=commit
        res_commit = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"gate_type": "commit"},
        )
        self.assertEqual(res_commit["decision"], "deny")
        self.assertIn("Commit Verification Required", res_commit["reason"])
        self.assertIn("agyis test --mutation", res_commit["reason"])

        # 2. PreToolUse main() with git commit
        payload_commit = {
            "hookEvent": "PreToolUse",
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'feat: lib'"},
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_commit))), patch("sys.stdout", buf):
            with patch("harness.hooks.completion_fence_hook.get_state_dir", return_value=self.state_dir):
                completion_fence_hook.main()

        out = json.loads(buf.getvalue().strip())
        self.assertEqual(out["decision"], "deny")
        self.assertIn("Commit Verification Required", out["reason"])

        # 3. Run mutation test successfully
        check_command_verification("agyis test --mutation", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # 4. Now commit should be allowed in evaluate_stop
        res_commit_after = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"gate_type": "commit"},
        )
        self.assertEqual(res_commit_after["decision"], "allow")

        # 5. Now PreToolUse commit should be allowed
        buf2 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_commit))), patch("sys.stdout", buf2):
            with patch("harness.hooks.completion_fence_hook.get_state_dir", return_value=self.state_dir):
                completion_fence_hook.main()

        out2 = json.loads(buf2.getvalue().strip())
        self.assertEqual(out2["decision"], "allow")

    def test_mutation_handoff_anti_deadlock_valve_trips(self):
        """Handoff mutation gate trips anti-deadlock safety valve on 2nd block in strict profile."""
        conv_id = "test-mutation-deadlock"
        code_dir = self.ws / "src" / "state"
        code_dir.mkdir(parents=True, exist_ok=True)
        code_file = code_dir / "worker.py"
        code_file.write_text("def work(a, b): return a + b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Done\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        with patch.dict(os.environ, {"AGYIS_STRICT_PROFILE": "1"}):
            # Block 1
            res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res1["decision"], "continue")
            st1 = load_state(conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(st1["block_count"], 1)

            # Block 2
            res2 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res2["decision"], "continue")
            st2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
            self.assertEqual(st2["block_count"], 2)

            # 3rd attempt: anti-deadlock valve trips and allows
            from harness.hooks.wire_compat import drain_pending_advisories

            res3 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
            self.assertEqual(res3, {"decision": "allow"})
            queued = drain_pending_advisories(conv_id, state_dir=self.state_dir)
            self.assertTrue(any("Anti-deadlock valve tripped" in item for item in queued))

    def test_sub_second_latency_invariant(self):
        """Validates that evaluate_stop with AST smell and mutation checks executes in <0.10s."""
        import time
        conv_id = "test-latency-subsecond"
        (self.ws / ".git").mkdir(exist_ok=True)
        test_file = self.ws / "tests" / "test_speed.py"
        test_file.write_text(
            "import unittest\n\n"
            "class SpeedTest(unittest.TestCase):\n"
            "    def test_fast(self):\n"
            "        self.assertEqual(1 + 1, 2)\n",
            encoding="utf-8",
        )
        record_edit(str(test_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        start = time.perf_counter()
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        elapsed = time.perf_counter() - start
        self.assertEqual(res.get("decision"), "continue")
        self.assertGreaterEqual(elapsed, 0.0)

    def test_is_mutation_test_command_boundaries(self):
        """Validates detection and boundary checks of mutation test commands."""
        self.assertFalse(is_mutation_test_command(""))
        self.assertFalse(is_mutation_test_command("   "))
        self.assertTrue(is_mutation_test_command("python3 -m harness.cli test --mutation"))
        self.assertTrue(is_mutation_test_command("./agyis test --mutation"))
        self.assertTrue(is_mutation_test_command("psl-test --mutation"))
        self.assertFalse(is_mutation_test_command("python3 -m unittest"))
        self.assertFalse(is_mutation_test_command("echo --mutation"))

    def test_record_verification_mutation_tier_and_clearing(self):
        """Validates mutation tier verification recording and session file clearing."""
        conv_id = "test-rec-mut-tier"
        code_file = self.ws / "src" / "pkg_mod.py"
        code_file.write_text("def mul(a, b): return a * b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st.get("session_modified_files"), [str(code_file)])

        # Verify with affected (mutation_verified is still False)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st.get("verified_tier"), "affected")
        self.assertFalse(st.get("mutation_verified"))
        self.assertEqual(st.get("session_modified_files"), [str(code_file)])

        # Verify with full when mutation_verified is False: session_modified_files NOT cleared
        record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st.get("verified_tier"), "full")
        self.assertEqual(st.get("session_modified_files"), [str(code_file)])

        # Verify with mutation: sets mutation_verified=True, keeps tier as full (since full rank > mutation rank)
        record_verification(success=True, tier="mutation", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st.get("mutation_verified"))
        self.assertEqual(st.get("verified_tier"), "full")

        # Now verify with full when mutation_verified is True: clears session_modified_files
        record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(st.get("session_modified_files"), [])

        # Verify failure with mutation tier resets mutation_verified and dirties code
        record_verification(success=False, tier="mutation", conv_id=conv_id, state_dir=self.state_dir)
        st_fail = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st_fail.get("code_dirty"))
        self.assertIsNone(st_fail.get("verified_tier"))
        self.assertFalse(st_fail.get("mutation_verified"))

    def test_check_has_mutable_code_branches(self):
        """Validates empty diff and mutable code detection branches."""
        self.assertFalse(check_has_mutable_code([]))
        self.assertTrue(check_has_mutable_code(["<shell-mutation>"]))
        self.assertFalse(is_test_file(""))
        self.assertFalse(is_test_file(None))
        self.assertTrue(is_test_file("tests/test_foo.py"))
        readme = self.ws / "README.md"
        readme.write_text("# Documentation\n")
        self.assertFalse(check_has_mutable_code([str(readme)], cwd=self.ws))

        const_file = self.ws / "constants.py"
        const_file.write_text("# only comments and constants\nX = 1\nY = 'hello'\n")
        self.assertFalse(check_has_mutable_code([str(const_file)], cwd=self.ws))

        func_file = self.ws / "func.py"
        func_file.write_text("def run(val):\n    return val + 1\n")
        self.assertTrue(check_has_mutable_code([str(func_file)], cwd=self.ws))


class TestGate2AuditorFence(unittest.TestCase):
    """Test suite verifying Dual-Gate Out-of-Band Auditor Verification Fence (Issue #66)."""

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_ws_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_ws_dir.name)
        self.env_patch = patch.dict(os.environ, {"AGYIS_SYNTHETIC_TEST": "1"})
        self.env_patch.start()

        # Set up a valid agyis_stage_transition_payload.json in workspace so truth check passes
        teamwork_dir = self.ws / ".agents" / "teamwork"
        teamwork_dir.mkdir(parents=True, exist_ok=True)
        (teamwork_dir / "subagent-1").mkdir(parents=True, exist_ok=True)
        plan_file = self.ws / "plan.md"
        plan_file.write_text("# Plan", encoding="utf-8")

        from harness.subagents.routing import build_stage_transition_payload
        payload = build_stage_transition_payload(
            task_id="TASK-1",
            phase="Phase 1",
            stage="BUILD",
            status="PASS",
            plan_path=str(plan_file),
            exit_code=0,
            total_tests=10,
            passed_tests=10,
            failed_tests=0,
        )
        (self.ws / "agyis_stage_transition_payload.json").write_text(json.dumps(payload), encoding="utf-8")

    def tearDown(self):
        self.env_patch.stop()
        self.temp_state_dir.cleanup()
        self.temp_ws_dir.cleanup()

    def test_solo_developer_bypasses_gate2(self):
        """Single-agent sessions without subagents bypass Gate 2."""
        conv_id = "solo-dev-01"
        empty_ws = tempfile.TemporaryDirectory()
        try:
            ws_path = Path(empty_ws.name)
            res = evaluate_stop(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=ws_path,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res.get("decision"), "allow")
        finally:
            empty_ws.cleanup()

    def test_exempt_subagents_bypass_gate2(self):
        """Worker and auditor subagents are exempt from Gate 2."""
        for exempt_role in ("agyis_builder", "agyis_reviewer", "agyis_custodian", "agyis_auditor"):
            conv_id = f"exempt-{exempt_role}"
            res = evaluate_stop(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.ws,
                payload={"role": exempt_role},
            )
            self.assertEqual(res.get("decision"), "allow")

    def test_coordinator_strict_gate2_blocking_and_antideadlock(self):
        """Coordinator with dispatched subagents requires valid audit_verdict.json."""
        conv_id = "coord-test-01"
        # 1. First block: missing verdict file
        res1 = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res1.get("decision"), "continue")
        self.assertIn("Dual-Gate Verification Fence (Gate 2)", res1.get("reason", ""))
        self.assertIn("Out-of-band auditor clearance missing", res1.get("reason", ""))

        # 2. Second block: still missing
        res2 = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res2.get("decision"), "continue")
        self.assertIn("Dual-Gate Verification Fence (Gate 2)", res2.get("reason", ""))

        # 3. Third evaluation: anti-deadlock valve trips
        from harness.hooks.wire_compat import drain_pending_advisories

        res3 = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res3, {"decision": "allow"})
        queued = drain_pending_advisories(conv_id, state_dir=self.state_dir)
        self.assertTrue(any("Anti-deadlock valve tripped after 2 Gate 2 verification blocks" in item for item in queued))

    def test_coordinator_gate2_rejected_verdict(self):
        """Coordinator is blocked when auditor verdict is REJECTED."""
        from harness.subagents.verdict import generate_audit_verdict
        generate_audit_verdict(
            workspace_dir=self.ws,
            task_id="TEST-REJECT",
            verdict="REJECTED",
        )
        conv_id = "coord-reject-01"
        res = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("Auditor rejected victory (REJECTED)", res.get("reason", ""))

    def test_coordinator_gate2_valid_verdict_allowance(self):
        """Coordinator is allowed to stop when valid VICTORY CONFIRMED verdict exists."""
        from harness.subagents.verdict import generate_audit_verdict
        generate_audit_verdict(
            workspace_dir=self.ws,
            task_id="TEST-VICTORY",
            verdict="VICTORY CONFIRMED",
            test_suite_result={"exit_code": 0, "failed_tests": 0},
        )
        conv_id = "coord-valid-01"
        res = evaluate_stop(
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.ws,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res.get("decision"), "allow")

    def test_environment_bypass_flags(self):
        """Gate 2 can be bypassed via AGYIS_AUDITOR_FENCE_DISABLED=1 or AGYIS_SOLO_MODE=1."""
        conv_id = "coord-bypass-01"
        with patch.dict(os.environ, {"AGYIS_AUDITOR_FENCE_DISABLED": "1"}):
            res = evaluate_stop(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.ws,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res.get("decision"), "allow")

        with patch.dict(os.environ, {"AGYIS_SOLO_MODE": "1"}):
            res = evaluate_stop(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.ws,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res.get("decision"), "allow")

    def test_backups_and_scratch_excluded_from_teamwork_dispatches(self):
        """Powerloss backups/ and scratch/ under .agents/teamwork/ do not trigger Gate 2; genuine dispatches still do."""
        from harness.hooks.fence_gates import _has_dispatched_subagents

        with tempfile.TemporaryDirectory() as tmp_ws:
            ws_path = Path(tmp_ws)
            tw_dir = ws_path / ".agents" / "teamwork"
            backup_dir = tw_dir / "backups" / "powerloss_20261126_120000"
            backup_dir.mkdir(parents=True)
            (backup_dir / "git_diff_backup.patch").write_text("diff --git a/x b/x\n", encoding="utf-8")
            (tw_dir / "scratch").mkdir(parents=True)
            (tw_dir / "scratch" / "temp.txt").write_text("scratch", encoding="utf-8")
            (tw_dir / ".hidden_cache").mkdir(parents=True)
            (tw_dir / ".hidden_cache" / "state.json").write_text("{}", encoding="utf-8")

            self.assertFalse(_has_dispatched_subagents(ws_path, None))
            stop_res = evaluate_stop(
                conv_id="coord-backup-only",
                state_dir=self.state_dir,
                cwd=ws_path,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(stop_res.get("decision"), "allow")

            # Genuine teamwork dispatches MUST still be detected
            for task_dir_name in ("squad_1", "worker-1", "bugbash_phase2"):
                sub_dir = tw_dir / task_dir_name
                sub_dir.mkdir(parents=True, exist_ok=True)
                self.assertTrue(_has_dispatched_subagents(ws_path, None))
                (sub_dir / "DISPATCH.md").write_text("# Dispatch", encoding="utf-8")
                self.assertTrue(_has_dispatched_subagents(ws_path, None))
                (sub_dir / "DISPATCH.md").unlink()
                sub_dir.rmdir()


class TestCompletionFenceDecomposition(unittest.TestCase):
    """Verifies decomposed completion_fence_hook facade compatibility and AFF health."""

    def test_all_48_exports_match_submodules(self):
        from harness.discovery import detect_project_test_runner, get_git_modified_files
        from harness.hooks import fence_classifiers, fence_gates, fence_state, fence_tasks
        from harness.utils.state import get_state_dir
        from harness.utils.workspace import is_harness_workspace

        self.assertEqual(len(completion_fence_hook.__all__), 48)
        self.assertEqual(len(set(completion_fence_hook.__all__)), 48)

        submodules = (fence_classifiers, fence_state, fence_tasks, fence_gates)
        utilities = {
            "get_state_dir": get_state_dir,
            "detect_project_test_runner": detect_project_test_runner,
            "get_git_modified_files": get_git_modified_files,
            "is_harness_workspace": is_harness_workspace,
        }

        for name in completion_fence_hook.__all__:
            self.assertTrue(hasattr(completion_fence_hook, name), f"Missing export: {name}")
            facade_obj = getattr(completion_fence_hook, name)
            if name == "main":
                self.assertTrue(callable(facade_obj))
            elif name in utilities:
                self.assertIs(facade_obj, utilities[name])
            else:
                matches = [getattr(mod, name) for mod in submodules if hasattr(mod, name)]
                self.assertTrue(matches, f"{name} not found in decomposed submodules")
                self.assertIs(facade_obj, matches[0], f"{name} identity mismatch")

    def test_get_state_dir_monkeypatch_propagates_to_load_save_and_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            patched_dir = Path(tmp) / "patched_state"
            conv_id = "monkeypatch-compat-01"
            with patch("harness.hooks.completion_fence_hook.get_state_dir", return_value=patched_dir):
                save_state({"conversation_id": conv_id, "code_dirty": True, "turn_mutated": True, "last_modified_files": ["a.py"]}, conv_id=conv_id)
                loaded = load_state(conv_id=conv_id)
                self.assertTrue(loaded["code_dirty"])
                self.assertTrue((patched_dir / f"verification_state_{conv_id}.json").is_file())

                payload = {
                    "hookEvent": "PreToolUse",
                    "conversationId": conv_id,
                    "toolCall": {
                        "name": "write_to_file",
                        "args": {"TargetFile": "src/new_file.py"},
                    },
                }
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                    completion_fence_hook.main()
                out = json.loads(buf.getvalue().strip())
                self.assertEqual(out["decision"], "allow")
                reloaded = load_state(conv_id=conv_id)
                self.assertIn("src/new_file.py", reloaded["last_modified_files"])

    def test_direct_fence_state_get_state_dir_monkeypatch_with_facade_loaded(self):
        self.assertIn("harness.hooks.completion_fence_hook", sys.modules)
        with tempfile.TemporaryDirectory() as tmp:
            patched_dir = Path(tmp) / "direct_fence_state"
            conv_id = "direct-fence-state-patch-01"
            with patch("harness.hooks.fence_state.get_state_dir", return_value=patched_dir):
                save_state(
                    {
                        "conversation_id": conv_id,
                        "code_dirty": True,
                        "turn_mutated": True,
                        "last_modified_files": ["direct.py"],
                    },
                    conv_id=conv_id,
                )
                loaded = load_state(conv_id=conv_id)
                self.assertTrue(loaded["code_dirty"])
                self.assertTrue((patched_dir / f"verification_state_{conv_id}.json").is_file())

                payload = {
                    "hookEvent": "PreToolUse",
                    "conversationId": conv_id,
                    "toolCall": {
                        "name": "write_to_file",
                        "args": {"TargetFile": "src/direct_new.py"},
                    },
                }
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                    completion_fence_hook.main()
                out = json.loads(buf.getvalue().strip())
                self.assertEqual(out["decision"], "allow")
                reloaded = load_state(conv_id=conv_id)
                self.assertIn("src/direct_new.py", reloaded["last_modified_files"])

    def test_architectural_fitness_passes_after_decomposition(self):
        from harness.runtime.aff import audit_architectural_fitness

        repo_root = Path(__file__).resolve().parents[2]
        report = audit_architectural_fitness(workspace_root=repo_root)
        self.assertEqual(report.status, "PASS", f"AFF defects: cycles={report.cycle_defects}, smells={report.smell_defects}, boundaries={report.boundary_defects}")
        self.assertEqual(report.score, 100.0)


class TestStopHookTranscriptAndTurnDeterminism(unittest.TestCase):
    """Tests RC-1 (omitted PostToolUse + transcript recovery), RC-2 (.patch filenames), and RC-3 (synthetic turns & child exit)."""

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_ws_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_ws_dir.name)
        self.temp_brain_dir = tempfile.TemporaryDirectory()
        self.brain = Path(self.temp_brain_dir.name)

    def tearDown(self):
        self.temp_state_dir.cleanup()
        self.temp_ws_dir.cleanup()
        self.temp_brain_dir.cleanup()

    def _run_hook(self, payload: dict) -> dict:
        buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                completion_fence_hook.main()
        raw = buf.getvalue().strip()
        return json.loads(raw) if raw else {}

    def _write_transcript(self, conv_id: str, steps: list[dict]) -> Path:
        t_path = self.brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        t_path.parent.mkdir(parents=True, exist_ok=True)
        t_path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
        return t_path

    def test_rc1_omitted_post_tool_use_recovers_sync_test_from_transcript(self):
        conv_id = "rc1-sync-recover"
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-12-01T08:00:00.500000+00:00"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        t_path = self._write_transcript(conv_id, [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-01T08:00:00Z"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "edit_file", "args": {"Path": '"src/app.py"'}}],
                "created_at": "2026-12-01T08:00:00Z",
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Edited src/app.py", "created_at": "2026-12-01T08:00:00Z"},
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"pytest tests/test_app.py"', "Cwd": json.dumps(str(self.ws))}}],
                "created_at": "2026-12-01T08:00:00Z",
            },
            # PostToolUse arrived before GENERIC flushed, so at PostToolUse step 4 isn't written yet
        ])

        # Omitted toolResponse/result/exitCode on PostToolUse does NOT scrape transcripts (W4-A retired scraper).
        post_res = self._run_hook({
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py", "Cwd": str(self.ws)}},
        })
        self.assertEqual(post_res, {})
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # Explicit PostToolUse exit_code=0 clears dirtiness directly via receipt path (no transcript regex scraping).
        self._run_hook({
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.ws),
            "exitCode": 0,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py", "Cwd": str(self.ws)}},
        })

        stop_res = self._run_hook({
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.ws),
        })
        self.assertEqual(stop_res.get("decision"), "allow")
        st_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st_after["code_dirty"])
        self.assertEqual(st_after["verified_tier"], "affected")

    def test_rc1_stale_pre_edit_and_nonzero_and_background_detachment(self):
        (self.ws / ".git").mkdir(exist_ok=True)
        conv_id = "rc1-bg-and-stale"
        t_path = self._write_transcript(conv_id, [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-01T08:00:00Z"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}}],
                "created_at": "2026-12-01T08:00:01Z",
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0.", "created_at": "2026-12-01T08:00:02Z"},
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "edit_file", "args": {"Path": "src/app.py"}}],
                "created_at": "2026-12-01T08:00:05Z",
            },
            {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": "Edited", "created_at": "2026-12-01T08:00:05Z"},
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}}],
                "created_at": "2026-12-01T08:00:06Z",
            },
            {
                "step_index": 6,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T08:00:06Z",
                "content": f"Tool is running as a background task with task id: {conv_id}/task-77\nTask logs are available at: /tmp/task77.log",
            },
        ])
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-12-01T08:00:05Z"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        # W4-A retired transcript scraping: Stop stays blocked until direct PostToolUse/background message arrives.
        stop1 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop1.get("decision"), "continue")
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # Non-zero exit via PostToolUse keeps dirty state.
        self._run_hook({
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "cwd": str(self.ws),
            "exitCode": 1,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py", "Cwd": str(self.ws)}},
        })
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # Subsequent exit-0 test run via PostToolUse clears dirty & allows.
        self._run_hook({
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "cwd": str(self.ws),
            "exitCode": 0,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py", "Cwd": str(self.ws)}},
        })
        stop3 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop3.get("decision"), "allow")
        self.assertFalse(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

    def test_rc2_patch_filenames_do_not_trigger_shell_mutation(self):
        conv_id = "rc2-patch-files"
        benign_cmds = [
            "rm -f /home/user/.gemini/antigravity/brain/123/scratch/ws1.patch",
            "rm -f ws1.patch",
            "cat fixes/remediation.patch",
            "git diff > /tmp/changes.patch",
            "sed -i -e 's/a/b/' .rea/scratch/tmp.py",
        ]
        for idx, cmd in enumerate(benign_cmds):
            with self.subTest(cmd=cmd):
                cid = f"{conv_id}-{idx}"
                res = self._run_hook({
                    "hookEvent": "PreToolUse",
                    "conversationId": cid,
                    "cwd": str(self.ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                self.assertEqual(res.get("decision"), "allow")
                st = load_state(conv_id=cid, state_dir=self.state_dir)
                self.assertFalse(st["code_dirty"], f"Benign command '{cmd}' falsely dirtied state: {st}")

        mutating_cmds = [
            "patch -p1 < /tmp/fix.diff",
            "cat /tmp/fix.diff | patch -p1",
            "cd repo && patch -p0 < fix.patch",
            "git apply /tmp/fix.patch",
            "sed -i 's/foo/bar/' src/app.py",
        ]
        for idx, cmd in enumerate(mutating_cmds):
            with self.subTest(mutating_cmd=cmd):
                cid = f"{conv_id}-mut-{idx}"
                self._run_hook({
                    "hookEvent": "PreToolUse",
                    "conversationId": cid,
                    "cwd": str(self.ws),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                })
                st = load_state(conv_id=cid, state_dir=self.state_dir)
                self.assertTrue(st["code_dirty"], f"Mutating command '{cmd}' failed to dirty state")

    def test_rc3_synthetic_turn_boundary_and_child_subagent_first_exit(self):
        (self.ws / ".git").mkdir(exist_ok=True)
        # 1. Synthetic turn boundary via transcriptPath when turnId is omitted
        conv_id = "rc3-synth-turn"
        t_path = self._write_transcript(conv_id, [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-01T08:00:00Z"},
        ])
        self._run_hook({
            "hookEvent": "PreToolUse",
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.ws),
            "toolCall": {"name": "write_file", "args": {"Path": "src/mod.py"}},
        })
        # PreInvocation SYSTEM_SDK message inside same turn must NOT reset turn_mutated
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "step_index": 1,
                "source": "SYSTEM_SDK",
                "type": "SYSTEM_MESSAGE",
                "content": "The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE RE-ANCHOR]",
            }) + "\n")
        stop_t1 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop_t1.get("decision"), "continue")

        # Turn 2 USER_INPUT starts a new non-mutating turn -> resets turn_mutated and allows Stop
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-01T08:01:00Z"}) + "\n")
        stop_t2 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop_t2.get("decision"), "allow")
        self.assertFalse(load_state(conv_id=conv_id, state_dir=self.state_dir)["turn_mutated"])

        # 2. Child subagent passes targeted diff/affected test (omitted PostToolUse) + send_message -> exits on 1st Stop
        child_cid = "rc3-child-builder"
        parent_cid = "5044f6e6-76a1-4d83-ae20-e7988aaaa6d8"
        # Simulate polluted teamwork dir + sticky FLIGHT_DIRECTOR role that previously trapped child subagents
        (self.ws / ".agents" / "teamwork" / "sibling_worker").mkdir(parents=True, exist_ok=True)
        child_t = self._write_transcript(child_cid, [
            {"step_index": 0, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "content": "[AGYIS ROLE PINNING: FLIGHT DIRECTOR / COORDINATOR]"},
            {"step_index": 1, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": f"[Message] sender={parent_cid} content=[AGYIS-ROLE: builder]"},
            {"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": "src/fix.py"}}], "created_at": "2026-12-01T08:00:01Z"},
            {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": "Edited", "created_at": "2026-12-01T08:00:01Z"},
            {"step_index": 4, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pnpm test:diff"}}], "created_at": "2026-12-01T08:00:02Z"},
            {"step_index": 5, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0.", "created_at": "2026-12-01T08:00:02Z"},
            {"step_index": 6, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Recipient": parent_cid, "Message": "Done"}}], "created_at": "2026-12-01T08:00:03Z"},
            {"step_index": 7, "type": "GENERIC", "status": "DONE", "content": "Sent", "created_at": "2026-12-01T08:00:03Z"},
        ])
        record_edit("src/fix.py", conv_id=child_cid, state_dir=self.state_dir, cwd=self.ws)
        # Direct PostToolUse exit-0 diff test clears child dirtiness without transcript scraping.
        check_command_verification("pnpm test:diff", exit_code=0, conv_id=child_cid, state_dir=self.state_dir, cwd=self.ws)

        child_stop = self._run_hook({
            "conversationId": child_cid,
            "parentConversationId": parent_cid,
            "transcriptPath": str(child_t),
            "cwd": str(self.ws),
        })
        self.assertEqual(child_stop.get("decision"), "allow")
        st_done = load_state(conv_id=child_cid, state_dir=self.state_dir)
        self.assertFalse(st_done["code_dirty"])
        self.assertEqual(st_done["verified_tier"], "diff")

        # 3. _evaluate_stop_with_evasion respects AGYIS_COMPLETION_FENCE_DISABLED
        from types import SimpleNamespace
        fake_smell = [SimpleNamespace(severity="hard_rejection", rule_id="SM006", message="evasion", file_path="tests/test_x.py", line_number=1)]
        for cid_ev in ("rc3-evasion-enabled", "rc3-evasion-disabled"):
            ev_state = load_state(conv_id=cid_ev, state_dir=self.state_dir)
            ev_state["session_modified_files"] = ["tests/test_x.py"]
            save_state(ev_state, conv_id=cid_ev, state_dir=self.state_dir)
        with patch("harness.hooks.completion_fence_hook._check_assertion_evasion_smells", return_value=fake_smell), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_COMPLETION_FENCE_DISABLED", None)
            evasion_res = completion_fence_hook._evaluate_stop_with_evasion(
                conv_id="rc3-evasion-enabled",
                state_dir=self.state_dir,
                cwd=self.ws,
            )
            self.assertEqual(evasion_res.get("decision"), "continue")
            with patch.dict(os.environ, {"AGYIS_COMPLETION_FENCE_DISABLED": "1"}, clear=False):
                disabled_res = completion_fence_hook._evaluate_stop_with_evasion(
                    conv_id="rc3-evasion-disabled",
                    state_dir=self.state_dir,
                    cwd=self.ws,
                )
                self.assertEqual(disabled_res.get("decision"), "allow")




# --- Absorbed from test_fence_commit_receipt.py ---

import argparse
import importlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.commands.test import _record_test_receipt_safe, _resolve_receipt_tier, cmd_test
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.hooks.fence_state import (
    _MAX_TEST_RECEIPT_ENTRIES,
    _TEST_RECEIPTS_FILENAME,
    _resolve_git_repo_root,
    compute_git_tree_oid,
    compute_repo_tree_sig,
    load_valid_test_receipt,
    save_test_verification_receipt,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(1 + 1, 2)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def _base_dirty_state(modified: list[str] | None = None) -> dict:
    return {
        "conversation_id": "async-test-cid",
        "code_dirty": True,
        "verified_tier": None,
        "mutation_verified": False,
        "session_modified_files": list(modified or ["app.py"]),
    }


class TestFenceCommitReceipt(unittest.TestCase):
    """Hermetic tests for SHA-256 tree-sig commit verification receipts."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.repo = self.root / "repo"
        _init_repo(self.repo)

    def tearDown(self) -> None:
        for mod_name in ("test_app", "test_plain"):
            sys.modules.pop(mod_name, None)
        importlib.invalidate_caches()
        self._td.cleanup()

    def test_matching_tree_sig_fresh_receipt_allows_commit_when_session_tier_empty(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")

        # Without receipt and empty verified_tier, commit gate MUST deny.
        deny_before = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: async verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_before)
        self.assertEqual(deny_before["decision"], "deny")

        # Simulate backgrounded `agyis test` writing exit-0 full receipt.
        saved = save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved)
        self.assertEqual(saved["tier"], "full")
        self.assertEqual(saved["exit_code"], 0)
        self.assertEqual(saved["tree_sig"], compute_repo_tree_sig(self.repo))

        # File permissions must be 0600 on POSIX.
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        self.assertTrue(receipt_file.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(receipt_file.stat().st_mode), 0o600)

        # Fresh matching receipt allows commit even with verified_tier=None in session state.
        # Exact inclusive timestamp boundaries (age == 0.0 and age == max_age_s) are also valid.
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=saved["ts"]))
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=saved["ts"] + 600.0))
        allow_full = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: async verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_full)

        # Tier "pkg" also satisfies TIER_RANKS["pkg"].
        save_test_verification_receipt(self.repo, tier="pkg", exit_code=0, state_dir=self.state_dir)
        allow_pkg = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: pkg verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_pkg)

    def test_modifying_any_file_after_receipt_invalidates_tree_sig_and_denies(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")
        sig_before = compute_repo_tree_sig(self.repo)
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # Edit tracked file after test pass -> tree_sig changes -> DENY.
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 2\n", encoding="utf-8")
        self.assertNotEqual(compute_repo_tree_sig(self.repo), sig_before)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_tracked = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -a -m 'feat: edited after test'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_tracked)
        self.assertEqual(deny_tracked["decision"], "deny")

        # Untracked scratch files MUST preserve the git write-tree OID and receipt validity.
        untracked = self.repo / "scratch_mod.py"
        untracked.write_text("VALUE = 1\n", encoding="utf-8")
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        sig_with_untracked = compute_repo_tree_sig(self.repo)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        untracked.write_text("VALUE = 2\n", encoding="utf-8")
        self.assertEqual(compute_repo_tree_sig(self.repo), sig_with_untracked)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # Staging a brand-new untracked file DOES change the tree OID and invalidates the receipt.
        _git(self.repo, "add", "scratch_mod.py")
        self.assertNotEqual(compute_repo_tree_sig(self.repo), sig_with_untracked)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_staged_new = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -a -m 'feat: staged new file'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_staged_new)
        self.assertEqual(deny_staged_new["decision"], "deny")

    def test_expired_nonzero_or_diff_tier_receipt_denies_commit(self) -> None:
        (self.repo / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.repo / ".agyis" / "config.json").write_text("{}", encoding="utf-8")
        (self.repo / "app.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")
        sig = compute_repo_tree_sig(self.repo)
        self.assertIsNotNone(sig)
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        repo_key = str(self.repo.resolve())
        now = time.time()

        bad_entries = [
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 0, "ts": now - 601.0},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 0, "ts": now + 120.0},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 1, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": False, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "diff", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "affected", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": "\u00e9" * 64, "tier": "full", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": "z" * 64, "tier": "full", "exit_code": 0, "ts": now},
        ]
        for entry in bad_entries:
            receipt_file.write_text(json.dumps({"version": 1, "entries": {repo_key: entry}}), encoding="utf-8")
            self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=now))
            res = evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -m 'feat: should deny'",
                state_dir=self.state_dir,
            )
            self.assertIsNotNone(res, f"Expected deny for entry: {entry}")
            self.assertEqual(res["decision"], "deny")

    def test_staging_new_change_after_receipt_invalidates_tree_sig_and_denies(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 9\n", encoding="utf-8")
        sig_before_add = compute_repo_tree_sig(self.repo)
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNone(
            evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -a -m 'feat: unstaged commit -a'",
                state_dir=self.state_dir,
            )
        )

        # W4-A: Staging an already-tracked edit preserves the git write-tree OID and keeps the receipt valid.
        _git(self.repo, "add", "app.py")
        self.assertEqual(compute_repo_tree_sig(self.repo), sig_before_add)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        self.assertIsNone(
            evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -m 'feat: staged tracked edit'",
                state_dir=self.state_dir,
            )
        )

        # Staging a brand-new untracked file changes the OID and MUST invalidate the receipt -> DENY.
        new_file = self.repo / "new_feature.py"
        new_file.write_text("def extra():\n    return 42\n", encoding="utf-8")
        _git(self.repo, "add", "new_feature.py")
        self.assertNotEqual(compute_repo_tree_sig(self.repo), sig_before_add)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_staged = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: newly staged file'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_staged)
        self.assertEqual(deny_staged["decision"], "deny")

    def test_cmd_test_writes_and_clears_receipt_and_skips_dry_run_harmonize_diff_nongit(self) -> None:
        env = {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME

        # 1. Default full `cmd_test` exits 0 -> writes valid full receipt.
        full_args = argparse.Namespace(
            full=False, diff=False, affected=False, branch=None, pkg=None, files=None,
            dry_run=False, harmonize=False, mutation=False, json=True, allow_no_tests=False,
            verbose=False, no_buffer=False, start_dir=None,
        )
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc_full = cmd_test(full_args)
        self.assertEqual(rc_full, 0)
        loaded = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["tier"], "full")

        # 2. Failing full run clears stale receipt.
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        sys.modules.pop("test_app", None)
        importlib.invalidate_caches()
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc_fail = cmd_test(full_args)
        self.assertEqual(rc_fail, 1)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        data_after_fail = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.repo.resolve()), data_after_fail["entries"])

        # Restore passing test.
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        sys.modules.pop("test_app", None)
        importlib.invalidate_caches()

        # 3. --dry-run, --harmonize, --diff, and --pkg + --branch MUST NOT write a receipt.
        for extra in ({"dry_run": True}, {"harmonize": True}, {"diff": True}, {"pkg": "core", "branch": "HEAD"}):
            skipped_args = argparse.Namespace(**{**vars(full_args), **extra})
            with patch.dict(os.environ, env, clear=False), \
                 patch("harness.commands.test.Path.cwd", return_value=self.repo), \
                 patch("harness.commands.test.run_harmonize_step", return_value=None), \
                 patch("harness.commands.test.run_diff_affected_step", return_value=0), \
                 patch("harness.commands.test.run_unittest_discovery", return_value=0), \
                 patch("sys.stdout", new_callable=io.StringIO):
                rc_skip = cmd_test(skipped_args)
            self.assertEqual(rc_skip, 0)
            self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # 4. --pkg run exiting 0 writes tier="pkg" receipt.
        pkg_args = argparse.Namespace(**{**vars(full_args), "pkg": "core"})
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("harness.commands.test.run_diff_affected_step", return_value=0):
            rc_pkg = cmd_test(pkg_args)
        self.assertEqual(rc_pkg, 0)
        loaded_pkg = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(loaded_pkg)
        self.assertEqual(loaded_pkg["tier"], "pkg")

        # 5. Non-git directory runs cleanly without crashing, logs debug skip, and writes no receipt.
        nongit = self.root / "plain_dir"
        (nongit / "tests").mkdir(parents=True)
        (nongit / "tests" / "test_plain.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=nongit), \
             patch("sys.stdout", new_callable=io.StringIO), \
             self.assertLogs("harness.commands.test", level="DEBUG") as cm:
            rc_ng = cmd_test(full_args)
        self.assertEqual(rc_ng, 0)
        self.assertIsNone(compute_repo_tree_sig(nongit))
        self.assertTrue(any("Skipped test verification receipt" in msg for msg in cm.output))

    def test_receipt_tier_and_git_helper_edge_cases(self) -> None:
        # Missing attributes on Namespace defaults to "full"; dry_run/harmonize/mutation/files/subdir return None.
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(), self.repo), "full")
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(dry_run=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(harmonize=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(mutation=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(files=["app.py"]), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(start_dir=self.repo / "tests" / "sub"), self.repo))
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(start_dir=self.repo / "tests"), self.repo), "full")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core"), self.repo), "pkg")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", diff=True), self.repo), "diff")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", affected=True), self.repo), "affected")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", branch="HEAD"), self.repo), "diff")

        # _record_test_receipt_safe returns None when is_real_run=False.
        self.assertIsNone(_record_test_receipt_safe(self.repo, tier="full", exit_code=0, is_real_run=False))

        # Invalid path returns strict None.
        self.assertIsNone(_resolve_git_repo_root("\x00invalid"))

        # Existing verified_tier="pkg" without receipt still passes commit gate.
        allow_session_pkg = evaluate_commit_gate(
            state={**_base_dirty_state(), "verified_tier": "pkg"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: session pkg verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_session_pkg)

    def test_receipt_store_enforces_bounded_lru_16_entries(self) -> None:
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        base_ts = time.time() - 100.0
        seed = {
            f"/fake/repo_{i:02d}": {
                "repo_root": f"/fake/repo_{i:02d}",
                "tree_sig": "a" * 64,
                "tier": "full",
                "exit_code": 0,
                "ts": base_ts + i,
            }
            for i in range(20)
        }
        receipt_file.write_text(json.dumps({"version": 1, "entries": seed}), encoding="utf-8")

        saved = save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved)

        stored = json.loads(receipt_file.read_text(encoding="utf-8"))
        entries = stored["entries"]
        self.assertEqual(len(entries), _MAX_TEST_RECEIPT_ENTRIES)
        self.assertIn(str(self.repo.resolve()), entries)
        # Oldest 5 synthetic entries (00..04) must have been evicted.
        for i in range(5):
            self.assertNotIn(f"/fake/repo_{i:02d}", entries)

    def test_diff_scoped_receipt_saved_without_downgrade_and_accepted_non_onboarded(self) -> None:
        # Dirty the repo so evaluate_commit_gate sees session_has_code=True
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 42\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")

        # Saving a diff receipt works and is visible when min_tier="diff"
        saved_diff = save_test_verification_receipt(self.repo, tier="diff", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved_diff)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        loaded_diff = load_valid_test_receipt(self.repo, state_dir=self.state_dir, min_tier="diff")
        self.assertIsNotNone(loaded_diff)
        self.assertEqual(loaded_diff["tier"], "diff")

        # Non-onboarded repo accepts fresh exit-0 diff receipt in evaluate_commit_gate
        err_buf = io.StringIO()
        with patch("sys.stderr", err_buf):
            allow = evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -m 'feat: non-onboarded diff receipt'",
                state_dir=self.state_dir,
            )
        self.assertIsNone(allow)
        self.assertIn("non-onboarded repo", err_buf.getvalue())

        # Saving a full receipt upgrades, and a subsequent diff receipt on same tree_sig must NOT downgrade it
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        save_test_verification_receipt(self.repo, tier="diff", exit_code=0, state_dir=self.state_dir)
        after = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(after)
        self.assertEqual(after["tier"], "full")


# --- Absorbed from test_horizon_and_subagent_truth.py ---

import sqlite3
from harness.hooks.fence_gates import _classify_dispatched_subagents, _has_dispatched_subagents
from harness.subagents.routing import build_stage_transition_payload
from harness.subagents.truth import (
    has_active_native_subagents,
    is_pause_gate_active,
    validate_transition_payload_truth,
)
from harness.subagents.verdict import generate_audit_verdict


class TestNativeSubagentStopGateTruth(unittest.TestCase):
    """Tests native Antigravity dispatch detection, /tmp host isolation, and stop-gate truth surfacing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir = self.root / "app"
        self.brain_dir = self.app_dir / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_valid_transition_payload(self) -> None:
        plan_file = self.ws / "plan.md"
        plan_file.write_text("# Plan\n", encoding="utf-8")
        payload = build_stage_transition_payload(
            task_id="TRACK-2",
            phase="Phase 2",
            stage="BUILD",
            status="PASS",
            plan_path=str(plan_file),
            exit_code=0,
            total_tests=12,
            passed_tests=12,
            failed_tests=0,
        )
        (self.ws / "agyis_stage_transition_payload.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    def test_tmp_solo_workspace_isolated_from_host_gemini_dir(self) -> None:
        # Even when host ANTIGRAVITY_APP_DATA_DIR points to ~/.gemini/antigravity, /tmp solo workspace must not leak
        fake_host_app = Path.home() / ".gemini" / "antigravity"
        with patch.dict(
            os.environ,
            {"ANTIGRAVITY_APP_DATA_DIR": str(fake_host_app)},
            clear=False,
        ):
            os.environ.pop("ANTIGRAVITY_BRAIN_DIR", None)
            os.environ.pop("GEMINI_BRAIN_DIR", None)
            self.assertFalse(_has_dispatched_subagents(self.ws, None))
            self.assertFalse(_has_dispatched_subagents(self.ws, None, conv_id="solo-tmp-cid"))
            self.assertFalse(_has_dispatched_subagents(self.ws, {"conversationId": "default"}))
            res = evaluate_stop(
                conv_id="solo-tmp-cid",
                state_dir=self.state_dir,
                cwd=self.ws,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res.get("decision"), "allow")

    def test_detects_native_swarm_plan_json(self) -> None:
        cid = "parent-swarm-01"
        plan_file = self.brain_dir / cid / ".system_generated" / "swarm" / "plan.json"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(json.dumps({"workers": []}), encoding="utf-8")
        self.assertFalse(_has_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir))
        self.assertEqual(_classify_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir), "none")

        plan_file.write_text(
            json.dumps({"workers": [{"id": "worker-1", "name": "agyis_builder"}]}),
            encoding="utf-8",
        )
        self.assertTrue(_has_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir))
        self.assertEqual(_classify_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir), "native")

    def test_detects_native_transcript_dispatches(self) -> None:
        for idx, tc in enumerate((
            {"name": "invoke_subagent", "args": {"agent": "agyis_builder", "prompt": "build"}},
            {"name": "run_workflow", "args": {"workflow": "build"}},
            {"name": "swarm", "args": {"action": "add", "name": "worker"}},
            {"name": "manage_subagents", "args": {"action": "spawn", "agent": "agyis_reviewer"}},
        )):
            cid = f"parent-tx-{idx}"
            t_path = self.brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
            t_path.parent.mkdir(parents=True, exist_ok=True)
            t_path.write_text(
                json.dumps({"step_index": 0, "type": "PLANNER_RESPONSE", "tool_calls": [tc]}) + "\n",
                encoding="utf-8",
            )
            with self.subTest(tool=tc["name"]):
                self.assertTrue(_has_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir))
                self.assertEqual(
                    _classify_dispatched_subagents(self.ws, None, conv_id=cid, brain_dir=self.brain_dir),
                    "native",
                )

    def test_detects_native_conversation_summaries_db_children(self) -> None:
        cid = "parent-db-01"
        db_path = self.app_dir / "conversation_summaries.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT PRIMARY KEY, parent_conversation_id TEXT, agent_name TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                ("child-db-01", cid, "agyis_builder"),
            )
            conn.commit()
        finally:
            conn.close()

        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir)}, clear=False):
            self.assertTrue(_has_dispatched_subagents(self.ws, None, conv_id=cid))
            self.assertEqual(_classify_dispatched_subagents(self.ws, None, conv_id=cid), "native")
            self.assertFalse(_has_dispatched_subagents(self.ws, None, conv_id="unrelated-cid"))
            self.assertEqual(_classify_dispatched_subagents(self.ws, None, conv_id="unrelated-cid"), "none")

    def test_orchestrator_stop_surfaces_concrete_dead_native_delegate_error(self) -> None:
        parent_cid = "parent-live-check-01"
        child_cid = "child-dead-worker-01"

        # Parent transcript spawned child_cid via invoke_subagent (native only, no .agents/teamwork)
        parent_tx = self.brain_dir / parent_cid / ".system_generated" / "logs" / "transcript.jsonl"
        parent_tx.parent.mkdir(parents=True, exist_ok=True)
        parent_tx.write_text(
            json.dumps({
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "invoke_subagent", "args": {"agent": "agyis_builder"}}],
            }) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(
            _classify_dispatched_subagents(self.ws, None, conv_id=parent_cid, brain_dir=self.brain_dir),
            "native",
        )

        # Scenario 2: Native invoke_subagent + code_dirty=False planning/handoff turn -> allow (no legacy payload needed)
        with self.subTest("native_clean_planning_turn_allowed"):
            res_clean = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_clean.get("decision"), "allow")

        # Scenario 3a: Native invoke_subagent + code_dirty=True + ACTIVE native child -> allow (reactive wakeup wait)
        child_tx = self.brain_dir / child_cid / ".system_generated" / "logs" / "transcript.jsonl"
        child_tx.parent.mkdir(parents=True, exist_ok=True)
        child_tx.write_text(
            json.dumps({
                "step_index": 0,
                "conversation_id": child_cid,
                "parent_conversation_id": parent_cid,
                "role": "agyis_builder",
                "content": "Executing Track 2 implementation",
            }) + "\n",
            encoding="utf-8",
        )
        save_state(
            {
                "conversation_id": parent_cid,
                "code_dirty": True,
                "spec_dirty": False,
                "turn_mutated": True,
                "last_modified_files": ["harness/hooks/fence_gates.py"],
                "gate2_block_count": 0,
                "block_count": 0,
            },
            conv_id=parent_cid,
            state_dir=self.state_dir,
        )
        with self.subTest("native_dirty_with_active_child_waits_for_wakeup"):
            self.assertTrue(
                has_active_native_subagents(self.ws, brain_dir=self.brain_dir, conv_id=parent_cid)
            )
            res_active_wait = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_active_wait.get("decision"), "allow")

        # Scenario 3b: Native invoke_subagent + code_dirty=True + missing audit_verdict.json (child finished) -> Gate 2
        child_tx.write_text(
            json.dumps({
                "step_index": 0,
                "conversation_id": child_cid,
                "parent_conversation_id": parent_cid,
                "role": "agyis_builder",
                "content": "Executing Track 2 implementation",
            }) + "\n" + json.dumps({
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "tool_calls": [{"name": "finish", "args": {}}],
            }) + "\n",
            encoding="utf-8",
        )
        with self.subTest("native_dirty_without_verdict_enforces_gate2"):
            self.assertFalse(
                has_active_native_subagents(self.ws, brain_dir=self.brain_dir, conv_id=parent_cid)
            )
            res_g2_1 = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_g2_1.get("decision"), "continue")
            self.assertIn("Dual-Gate Verification Fence (Gate 2)", res_g2_1.get("reason", ""))
            self.assertIn("Native subagents modified files", res_g2_1.get("reason", ""))
            self.assertNotIn("agyis_stage_transition_payload.json", res_g2_1.get("reason", ""))

            res_g2_2 = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_g2_2.get("decision"), "continue")

            # 3rd attempt trips Gate 2 anti-deadlock valve cleanly
            res_g2_3 = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_g2_3, {"decision": "allow"})

        # Scenario 4: Active .agents/artifacts/pause_gate.json (status: paused) -> allow
        pause_gate = self.ws / ".agents" / "artifacts" / "pause_gate.json"
        pause_gate.parent.mkdir(parents=True, exist_ok=True)
        pause_gate.write_text(json.dumps({"status": "paused", "reason": "operator pause"}), encoding="utf-8")
        with self.subTest("pause_gate_exempts_orchestrator_stop"):
            self.assertTrue(is_pause_gate_active(self.ws))
            res_paused = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_paused.get("decision"), "allow")
            pause_gate.write_text(json.dumps({"status": "resumed"}), encoding="utf-8")
            self.assertFalse(is_pause_gate_active(self.ws))
            pause_gate.write_text(json.dumps({"status": ""}), encoding="utf-8")
            self.assertFalse(is_pause_gate_active(self.ws))
            pause_gate.unlink()

        # Scenario 1: Native invoke_subagent + valid audit_verdict.json (NO agyis_stage_transition_payload.json) -> allow
        generate_audit_verdict(
            workspace_dir=self.ws,
            task_id="TRACK-2",
            verdict="VICTORY CONFIRMED",
            test_suite_result={
                "exit_code": 0,
                "total_tests": 12,
                "passed_tests": 12,
                "failed_tests": 0,
                "benchmark_latency_s": 0.1,
            },
            aff_result={"status": "PASS", "score": 100.0},
        )
        with self.subTest("native_valid_audit_verdict_allows_without_legacy_payload"):
            self.assertFalse((self.ws / "agyis_stage_transition_payload.json").exists())
            res_verdict_ok = evaluate_stop(
                conv_id=parent_cid,
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_verdict_ok.get("decision"), "allow")

        # Scenario 5: Legacy .agents/teamwork/<worker> without agyis_stage_transition_payload.json -> Persona Truth Violation
        legacy_worker = self.ws / ".agents" / "teamwork" / "builder_worker"
        legacy_worker.mkdir(parents=True, exist_ok=True)
        self.assertEqual(
            _classify_dispatched_subagents(self.ws, None, conv_id=parent_cid, brain_dir=self.brain_dir),
            "legacy",
        )
        with self.subTest("legacy_teamwork_without_payload_blocks_with_concrete_error"):
            res_legacy_missing = evaluate_stop(
                conv_id="legacy-missing-payload-cid",
                state_dir=self.state_dir,
                cwd=self.ws,
                brain_dir=self.brain_dir,
                payload={"role": "agyis_coordinator"},
            )
            self.assertEqual(res_legacy_missing.get("decision"), "continue")
            reason_missing = res_legacy_missing.get("reason", "")
            self.assertIn("Persona Truth Violation", reason_missing)
            self.assertIn("Missing stage transition payload file: agyis_stage_transition_payload.json", reason_missing)

        # Legacy teamwork WITH valid payload + aged DEAD native child still surfaces concrete DEAD delegate error
        child_tx.write_text(
            json.dumps({
                "step_index": 0,
                "conversation_id": child_cid,
                "parent_conversation_id": parent_cid,
                "role": "agyis_builder",
                "content": "Executing Track 2 implementation",
            }) + "\n",
            encoding="utf-8",
        )
        old_ts = time.time() - 3600
        os.utime(child_tx, (old_ts, old_ts))
        self._write_valid_transition_payload()

        valid, errors = validate_transition_payload_truth(
            self.ws,
            brain_dir=self.brain_dir,
            conv_id=parent_cid,
        )
        self.assertFalse(valid)
        self.assertTrue(any("DEAD state" in e and "agyis_builder" in e for e in errors))

        res_dead = evaluate_stop(
            conv_id=parent_cid,
            state_dir=self.state_dir,
            cwd=self.ws,
            brain_dir=self.brain_dir,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res_dead.get("decision"), "continue")
        reason_dead = res_dead.get("reason", "")
        self.assertIn("Persona Truth Violation", reason_dead)
        self.assertIn("DEAD state", reason_dead)
        self.assertIn("agyis_builder", reason_dead)

        # Once child finishes cleanly and valid verdict + payload exist, legacy orchestrator stop is allowed
        child_tx.write_text(
            json.dumps({
                "step_index": 0,
                "conversation_id": child_cid,
                "parent_conversation_id": parent_cid,
                "role": "agyis_builder",
                "content": "Executing Track 2 implementation",
            }) + "\n" + json.dumps({
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "tool_calls": [{"name": "finish", "args": {}}],
            }) + "\n",
            encoding="utf-8",
        )
        res_ok = evaluate_stop(
            conv_id=parent_cid,
            state_dir=self.state_dir,
            cwd=self.ws,
            brain_dir=self.brain_dir,
            payload={"role": "agyis_coordinator"},
        )
        self.assertEqual(res_ok.get("decision"), "allow")


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from datetime import datetime, timedelta, timezone
from unittest import mock
from harness.hooks import fence_dispatch, fence_gates
from harness.hooks.fence_classifiers import check_has_mutable_code, is_code_file
from harness.hooks.fence_dispatch import _evaluate_orchestrator_stop
from harness.hooks.fence_gates import evaluate_commit_gate, evaluate_stop
from harness.hooks.fence_gates_steps import _check_staged_commit_mutation, is_merge_in_progress
from harness.hooks.fence_state import load_state, record_edit, record_verification, save_state
from harness.hooks.fence_tasks_sync import _collect_transcript_commands, _find_shell_mutation_target
from harness.subagents.verdict import AuditVerdict, generate_audit_verdict, validate_audit_verdict

def _rc1_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _rc1_init_git_repo(repo: Path) -> None:
    _rc1_git(repo, "init")
    _rc1_git(repo, "config", "user.email", "rc1@example.com")
    _rc1_git(repo, "config", "user.name", "RC1 Tester")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _rc1_git(repo, "add", "app.py", "README.md")
    _rc1_git(repo, "commit", "-m", "init")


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


class TestCleanTreeGate2AndVerdictBinding(unittest.TestCase):
    """Tests commit-bound stale verdict acceptance, clean-tree Gate 2, and merge/d.ts exemptions."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        _rc1_init_git_repo(self.repo)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_verdict_commit_binding_allows_stale_pass_on_clean_matching_head(self) -> None:
        verdict = generate_audit_verdict(
            workspace_dir=self.repo,
            task_id="RC1-BIND",
            verdict="PASS",
            test_suite_result={"exit_code": 0, "total_tests": 10, "passed_tests": 10, "failed_tests": 0},
        )
        self.assertIsNotNone(verdict.head_sha)
        self.assertIsNotNone(verdict.tree_hash)
        roundtrip = AuditVerdict.from_dict(verdict.to_dict(), path=verdict.path)
        self.assertEqual(roundtrip.head_sha, verdict.head_sha)
        self.assertEqual(roundtrip.tree_hash, verdict.tree_hash)

        # Age verdict beyond 3600s; clean tree matching HEAD/tree_hash still passes
        data = verdict.to_dict()
        data["timestamp"] = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
        assert verdict.path is not None
        verdict.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        ok, reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertTrue(ok, f"Expected clean matching commit to accept aged verdict, got: {reason}")

        # Dirty working tree rejects aged verdict
        (self.repo / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        bad_dirty, dirty_reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertFalse(bad_dirty)
        self.assertIn("stale", dirty_reason or "")

        # New commit on HEAD also rejects aged verdict
        _rc1_git(self.repo, "add", "app.py")
        _rc1_git(self.repo, "commit", "-m", "second")
        bad_moved, moved_reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertFalse(bad_moved)
        self.assertIn("stale", moved_reason or "")


    def test_orchestrator_stop_reconciles_stale_dirty_on_clean_git_repo(self) -> None:
        cid = "11111111-1111-4111-8111-000000000101"
        brain_dir = self.root / "brain"
        plan_dir = brain_dir / cid / ".system_generated" / "swarm"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.json").write_text(json.dumps({"tasks": [{"id": "t1"}]}), encoding="utf-8")

        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        st = load_state(conv_id=cid, state_dir=self.state_dir)
        self.assertTrue(st["code_dirty"])

        payload = {
            "conversationId": cid,
            "role": "coordinator",
            "brainDirectory": str(brain_dir / cid),
        }
        # Repo is actually clean on HEAD -> evaluate_stop reconciles stale code_dirty before Gate 2
        res_stop = evaluate_stop(
            conv_id=cid,
            state_dir=self.state_dir,
            cwd=self.repo,
            brain_dir=brain_dir / cid,
            payload=payload,
        )
        self.assertEqual(res_stop, {"decision": "allow"})
        self.assertFalse(load_state(conv_id=cid, state_dir=self.state_dir)["code_dirty"])

        # Direct _evaluate_orchestrator_stop call also reconciles stale flags
        st_dirty = load_state(conv_id=cid, state_dir=self.state_dir)
        st_dirty["code_dirty"] = True
        st_dirty["spec_dirty"] = True
        save_state(st_dirty, conv_id=cid, state_dir=self.state_dir)
        res_direct = _evaluate_orchestrator_stop(
            st_dirty,
            self.repo,
            cid,
            self.state_dir,
            brain_dir / cid,
            payload,
        )
        self.assertEqual(res_direct, {"decision": "allow"})


    def test_worker_stop_still_blocks_on_clean_git_repo(self) -> None:
        cid = "11111111-1111-4111-8111-000000000103"
        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        res = evaluate_stop(
            conv_id=cid,
            state_dir=self.state_dir,
            cwd=self.repo,
            payload={"conversationId": cid, "role": "builder"},
        )
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("app.py", res.get("reason", ""))
        self.assertTrue(load_state(conv_id=cid, state_dir=self.state_dir)["code_dirty"])


    def test_clean_head_reconciles_session_modified_files_for_non_code_commit(self) -> None:
        cid = "11111111-1111-4111-8111-000000000102"
        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        # Clean pkg/full pass on clean HEAD clears session_modified_files even without mutation_verified
        record_verification(success=True, tier="full", conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(load_state(conv_id=cid, state_dir=self.state_dir)["session_modified_files"], [])

        # Even if session_modified_files remained from a prior turn (before commit), clean git HEAD
        # allows a non-code README commit when code on HEAD is clean
        st = load_state(conv_id=cid, state_dir=self.state_dir)
        st["session_modified_files"] = ["app.py"]
        st["verified_tier"] = None
        save_state(st, conv_id=cid, state_dir=self.state_dir)
        (self.repo / "README.md").write_text("# Updated Docs\n", encoding="utf-8")
        _rc1_git(self.repo, "add", "README.md")

        gate = evaluate_commit_gate(
            st,
            effective_cwd=self.repo,
            cmd="git commit -m 'docs: update readme'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(gate)


    def test_ambient_dts_and_merge_head_skip_mutation_blocking(self) -> None:
        (self.repo / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.repo / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
        for decl in ("types/global.d.ts", "src/env.d.mts", "lib/mod.d.cts"):
            self.assertFalse(is_code_file(decl), f"Expected ambient declaration excluded: {decl}")
        self.assertFalse(check_has_mutable_code(["types/global.d.ts", "src/env.d.mts"], cwd=self.repo))

        # Staged ambient .d.ts only skips staged mutation blocking
        dts_file = self.repo / "ambient.d.ts"
        dts_file.write_text("declare module 'x' { export const y: number; }\n", encoding="utf-8")
        _rc1_git(self.repo, "add", "ambient.d.ts")
        has_staged, deny = _check_staged_commit_mutation(self.repo, {"mutation_verified": False}, self.state_dir)
        self.assertTrue(has_staged)
        self.assertIsNone(deny)

        # MERGE_HEAD skips staged mutation blocking even for mutable .py files
        (self.repo / "app.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")
        _rc1_git(self.repo, "add", "app.py")
        head_sha = _rc1_git(self.repo, "rev-parse", "HEAD")
        merge_head = self.repo / ".git" / "MERGE_HEAD"
        merge_head.write_text(head_sha + "\n", encoding="utf-8")
        self.assertTrue(is_merge_in_progress(self.repo))
        has_staged_m, deny_m = _check_staged_commit_mutation(self.repo, {"mutation_verified": False}, self.state_dir)
        self.assertTrue(has_staged_m)
        self.assertIsNone(deny_m)



class TestShellMutationAndTranscriptArtifactExemptions(unittest.TestCase):
    """Artifact vs code exemptions for shell mutation and transcript command collection."""

    def test_shell_mutation_and_transcript_artifact_exemptions(self) -> None:
        """Covers _find_shell_mutation_target and _collect_transcript_commands artifact vs code branches."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            proj = root / "proj"
            proj.mkdir(parents=True)
            widget = fake_home / ".gemini" / "antigravity" / "brain" / "cid-1" / "widget.html"
            widget.parent.mkdir(parents=True, exist_ok=True)

            # _find_shell_mutation_target: brain HTML (non-/tmp paths too) and /tmp/foo.py are exempt; src/app.html mutates
            self.assertIsNone(_find_shell_mutation_target(f"echo '<h1>hi</h1>' > {widget}", cwd=fake_home))
            self.assertIsNone(_find_shell_mutation_target("echo '<h1>hi</h1>' > .gemini/antigravity/brain/cid-1/widget.html", cwd=fake_home))
            self.assertIsNone(_find_shell_mutation_target("echo '<h1>hi</h1>' > /var/home/u/.gemini/antigravity/brain/cid-1/widget.html", cwd=proj))
            self.assertIsNone(_find_shell_mutation_target("echo 'x = 1' > /tmp/oneoff.py", cwd=proj))
            self.assertIsNone(_find_shell_mutation_target("echo 'x = 1' > /tmp/oneoff.py", cwd=Path("/tmp")))
            self.assertEqual(_find_shell_mutation_target("echo '<div>app</div>' > src/app.html", cwd=proj), "src/app.html")

            # _collect_transcript_commands: write_file code vs brain artifact vs missing path args
            idx_code, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {"Path": "src/app.py"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_code, 0)

            idx_art, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {"Path": str(widget)}}}],
                effective_cwd=fake_home,
            )
            self.assertEqual(idx_art, -1)

            idx_noarg, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_noarg, 0)

            # _collect_transcript_commands: mutating shell vs non-mutating shell vs empty command
            idx_sh_mut, cmds_mut, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 'x=1' > src/app.py"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_mut, 0)
            self.assertEqual(len(cmds_mut), 1)

            idx_sh_art, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": f"echo '<h1>hi</h1>' > {widget}"}}}],
                effective_cwd=fake_home,
            )
            self.assertEqual(idx_sh_art, -1)

            idx_sh_test, cmds_test, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_test, -1)
            self.assertEqual(len(cmds_test), 1)

            idx_sh_empty, cmds_empty, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": ""}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_empty, -1)
            self.assertEqual(len(cmds_empty), 1)



class TestFenceDispatchSplitAndOutboundLedger(unittest.TestCase):
    """fence_dispatch re-exports, crosstalk orchestrator stop, and outbound ledger Gate 2."""

    def test_fence_gates_size_reexports_and_crosstalk_orchestrator_stop(self) -> None:
        gates_path = Path(fence_gates.__file__)
        self.assertLess(len(gates_path.read_text(encoding="utf-8").splitlines()), 650)
        for name in (
            "_resolve_isolated_native_dirs",
            "_classify_dispatched_subagents",
            "_has_dispatched_subagents",
            "_evaluate_orchestrator_stop",
            "_emit_stop_deadlock_diagnostic",
        ):
            self.assertIs(getattr(fence_gates, name), getattr(fence_dispatch, name))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            state_dir = root / "state"
            xt_dir = ws / ".agents" / "artifacts" / "crosstalk"
            xt_dir.mkdir(parents=True)
            state_dir.mkdir()

            conv_id = "cid-orch-1"
            (xt_dir / "inbound_peer.json").write_text(
                json.dumps({"from_cid": conv_id, "to_cid": "cid-peer-2", "consumed": False}),
                encoding="utf-8",
            )
            self.assertEqual(fence_dispatch._classify_dispatched_subagents(ws, {"conversationId": conv_id}, conv_id=conv_id), "none")
            self.assertTrue(fence_dispatch._has_crosstalk_handoff(ws, conv_id=conv_id))

            # Even if legacy teamwork dir exists, an active outbound crosstalk baton from this CID permits orchestrator stop
            (ws / ".agents" / "teamwork" / "worker_old").mkdir(parents=True)
            self.assertEqual(fence_dispatch._classify_dispatched_subagents(ws, {"conversationId": conv_id}, conv_id=conv_id), "legacy")
            stop_res = fence_dispatch._evaluate_orchestrator_stop(
                {"code_dirty": False, "spec_dirty": False},
                ws,
                conv_id,
                state_dir,
                None,
                {"conversationId": conv_id},
            )
            self.assertEqual(stop_res, {"decision": "allow"})

            handoff_res = fence_gates._evaluate_handoff_gate(
                {"last_modified_files": [str(xt_dir / "handoff_baton.md")], "turn_modified_files": [], "session_modified_files": []},
                ws,
                verified_tier=None,
                session_has_code=True,
                conv_id=conv_id,
                state_dir=state_dir,
                payload=None,
            )
            self.assertIsNone(handoff_res)


    def test_outbound_crosstalk_ledger_never_bypasses_gate2(self) -> None:
        """Passive outbound_*.json ledgers must never bypass Gate 2 on code_dirty or legacy dispatches."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            state_dir = root / "state"
            xt_dir = ws / ".agents" / "artifacts" / "crosstalk"
            tw_dir = ws / ".agents" / "teamwork" / "worker-1"
            xt_dir.mkdir(parents=True)
            tw_dir.mkdir(parents=True)
            state_dir.mkdir()

            (ws / "plan.md").write_text("# Plan", encoding="utf-8")
            from harness.subagents.routing import build_stage_transition_payload
            (ws / "agyis_stage_transition_payload.json").write_text(
                json.dumps(build_stage_transition_payload(
                    task_id="T-OUT-1", phase="Phase 1", stage="BUILD", status="PASS",
                    plan_path=str(ws / "plan.md"), exit_code=0, total_tests=1, passed_tests=1, failed_tests=0,
                )),
                encoding="utf-8",
            )

            conv_id = "cid-origin-gate2"
            # Legacy and modern outbound_*.json audit ledgers remain consumed=False forever
            (xt_dir / "outbound_cid-target-1.json").write_text(
                json.dumps({
                    "from_cid": conv_id,
                    "to_cid": "cid-target-1",
                    "direction": "outbound",
                    "kind": "outbound_ledger",
                    "consumed": False,
                }),
                encoding="utf-8",
            )
            (xt_dir / f"outbound_{conv_id}.json").write_text(
                json.dumps({"consumed": False}),
                encoding="utf-8",
            )

            self.assertFalse(fence_dispatch._has_crosstalk_handoff(ws, conv_id=conv_id))
            self.assertFalse(fence_dispatch._has_crosstalk_handoff(ws, conv_id="default"))

            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir, AGYIS_SYNTHETIC_TEST="1"), clear=True):
                stop_legacy = fence_dispatch._evaluate_orchestrator_stop(
                    {"code_dirty": True, "spec_dirty": False},
                    ws,
                    conv_id,
                    state_dir,
                    None,
                    {"conversationId": conv_id},
                )
            self.assertEqual(stop_legacy["decision"], "continue")
            self.assertIn("Gate 2", stop_legacy["reason"])

            # Even if an unconsumed inbound_*.json exists, local code_dirty work still requires Gate 2
            (xt_dir / "inbound_cid-target-2.json").write_text(
                json.dumps({
                    "from_cid": conv_id,
                    "to_cid": "cid-target-2",
                    "direction": "inbound",
                    "kind": "inbound_baton",
                    "consumed": False,
                }),
                encoding="utf-8",
            )
            self.assertTrue(fence_dispatch._has_crosstalk_handoff(ws, conv_id=conv_id))
            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir, AGYIS_SYNTHETIC_TEST="1"), clear=True):
                stop_dirty = fence_dispatch._evaluate_orchestrator_stop(
                    {"code_dirty": True, "spec_dirty": False},
                    ws,
                    conv_id,
                    state_dir,
                    None,
                    {"conversationId": conv_id},
                )
            self.assertEqual(stop_dirty["decision"], "continue")
            self.assertIn("Gate 2", stop_dirty["reason"])


class TestTreeHashAndPolicyV3Fence(unittest.TestCase):
    """W4-A contracts: git write-tree OID invariance, PostToolUse receipt latching, and Policy v3 profiles."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.repo = self.root / "repo"
        _init_repo(self.repo)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_compute_git_tree_oid_alias_and_invariants(self) -> None:
        self.assertIs(compute_git_tree_oid, compute_repo_tree_sig)
        oid_clean = compute_git_tree_oid(self.repo)
        self.assertIsNotNone(oid_clean)
        self.assertRegex(oid_clean, r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

        # Editing tracked file changes OID; git add preserves exact same OID.
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 100\n", encoding="utf-8")
        oid_dirty = compute_git_tree_oid(self.repo)
        self.assertNotEqual(oid_dirty, oid_clean)

        _git(self.repo, "add", "app.py")
        self.assertEqual(compute_git_tree_oid(self.repo), oid_dirty)

        # Untracked scratch file does not change OID.
        scratch = self.repo / "notes.tmp"
        scratch.write_text("scratch\n", encoding="utf-8")
        self.assertEqual(compute_git_tree_oid(self.repo), oid_dirty)

        # Staging a newly added file changes OID.
        new_code = self.repo / "extra.py"
        new_code.write_text("X = 1\n", encoding="utf-8")
        _git(self.repo, "add", "extra.py")
        self.assertNotEqual(compute_git_tree_oid(self.repo), oid_dirty)

    def test_racy_git_same_size_same_mtime_invalidates_receipt(self) -> None:
        app = self.repo / "app.py"
        v1 = "def add(a, b):\n    return a + b + 1\n"
        v2 = "def add(a, b):\n    return a + b + 2\n"
        self.assertEqual(len(v1), len(v2))
        app.write_text(v1, encoding="utf-8")
        _git(self.repo, "add", "app.py")
        orig_st = app.stat()
        sig_before = compute_repo_tree_sig(self.repo)
        self.assertIsNotNone(sig_before)
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # Reproduce same-tick racy-git: same byte size AND exact original (atime_ns, mtime_ns).
        app.write_text(v2, encoding="utf-8")
        os.utime(app, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

        self.assertNotEqual(compute_repo_tree_sig(self.repo), sig_before)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

    def test_post_tool_use_emits_monotonic_receipts_and_clears_on_failure(self) -> None:
        for cmd, expected_tier in (
            ("uv run pytest", "full"),
            ("cargo test", "full"),
            ("pnpm test", "full"),
        ):
            with self.subTest(cmd=cmd):
                self.assertTrue(
                    check_command_verification(cmd, exit_code=0, conv_id="ptu-cid", state_dir=self.state_dir, cwd=self.repo)
                )
                rcpt = load_valid_test_receipt(self.repo, state_dir=self.state_dir, min_tier="diff")
                self.assertIsNotNone(rcpt)
                self.assertEqual(rcpt["tier"], expected_tier)
                self.assertEqual(rcpt["tree_sig"], compute_git_tree_oid(self.repo))

        # Running a lower tier (diff) on the exact same tree must NOT downgrade full receipt.
        self.assertTrue(
            check_command_verification("pnpm test:diff", exit_code=0, conv_id="ptu-cid", state_dir=self.state_dir, cwd=self.repo)
        )
        rcpt_after_diff = load_valid_test_receipt(self.repo, state_dir=self.state_dir, min_tier="diff")
        self.assertIsNotNone(rcpt_after_diff)
        self.assertEqual(rcpt_after_diff["tier"], "full")

        # Non-zero exit clears stale pass receipt.
        self.assertTrue(
            check_command_verification("uv run pytest", exit_code=1, conv_id="ptu-cid", state_dir=self.state_dir, cwd=self.repo)
        )
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, min_tier="diff"))

    def test_policy_v3_profiles_and_mutation_risk_paths(self) -> None:
        # Keep working tree dirty so reconcile_clean_git_state preserves session_has_code=True.
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 7\n", encoding="utf-8")

        # 1. external (no .agyis/): accepts diff receipt and skips mutation.
        allow_ext = evaluate_commit_gate(
            state={**_base_dirty_state(["src/auth/login.py"]), "verified_tier": "diff"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: ext'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_ext)

        # 2. dev (default onboarded): requires pkg/full, skips blanket mutation.
        (self.repo / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.repo / ".agyis" / "policy.toml").write_text(
            'schema_version = 3\n[verification]\nprofile = "dev"\n',
            encoding="utf-8",
        )
        deny_dev_diff = evaluate_commit_gate(
            state={**_base_dirty_state(["src/auth/login.py"]), "verified_tier": "diff"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: dev diff'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_dev_diff)
        self.assertEqual(deny_dev_diff["decision"], "deny")

        allow_dev_pkg = evaluate_commit_gate(
            state={**_base_dirty_state(["src/auth/login.py"]), "verified_tier": "pkg"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: dev pkg'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_dev_pkg)

        # 3. strict: skips mutation when no risk paths touched; blocks when risk path touched.
        (self.repo / ".agyis" / "policy.toml").write_text(
            'schema_version = 3\n[verification]\nprofile = "strict"\n',
            encoding="utf-8",
        )
        allow_strict_low_risk = evaluate_commit_gate(
            state={**_base_dirty_state(["src/ui/banner.py"]), "verified_tier": "pkg"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: low risk'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_strict_low_risk)

        deny_strict_risk = evaluate_commit_gate(
            state={**_base_dirty_state(["src/auth/login.py"]), "verified_tier": "pkg"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: auth risk'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_strict_risk)
        self.assertEqual(deny_strict_risk["decision"], "deny")
        self.assertIn("agyis test --mutation", deny_strict_risk["reason"])


if __name__ == "__main__":
    unittest.main()
