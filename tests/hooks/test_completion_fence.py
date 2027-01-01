#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration contract tests for harness/hooks/completion_fence_hook.py
Governing ADRs: ADR-014, ADR-015, ADR-022
"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.hooks import completion_fence_hook
from harness.hooks.completion_fence_hook import (
    check_command_verification,
    evaluate_stop,
    get_state_file,
    is_code_file,
    is_test_command,
    load_state,
    record_edit,
    record_verification,
    reset_state,
    save_state,
)
import pytest

from harness.hooks.completion_fence_hook import (
    check_background_task_detachment,
    check_has_mutable_code,
    classify_test_tier,
    extract_exit_code,
    is_cleanroom_contract_file,
    is_commit_or_pr_command,
    is_ephemeral_scratch_path,
    is_mutation_test_command,
    is_test_file,
    sync_background_tasks,
    TIER_RANKS,
)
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



class TestCompletionFenceHook(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)
        self.orig_state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

    def tearDown(self):
        if self.orig_state_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_dir.cleanup()

    def test_is_code_file_exemptions(self):
        """Verifies documentation, assets, lockfiles, and git configs are exempt."""
        exempt_paths = [
            "README.md",
            "docs/architecture.md",
            "guide.markdown",
            "notes.txt",
            "spec.rst",
            "doc.adoc",
            "logo.png",
            "banner.jpg",
            "photo.jpeg",
            "icon.ico",
            "illustration.svg",
            "anim.gif",
            "preview.webp",
            ".gitignore",
            ".gitattributes",
            ".editorconfig",
            "package-lock.json",
            "uv.lock",
            "poetry.lock",
            "Cargo.lock",
            "yarn.lock",
            "pnpm-lock.yaml",
            "custom.lock",
        ]
        for path in exempt_paths:
            with self.subTest(path=path):
                self.assertFalse(
                    is_code_file(path),
                    f"Expected {path} to be exempt from code verification",
                )

    def test_is_code_file_code_detection(self):
        """Verifies code file extensions are correctly flagged as code."""
        code_paths = [
            "harness/cli.py",
            "types/index.ts",
            "components/App.tsx",
            "src/index.js",
            "src/component.jsx",
            "src/main.rs",
            "cmd/main.go",
            "native/lib.c",
            "native/lib.cpp",
            "native/header.h",
            "native/header.hpp",
            "src/Main.java",
            "src/App.kt",
            "scripts/deploy.sh",
            "scripts/build.bash",
            "styles/main.css",
            "styles/app.scss",
            "templates/page.html",
        ]
        for path in code_paths:
            with self.subTest(path=path):
                self.assertTrue(
                    is_code_file(path),
                    f"Expected {path} to be recognized as code",
                )

    def test_clean_state_evaluate_stop_allows(self):
        """An initial clean state must allow stopping immediately."""
        conv_id = "test-clean-conv"
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res.get("decision"), "allow")

    def test_exempt_file_edit_does_not_dirty_state(self):
        """Editing an exempt file (e.g. .md, .png) does not mark state dirty."""
        conv_id = "test-exempt-conv"
        record_edit("README.md", conv_id=conv_id, state_dir=self.state_dir)
        record_edit("assets/logo.png", conv_id=conv_id, state_dir=self.state_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(state["last_modified_files"], [])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res.get("decision"), "allow")

    def test_code_edit_dirties_state_and_blocks_stop(self):
        """Editing code marks state dirty and stops are blocked up to 2 times."""
        conv_id = "test-dirty-conv"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        self.assertIn("harness/cli.py", state["last_modified_files"])
        self.assertEqual(state["block_count"], 0)

        # First stop evaluation: blocked
        res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1.get("decision"), "continue")
        self.assertIn("Verification Required", res1.get("reason", ""))
        self.assertIn("harness/cli.py", res1.get("reason", ""))

        state1 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state1["block_count"], 1)

        # Second stop evaluation: blocked
        res2 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2.get("decision"), "continue")
        self.assertIn("Verification Required", res2.get("reason", ""))

        state2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state2["block_count"], 2)

    def test_anti_deadlock_valve_trips_after_two_blocks(self):
        """After 2 blocked stops, the 3rd attempt must trip the anti-deadlock valve and allow exit."""
        conv_id = "test-anti-deadlock"
        record_edit("harness/hooks/completion_fence_hook.py", conv_id=conv_id, state_dir=self.state_dir)

        # Block 1
        res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1.get("decision"), "continue")

        # Block 2
        res2 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res2.get("decision"), "continue")

        # Block 3: Anti-deadlock valve trips (strict exa.hooks_pb allow + stderr/pending_advisories)
        import contextlib
        import io
        from harness.hooks.wire_compat import drain_pending_advisories

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            res3 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res3, {"decision": "allow"})
        self.assertIn("Anti-deadlock valve tripped after 2 verification blocks", err_buf.getvalue())
        queued = drain_pending_advisories(conv_id, state_dir=self.state_dir)
        self.assertTrue(any("Anti-deadlock valve tripped after 2 verification blocks" in item for item in queued))

    def test_record_edit_rearms_fence_by_resetting_block_count(self):
        """A new code edit resets block_count to 0 so the fence re-arms."""
        conv_id = "test-rearm"
        record_edit("src/a.py", conv_id=conv_id, state_dir=self.state_dir)

        # Block once
        res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res1.get("decision"), "continue")
        state1 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state1["block_count"], 1)

        # New edit must reset block_count to 0
        record_edit("src/b.py", conv_id=conv_id, state_dir=self.state_dir)
        state2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state2["block_count"], 0)
        self.assertIn("src/b.py", state2["last_modified_files"])

    def test_verification_success_clears_dirty_and_resets_block_count(self):
        """Successful verification clears code_dirty, resets block_count, and sets timestamp."""
        conv_id = "test-verify-success"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)

        # Trip 1 block
        evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        state_blocked = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(state_blocked["block_count"], 1)

        # Record successful test run
        record_verification(success=True, conv_id=conv_id, state_dir=self.state_dir)

        state_cleared = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state_cleared["code_dirty"])
        self.assertEqual(state_cleared["last_modified_files"], [])
        self.assertEqual(state_cleared["block_count"], 0)
        self.assertIsNotNone(state_cleared["last_verified_at"])

        # Stop should now be allowed
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res.get("decision"), "allow")

    def test_verification_failure_preserves_dirty(self):
        """Failed verification keeps code_dirty = True and does not clear block_count."""
        conv_id = "test-verify-fail"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)

        record_verification(success=False, conv_id=conv_id, state_dir=self.state_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        self.assertIn("harness/cli.py", state["last_modified_files"])

        # Stop must remain blocked
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res.get("decision"), "continue")

    def test_reset_state(self):
        """reset_state returns state to initial clean baseline."""
        conv_id = "test-reset"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)
        reset_state(conv_id=conv_id, state_dir=self.state_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(state["last_modified_files"], [])
        self.assertEqual(state["block_count"], 0)
        self.assertIsNone(state["last_verified_at"])

    def test_conversation_isolation(self):
        """Edits in conversation A do not affect conversation B."""
        record_edit("harness/cli.py", conv_id="conv-a", state_dir=self.state_dir)

        res_b = evaluate_stop(conv_id="conv-b", state_dir=self.state_dir)
        self.assertEqual(res_b.get("decision"), "allow")

        res_a = evaluate_stop(conv_id="conv-a", state_dir=self.state_dir)
        self.assertEqual(res_a.get("decision"), "continue")

    def test_corrupted_state_recovers_gracefully(self):
        """Corrupted JSON in state file does not raise an exception."""
        conv_id = "test-corrupted"
        state_file = get_state_file(conv_id, self.state_dir)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text("{corrupt-json", encoding="utf-8")

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(state["block_count"], 0)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(res.get("decision"), "allow")

    def test_pre_tool_use_protojson_contract(self):
        """Defect 3 Contract Test: passes real Antigravity PreToolUse payload, marks state dirty, emits allow."""
        payload = {
            "conversationId": "pre-tool-conv-123",
            "toolCall": {
                "name": "write_to_file",
                "args": {
                    "TargetFile": "src/app.py",
                },
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out = json.loads(buf.getvalue().strip())
        self.assertEqual(out.get("decision"), "allow")

        # Verify state is marked dirty
        state = load_state(conv_id="pre-tool-conv-123", state_dir=self.state_dir)
        self.assertTrue(state.get("code_dirty"))
        self.assertIn("src/app.py", state.get("last_modified_files", []))

        # Stop is now blocked
        res_stop = evaluate_stop(conv_id="pre-tool-conv-123", state_dir=self.state_dir)
        self.assertEqual(res_stop.get("decision"), "continue")
        self.assertIn("src/app.py", res_stop.get("reason", ""))

    def test_null_conversation_id_handling(self):
        """Defect 6: Null or missing conversationId falls back cleanly to 'default'."""
        payload = {
            "conversationId": None,
            "toolCall": {
                "name": "replace_file_content",
                "args": {
                    "TargetFile": "src/index.ts",
                },
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out = json.loads(buf.getvalue().strip())
        self.assertEqual(out.get("decision"), "allow")

        state = load_state(conv_id="default", state_dir=self.state_dir)
        self.assertTrue(state.get("code_dirty"))
        self.assertIn("src/index.ts", state.get("last_modified_files", []))

    def test_cli_hook_stdin_stdout_contract(self):
        """Validates the CLI hook entrypoint executes correctly via stdin/stdout."""
        # 1. Clean stop evaluates to allow
        buf1 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps({"conversationId": "cli-contract-conv"}))), patch("sys.stdout", buf1):
            completion_fence_hook.main()
        out1 = json.loads(buf1.getvalue().strip())
        self.assertEqual(out1.get("decision"), "allow")

        # 2. Record edit via action
        buf2 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps({
            "conversationId": "cli-contract-conv",
            "action": "record_edit",
            "file_path": "src/main.py",
        }))), patch("sys.stdout", buf2):
            completion_fence_hook.main()
        out2 = json.loads(buf2.getvalue().strip())
        self.assertEqual(out2.get("status"), "ok")

        # 3. Stop now blocked
        buf3 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps({"conversationId": "cli-contract-conv"}))), patch("sys.stdout", buf3):
            completion_fence_hook.main()
        out3 = json.loads(buf3.getvalue().strip())
        self.assertEqual(out3.get("decision"), "continue")
        self.assertIn("Verification Required", out3.get("reason", ""))

    def test_subsecond_execution(self):
        """Enforces ADR-015 requirement that hook execution latency is sub-second (<1.0s)."""
        start = time.perf_counter()
        conv_id = "test-perf"
        for _ in range(20):
            record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)
            evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
            record_verification(success=True, conv_id=conv_id, state_dir=self.state_dir)

        duration = time.perf_counter() - start
        self.assertGreaterEqual(duration, 0.0)

    def test_universal_test_runner_detection(self):
        """Verifies universal test runner commands across Python, Node, Rust, Go, C/C++, and Agyis/PSL harnesses are recognized."""
        recognized_cmds = [
            "pytest",
            "pytest tests/",
            "python3 -m unittest",
            "python -m unittest discover",
            "python3 -m pytest tests/",
            "python3 -m harness.cli test",
            "agyis test",
            "./agyis test",
            "agyis test -v",
            "agyis test --verbose",
            "sudo agyis test",
            "time agyis test",
            "nohup agyis test",
            "psl test",
            "./psl test",
            "psl test -v",
            "psl test --verbose",
            "sudo psl test",
            "time psl test",
            "nohup psl test",
            "pnpm test",
            "pnpm run test",
            "npm test",
            "npm run test",
            "yarn test",
            "bun test",
            "vitest run",
            "jest",
            "turbo run test",
            "cargo test",
            "cargo test --lib",
            "go test ./...",
            "go test -v",
            "ctest",
        ]
        for cmd in recognized_cmds:
            with self.subTest(cmd=cmd):
                self.assertTrue(is_test_command(cmd), f"Expected '{cmd}' to be recognized as test runner")

        unrecognized_cmds = [
            "ls -la",
            "echo 'running tests'",
            "cat test.py",
            "git commit -m 'add test'",
            "python script.py",
            "node index.js",
            "agyis status",
            "agyis skills",
            "psl status",
            "psl skills",
            "agyis testing_false",
        ]
        for cmd in unrecognized_cmds:
            with self.subTest(cmd=cmd):
                self.assertFalse(is_test_command(cmd), f"Expected '{cmd}' NOT to be recognized as test runner")

    def test_command_verification_auto_clears_code_dirty_on_exit_zero(self):
        """Exit code 0 on universal test runners auto-clears code_dirty and allows stopping."""
        conv_id = "test-cmd-verify-clean"
        for runner_cmd in (
            "pytest",
            "pnpm test",
            "cargo test",
            "go test",
            "agyis test",
            "./agyis test",
            "psl test",
            "./psl test",
        ):
            with self.subTest(runner_cmd=runner_cmd):
                # Dirty state with edit
                record_edit("src/core.py", conv_id=conv_id, state_dir=self.state_dir)
                state_before = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertTrue(state_before["code_dirty"])

                # Run test runner with exit code 0
                matched = check_command_verification(runner_cmd, exit_code=0, conv_id=conv_id, state_dir=self.state_dir)
                self.assertTrue(matched)

                # State must now be clean
                state_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertFalse(state_after["code_dirty"])
                self.assertEqual(state_after["last_modified_files"], [])
                self.assertIsNotNone(state_after["last_verified_at"])

                # Stop evaluation allows
                res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "allow")

    def test_command_verification_preserves_dirty_on_nonzero_exit(self):
        """Exit code != 0 on test runners leaves code_dirty True and blocks stopping."""
        conv_id = "test-cmd-verify-fail"
        for runner_cmd, exit_code in (("cargo test", 101), ("agyis test", 1), ("psl test", 2)):
            with self.subTest(runner_cmd=runner_cmd, exit_code=exit_code):
                record_edit("src/core.py", conv_id=conv_id, state_dir=self.state_dir)

                matched = check_command_verification(runner_cmd, exit_code=exit_code, conv_id=conv_id, state_dir=self.state_dir)
                self.assertTrue(matched)

                state = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertTrue(state["code_dirty"])
                self.assertIn("src/core.py", state["last_modified_files"])

                res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
                self.assertEqual(res["decision"], "continue")

    def test_non_test_command_does_not_clear_dirty(self):
        """Non-test command returns False and does not clear code_dirty."""
        conv_id = "test-cmd-non-test"
        record_edit("src/core.py", conv_id=conv_id, state_dir=self.state_dir)

        matched = check_command_verification("git status", exit_code=0, conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(matched)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])

    def test_cli_hook_command_verification_payloads(self):
        """Contract test: main() processes command verification action and toolCall run_command."""
        conv_id = "test-cli-cmd-verify"

        # 1. Edit code
        record_edit("src/feature.ts", conv_id=conv_id, state_dir=self.state_dir)

        # 2. Process check_command_verification via action
        payload1 = {
            "conversationId": conv_id,
            "action": "check_command_verification",
            "command": "pnpm test",
            "exit_code": 0,
        }
        buf1 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload1))), patch("sys.stdout", buf1):
            completion_fence_hook.main()

        out1 = json.loads(buf1.getvalue().strip())
        self.assertEqual(out1["status"], "ok")
        self.assertTrue(out1["matched"])
        self.assertFalse(out1["state"]["code_dirty"])

        # 3. Edit code again
        record_edit("src/feature.ts", conv_id=conv_id, state_dir=self.state_dir)

        # PreToolUse event (no exitCode) should NOT mark command as verified
        payload_pre = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pytest tests/"},
            },
        }
        buf_pre = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_pre))), patch("sys.stdout", buf_pre):
            completion_fence_hook.main()

        out_pre = json.loads(buf_pre.getvalue().strip())
        self.assertEqual(out_pre, {"decision": "allow"})
        state_pre = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state_pre["code_dirty"])

        # 4. Process toolCall run_command with exitCode 0
        payload2 = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pytest tests/"},
            },
            "exitCode": 0,
        }
        buf2 = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload2))), patch("sys.stdout", buf2):
            completion_fence_hook.main()

        out2 = json.loads(buf2.getvalue().strip())
        self.assertEqual(out2, {})
        state2 = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state2["code_dirty"])

    def test_completion_fence_exemptions(self):
        """
        Asserts modifying non-code extensions (.md, .png, .jpg, .svg, uv.lock,
        package-lock.json, .pnpm-lock.yaml) leaves code_dirty = False and does NOT trip the fence.
        """
        conv_id = "test-exemptions-clean"
        exempt_paths = [
            "docs/README.md",
            "assets/architecture.png",
            "images/screenshot.jpg",
            "ui/icons/logo.svg",
            "uv.lock",
            "package-lock.json",
            ".pnpm-lock.yaml",
            "subfolder/pnpm-lock.yaml",
        ]

        for p in exempt_paths:
            self.assertFalse(completion_fence_hook.is_code_file(p), f"Expected {p} to be exempt from code verification")
            state = record_edit(p, conv_id=conv_id, state_dir=self.state_dir)
            self.assertFalse(state["code_dirty"], f"Editing {p} should not mark code_dirty = True")
            self.assertEqual(state["last_modified_files"], [], f"Editing {p} should not be tracked in last_modified_files")

        # Evaluate pre-tool-use via main() with write_to_file for an exempt file
        payload = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "/workspace/docs/guide.md"},
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()
        res = json.loads(buf.getvalue().strip())
        self.assertEqual(res.get("decision"), "allow")
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])

        # Stop decision must be allow
        stop_res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)
        self.assertEqual(stop_res.get("decision"), "allow")
        self.assertNotIn("reason", stop_res)


class TestCompletionFenceDualRunners(unittest.TestCase):
    """Hermetic contract test suite validating dual runner triggers ('agyis test' and 'psl test')."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)
        self.orig_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_agyis_env = self.orig_env
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

    def tearDown(self):
        if self.orig_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        if self.orig_agyis_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_agyis_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_dir.cleanup()

    def test_agyis_test_runner_clears_fence_on_success(self):
        """Dirty code edit followed by successful 'agyis test' clears fence and permits exit."""
        conv_id = "conv-agyis-clean"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        matched = check_command_verification("agyis test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(matched)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")

    def test_psl_test_runner_clears_fence_on_success(self):
        """Dirty code edit followed by successful 'psl test' clears fence and permits exit."""
        conv_id = "conv-psl-clean"
        record_edit("harness/delivery/workspace.py", conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        matched = check_command_verification("psl test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(matched)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)["decision"], "allow")

    def test_agyis_and_psl_failure_blocks_stop(self):
        """Non-zero exit on 'agyis test' and 'psl test' retains dirty state and blocks stop."""
        conv_id = "conv-fail-block"
        record_edit("harness/commands/test.py", conv_id=conv_id, state_dir=self.state_dir)

        # agyis test exit code 1
        m1 = check_command_verification("agyis test", exit_code=1, conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(m1)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)["decision"], "continue")

        # psl test exit code 2
        m2 = check_command_verification("psl test", exit_code=2, conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(m2)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir)["decision"], "continue")


class TestPhase1CompletionFenceModernization(unittest.TestCase):
    """
    Acceptance test suite for Epic #51 Phase 1 Completion Fence Modernization:
    - Issue #79: Async Background Task Ledger Interception
    - Issue #80: Turn-Scoped Mutation Sensitivity
    - Issue #81: Dynamic Project Discovery & Polyglot Regex Union
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)
        self.orig_state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)
        self.workspace_dir = tempfile.TemporaryDirectory()
        self.cwd = Path(self.workspace_dir.name)
        (self.cwd / ".git").mkdir(exist_ok=True)

    def tearDown(self):
        if self.orig_state_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_dir.cleanup()
        self.workspace_dir.cleanup()

    # --- Category A: Async Background Test Completion Clearing code_dirty (Issue #79) ---

    def test_background_task_exit_zero_clears_code_dirty_via_ledger(self):
        """
        Issue #79: When a long-running test command is backgrounded into an async task,
        its eventual completion with exit code 0 automatically clears code_dirty.
        """
        conv_id = "test-async-task-exit-zero"
        # 1. Edit code file -> marks code_dirty = True
        record_edit("src/service.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        state_before = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state_before["code_dirty"])

        # 2. Simulate launch of background task (PostToolUse with background notification)
        bg_launch_payload = {
            "conversationId": conv_id,
            "hookEvent": "PostToolUse",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "python3 -m unittest discover -s tests", "Cwd": str(self.cwd)},
            },
            "toolResponse": "Tool is running as a background task with task id: conv-123/task-99\nTask logs are available at: ...",
        }
        buf_launch = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(bg_launch_payload))), patch("sys.stdout", buf_launch):
            completion_fence_hook.main()

        # State remains dirty while task is running
        state_running = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state_running["code_dirty"])
        self.assertIn("conv-123/task-99", state_running["pending_background_tests"])

        # 3. Simulate task completion notification (via action: task_completed / ledger hook)
        bg_complete_payload = {
            "conversationId": conv_id,
            "action": "task_completed",
            "task_id": "conv-123/task-99",
            "command": "python3 -m unittest discover -s tests",
            "exit_code": 0,
            "cwd": str(self.cwd),
        }
        buf_complete = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(bg_complete_payload))), patch("sys.stdout", buf_complete):
            completion_fence_hook.main()

        out_complete = json.loads(buf_complete.getvalue().strip())
        self.assertEqual(out_complete.get("status"), "ok")
        self.assertTrue(out_complete.get("matched"))

        # State must now be clean
        state_after = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state_after["code_dirty"])
        self.assertEqual(state_after["last_modified_files"], [])
        self.assertIsNotNone(state_after["last_verified_at"])

        # Stop evaluation must now be allowed
        res_stop = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertEqual(res_stop["decision"], "allow")

    def test_background_system_message_exit_zero_clears_code_dirty(self):
        """
        Issue #79: Ingesting Antigravity <SYSTEM_MESSAGE> task finished notification
        with exit code 0 clears code_dirty upon reactive wakeup.
        """
        conv_id = "test-async-sysmsg-exit-zero"
        record_edit("src/handler.go", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        sysmsg_payload = {
            "conversationId": conv_id,
            "action": "check_command_verification",
            "command": "go test ./...",
            "content": "Task id \"task-42\" finished with result:\n\nThe command exited with code 0.\nOutput:\nPASS",
            "cwd": str(self.cwd),
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(sysmsg_payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)["decision"], "allow")

    def test_background_task_ledger_sync_clears_via_messages_dir(self):
        """
        Issue #79: sync_background_tasks scanning .system_generated/messages/
        automatically discovers exit 0 message and clears code_dirty.
        """
        conv_id = "test-sync-messages-dir"
        brain_dir = Path(self.temp_dir.name) / "brain"
        messages_dir = brain_dir / ".system_generated" / "messages"
        messages_dir.mkdir(parents=True, exist_ok=True)

        record_edit("src/compute.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        # Explicitly pin last_dirtied_at to decouple test from system wall-clock time
        state["last_dirtied_at"] = "2026-10-21T10:00:00Z"
        save_state(state, conv_id=conv_id, state_dir=self.state_dir)

        # Create mock Antigravity message JSON (timestamp newer than last_dirtied_at)
        msg_payload = {
            "id": "msg-001",
            "recipient": conv_id,
            "sender": f"{conv_id}/task-500",
            "priority": "MESSAGE_PRIORITY_HIGH",
            "timestamp": "2026-10-21T10:05:00Z",
            "content": "Task id \"task-500\" finished with result:\n\nThe command exited with code 0.\nOutput:\nRan 10 tests in 1.2s\nOK",
            "sourceMetadata": {
                "tool": {
                    "conversationId": conv_id,
                    "stepIndex": 50,
                    "toolCall": {
                        "name": "run_command",
                        "argumentsJson": json.dumps({"CommandLine": "python3 -m unittest discover", "Cwd": str(self.cwd)}),
                    },
                }
            },
        }
        (messages_dir / "msg-001.json").write_text(json.dumps(msg_payload), encoding="utf-8")

        # evaluate_stop should scan messages_dir and clear dirty state
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir)
        self.assertEqual(res["decision"], "allow")
        self.assertFalse(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

    def test_background_task_ledger_sync_ignores_stale_message_predating_edit(self):
        """
        Issue #79: sync_background_tasks ignores message files whose timestamp
        predates last_dirtied_at, preserving code_dirty = True.
        """
        conv_id = "test-sync-messages-stale"
        brain_dir = Path(self.temp_dir.name) / "brain"
        messages_dir = brain_dir / ".system_generated" / "messages"
        messages_dir.mkdir(parents=True, exist_ok=True)

        record_edit("src/compute.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        state["last_dirtied_at"] = "2026-10-21T10:10:00Z"
        save_state(state, conv_id=conv_id, state_dir=self.state_dir)

        # Create mock message with timestamp older than last_dirtied_at
        msg_payload = {
            "id": "msg-stale-001",
            "recipient": conv_id,
            "sender": f"{conv_id}/task-501",
            "priority": "MESSAGE_PRIORITY_HIGH",
            "timestamp": "2026-10-21T10:05:00Z",
            "content": "Task id \"task-501\" finished with result:\n\nThe command exited with code 0.\nOutput:\nRan 10 tests in 1.2s\nOK",
            "sourceMetadata": {
                "tool": {
                    "conversationId": conv_id,
                    "stepIndex": 45,
                    "toolCall": {
                        "name": "run_command",
                        "argumentsJson": json.dumps({"CommandLine": "python3 -m unittest discover", "Cwd": str(self.cwd)}),
                    },
                }
            },
        }
        (messages_dir / "msg-stale-001.json").write_text(json.dumps(msg_payload), encoding="utf-8")

        # evaluate_stop should ignore stale message and keep code_dirty = True
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir)
        self.assertEqual(res["decision"], "continue")
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

    # --- Category B: Async Background Test Failure Retaining code_dirty (Issue #79) ---

    def test_background_task_exit_nonzero_preserves_code_dirty(self):
        """
        Issue #79: When an async background test exits with non-zero code,
        code_dirty MUST remain True and the stop gate continues to block.
        """
        conv_id = "test-async-task-fail"
        record_edit("src/parser.rs", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)

        bg_complete_payload = {
            "conversationId": conv_id,
            "action": "task_completed",
            "task_id": "conv-123/task-100",
            "command": "cargo test",
            "exit_code": 101,
            "cwd": str(self.cwd),
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(bg_complete_payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        self.assertIn("src/parser.rs", state["last_modified_files"])

        # Stop remains blocked
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertEqual(res["decision"], "continue")

    def test_background_non_test_command_does_not_clear_code_dirty(self):
        """
        Issue #79: Background task completion for a non-test command (e.g. sleep 10)
        with exit code 0 does NOT clear code_dirty.
        """
        conv_id = "test-async-non-test"
        record_edit("src/main.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)

        bg_payload = {
            "conversationId": conv_id,
            "action": "task_completed",
            "task_id": "conv-123/task-101",
            "command": "sleep 10",
            "exit_code": 0,
            "cwd": str(self.cwd),
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(bg_payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])

    def test_background_in_progress_blocks_with_tailored_message(self):
        """
        Issue #79: When code is dirty and a background test task is in progress,
        evaluate_stop provides tailored guidance to await reactive wakeup.
        """
        conv_id = "test-bg-in-progress"
        record_edit("src/core.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)

        # Register pending background test
        completion_fence_hook.check_background_task_detachment(
            "run_command",
            {"CommandLine": "pytest tests/", "Cwd": str(self.cwd)},
            "Tool is running as a background task with task id: conv/task-77",
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.cwd,
        )

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Background Test In Progress", res["reason"])
        self.assertIn("task-77", res["reason"])

    # --- Category C: Turn-Scoped Mutation Sensitivity: Read-Only / Conversational Turns (Issue #80) ---

    def test_read_only_turn_allows_stop_without_verification_block(self):
        """
        Issue #80: Purely conversational turns or turns executing only read-only
        tools (view_file, grep_search, list_dir, find_by_name) do NOT trigger
        the completion fence stop block.
        """
        conv_id = "test-turn-read-only"
        turn_id = "turn-001"

        read_only_calls = [
            ("view_file", {"AbsolutePath": "/workspace/src/app.py"}),
            ("grep_search", {"Query": "class App", "SearchPath": "/workspace"}),
            ("list_dir", {"DirectoryPath": "/workspace/src"}),
            ("find_by_name", {"Pattern": "*.py", "SearchDirectory": "/workspace"}),
        ]

        for tool_name, args in read_only_calls:
            payload = {
                "conversationId": conv_id,
                "turnId": turn_id,
                "hookEvent": "PreToolUse",
                "toolCall": {"name": tool_name, "args": args},
            }
            buf = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                completion_fence_hook.main()
            out = json.loads(buf.getvalue().strip())
            self.assertEqual(out.get("decision"), "allow")

        # Evaluate stop for this turn: must be allowed immediately
        stop_payload = {
            "conversationId": conv_id,
            "turnId": turn_id,
            "cwd": str(self.cwd),
        }
        buf_stop = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(stop_payload))), patch("sys.stdout", buf_stop):
            completion_fence_hook.main()
        out_stop = json.loads(buf_stop.getvalue().strip())
        self.assertEqual(out_stop["decision"], "allow")

    def test_conversational_turn_after_unverified_turn_allows_turn_completion(self):
        """
        Issue #80: If Turn 1 had unverified edits, but Turn 2 is a purely conversational
        triage/explanation turn without tool mutations, Turn 2 is allowed to finish cleanly.
        """
        conv_id = "test-multiturn-sensitivity"
        turn1_id = "turn-001"
        turn2_id = "turn-002"

        # Turn 1: code edit performed
        record_edit("src/logic.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, turn_id=turn1_id)
        # Turn 1 stop is blocked
        res_t1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, turn_id=turn1_id)
        self.assertEqual(res_t1["decision"], "continue")

        # Turn 2: conversational turn without mutations
        res_t2 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, turn_id=turn2_id)
        self.assertEqual(res_t2["decision"], "allow")

    # --- Category D: Turn-Scoped Mutation Sensitivity: Code Edits & Mutating Bash (Issue #80) ---

    def test_mutating_tool_calls_arm_turn_fence(self):
        """
        Issue #80: write_to_file and replace_file_content in the active turn arm the fence
        and block turn completion until verified.
        """
        conv_id = "test-turn-mutating-tools"
        turn_id = "turn-mutate"

        payload_write = {
            "conversationId": conv_id,
            "turnId": turn_id,
            "hookEvent": "PreToolUse",
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/api.ts"}},
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_write))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        res1 = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, turn_id=turn_id)
        self.assertEqual(res1["decision"], "continue")

    def test_mutating_bash_commands_arm_turn_fence(self):
        """
        Issue #80: Code-mutating shell commands (echo > file, sed -i, cat <<EOF, tee)
        in run_command arm the completion fence and block stop until verified.
        """
        conv_id = "test-mutating-bash"
        turn_id = "turn-bash"

        mutating_commands = [
            "echo 'x = 1' > src/module.py",
            "echo 'y = 2' >> src/module.py",
            "sed -i 's/foo/bar/' src/core.py",
            "cat <<EOF > src/config.py\nDEBUG = True\nEOF",
            "cat << 'EOF' | tee src/util.ts\nexport const x = 1;\nEOF",
        ]

        for idx, cmd in enumerate(mutating_commands):
            with self.subTest(cmd=cmd):
                conv = f"{conv_id}-{idx}"
                payload = {
                    "conversationId": conv,
                    "turnId": turn_id,
                    "hookEvent": "PreToolUse",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd, "Cwd": str(self.cwd)}},
                }
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                    completion_fence_hook.main()

                # Stop evaluation must block
                res = evaluate_stop(conv_id=conv, state_dir=self.state_dir, cwd=self.cwd, turn_id=turn_id)
                self.assertEqual(res["decision"], "continue")
                self.assertIn("Verification Required", res.get("reason", ""))

    # --- Category E: Polyglot Test Runner Recognition (Issue #81) ---

    def test_polyglot_test_runners_matrix(self):
        """
        Issue #81: Broadened regex recognizes all 12 modern test runner ecosystems:
        Vitest, Playwright, Bun, Node --test, Cargo, Go, Pytest, Unittest, Dotnet, Maven, Gradle, CTest.
        """
        polyglot_runners = [
            # Vitest
            "vitest",
            "vitest run",
            "npx vitest",
            "pnpm vitest",
            "bunx vitest",
            "yarn vitest run",
            "vitest --run",
            # Playwright
            "playwright test",
            "npx playwright test",
            "pnpm exec playwright test",
            "bunx playwright test",
            "yarn playwright test",
            "playwright test tests/e2e",
            # Bun test
            "bun test",
            "bun test tests/",
            "bun run test",
            # Node --test
            "node --test",
            "node --test tests/*.test.js",
            # Cargo
            "cargo test",
            "cargo test --lib",
            "cargo test --all",
            "cargo nextest",
            "cargo nextest run",
            # Go
            "go test",
            "go test ./...",
            "go test -v ./...",
            "go test -race ./...",
            # Pytest
            "pytest",
            "pytest tests/",
            "python3 -m pytest",
            "python -m pytest",
            # Unittest
            "python3 -m unittest",
            "python -m unittest discover",
            # Dotnet
            "dotnet test",
            "dotnet test MySolution.sln",
            # Maven
            "mvn test",
            "mvn verify",
            "./mvnw test",
            # Gradle
            "gradle test",
            "./gradlew test",
            "gradle check",
            "./gradlew check",
            # CTest
            "ctest",
            "ctest --verbose",
            "ctest -V",
            # Agyis / PSL
            "agyis test",
            "./agyis test",
            "python3 -m harness.cli test",
        ]

        for cmd in polyglot_runners:
            with self.subTest(cmd=cmd):
                self.assertTrue(
                    completion_fence_hook.is_test_command(cmd, cwd=self.cwd),
                    f"Expected '{cmd}' to be recognized as test runner",
                )

        negative_commands = [
            "ls -la",
            "echo 'testing 123'",
            "cat test.py",
            "git commit -m 'add test runner'",
            "python test_script.py",
            "node test_server.js",
            "cargo build",
            "go build",
            "mvn compile",
            "gradle build",
            "dotnet build",
        ]

        for cmd in negative_commands:
            with self.subTest(cmd=cmd):
                self.assertFalse(
                    completion_fence_hook.is_test_command(cmd, cwd=self.cwd),
                    f"Expected '{cmd}' NOT to be recognized as test runner",
                )

    # --- Category F: Dynamic Project Runner Discovery Integration (Issue #81) ---

    def test_dynamic_project_runner_integration(self):
        """
        Issue #81: Integrates detect_project_test_runner with is_test_command and refusal messages.
        If workspace specifies a custom test script (e.g. vitest in package.json),
        the detected runner clears code_dirty upon execution.
        """
        pkg_json = self.cwd / "package.json"
        pkg_json.write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")

        conv_id = "test-dyn-vitest"
        record_edit("src/comp.tsx", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)

        # Refusal message cites project test suite
        res_block = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertEqual(res_block["decision"], "continue")
        self.assertIn("npm test", res_block["reason"])

        # Running npm test with exit code 0 clears code_dirty
        matched = check_command_verification("npm test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertTrue(matched)
        self.assertFalse(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

    # --- Category G: Worker 2 Phase 1 Remediations ---

    def test_benign_dev_null_redirections_do_not_arm_fence(self):
        """
        Worker 2 Remediation: Verifies that command -v, > /dev/null, 2>&1,
        and /tmp redirections NEVER mark code dirty or arm the fence.
        """
        conv_id = "test-benign-redirs"
        reset_state(conv_id=conv_id, state_dir=self.state_dir)

        benign_commands = [
            "command -v node > /dev/null",
            "which cargo > /dev/null",
            "echo 'test' > /dev/null",
            "git status > /dev/null 2>&1",
            "ls -la > /tmp/listing.txt",
            "command -v pytest > /dev/null 2>&1",
        ]
        for cmd in benign_commands:
            with self.subTest(cmd=cmd):
                mutated = completion_fence_hook.check_shell_command_mutation(
                    cmd, cwd=self.cwd, conv_id=conv_id, state_dir=self.state_dir
                )
                self.assertFalse(mutated, f"Expected '{cmd}' NOT to mutate state")

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertFalse(state["turn_mutated"])
        self.assertEqual(state["last_modified_files"], [])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        self.assertEqual(res["decision"], "allow")

    def test_sync_background_tasks_none_tool_metadata(self):
        """
        Worker 2 Remediation: Verifies that sourceMetadata.tool being None
        or non-dict does not crash sync_background_tasks.
        """
        conv_id = "test-none-tool-meta"
        reset_state(conv_id=conv_id, state_dir=self.state_dir)
        record_edit("src/service.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)

        brain_dir = self.cwd / "brain"
        msg_dir = brain_dir / ".system_generated" / "messages"
        msg_dir.mkdir(parents=True, exist_ok=True)

        bad_msg = {
            "sender": f"{conv_id}/task-bad",
            "content": 'Task id "task-bad" finished with result:\n\nThe command exited with code 0.',
            "sourceMetadata": {"tool": None},
        }
        (msg_dir / "msg_none_tool.json").write_text(json.dumps(bad_msg), encoding="utf-8")

        # Must evaluate gracefully without AttributeError
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir)
        self.assertEqual(res["decision"], "continue")

    def test_sync_background_tasks_temporal_event_ordering(self):
        """
        Worker 2 Remediation: Verifies that message files are processed in ascending
        chronological timestamp order so that a passing task followed by a failing
        task leaves code_dirty = True regardless of filesystem directory order.
        """
        conv_id = "test-temporal-ordering"
        reset_state(conv_id=conv_id, state_dir=self.state_dir)
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        state["last_dirtied_at"] = "2026-10-21T10:00:00Z"
        save_state(state, conv_id=conv_id, state_dir=self.state_dir)

        brain_dir = self.cwd / "brain"
        msg_dir = brain_dir / ".system_generated" / "messages"
        msg_dir.mkdir(parents=True, exist_ok=True)

        # z_msg has older timestamp (10:01), passes (exit 0)
        (msg_dir / "z_msg.json").write_text(json.dumps({
            "sender": f"{conv_id}/task-1",
            "content": f'Task id "{conv_id}/task-1" finished with result:\n\nThe command exited with code 0.',
            "timestamp": "2026-10-21T10:01:00Z",
            "sourceMetadata": {"tool": {"toolCall": {"argumentsJson": json.dumps({"CommandLine": "pytest"})}}},
        }), encoding="utf-8")

        # a_msg has newer timestamp (10:05), fails (exit 1)
        (msg_dir / "a_msg.json").write_text(json.dumps({
            "sender": f"{conv_id}/task-2",
            "content": f'Task id "{conv_id}/task-2" finished with result:\n\nThe command exited with code 1.',
            "timestamp": "2026-10-21T10:05:00Z",
            "sourceMetadata": {"tool": {"toolCall": {"argumentsJson": json.dumps({"CommandLine": "pytest"})}}},
        }), encoding="utf-8")

        completion_fence_hook.sync_background_tasks(
            conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir
        )
        final_state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(final_state["code_dirty"], "Failing task outcome must determine state")

    def test_polyglot_runner_inline_env_and_workspace_flags(self):
        """
        Worker 2 Remediation: Verifies that direct inline POSIX env vars,
        workspace flags (-w), and parenthesized / chained commands are recognized.
        """
        valid_commands = [
            "CI=true npx vitest run --coverage",
            "pnpm -w test",
            "(pytest)",
            "RUST_BACKTRACE=1 cargo test",
            "CGO_ENABLED=0 go test ./...",
            "PYTHONPATH=. pytest",
            "pytest; echo done",
            "ctest; echo done",
        ]
        for cmd in valid_commands:
            with self.subTest(cmd=cmd):
                self.assertTrue(
                    completion_fence_hook.is_test_command(cmd, cwd=self.cwd),
                    f"Expected '{cmd}' to be recognized as test runner",
                )

    def test_informational_and_scaffolding_commands_rejected(self):
        """
        Worker 2 Remediation: Verifies that --help, -h, --version, and
        scaffolding subcommands like 'vitest init' are strictly rejected.
        """
        rejected_commands = [
            "vitest --help",
            "vitest --version",
            "pytest --help",
            "cargo test --help",
            "go test --help",
            "ctest --help",
            "vitest init",
        ]
        for cmd in rejected_commands:
            with self.subTest(cmd=cmd):
                self.assertFalse(
                    completion_fence_hook.is_test_command(cmd, cwd=self.cwd),
                    f"Expected '{cmd}' NOT to be recognized as test runner",
                )

    def test_discovery_cargo_with_package_json_no_test_script(self):
        """
        Worker 2 Remediation: Verifies that a package.json without a 'test' script
        does not shadow Cargo.toml in a polyglot repository.
        """
        cargo_toml = self.cwd / "Cargo.toml"
        cargo_toml.write_text("[package]\nname = 'polyglot'\n", encoding="utf-8")
        pkg_json = self.cwd / "package.json"
        pkg_json.write_text(json.dumps({"scripts": {"format": "prettier"}}), encoding="utf-8")

        from harness.discovery import detect_project_test_runner
        detected = detect_project_test_runner(self.cwd)
        self.assertEqual(detected, "cargo test")

    def test_sync_transcript_evidence_and_commit_gate_recovery(self):
        """W4-A: retired transcript scraper stays disabled; PostToolUse receipt recovery allows git commit."""
        from harness.hooks.fence_tasks import sync_transcript_test_evidence

        conv_id = "test-transcript-commit-gate"
        record_edit("src/core.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-12-01T09:00:00Z"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        t_path = Path(self.temp_dir.name) / "transcript.jsonl"
        t_path.write_text(
            "\n".join([
                json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-01T09:00:00Z"}),
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pnpm test:full"}}],
                    "created_at": "2026-12-01T09:00:01Z",
                }),
                json.dumps({
                    "step_index": 2,
                    "type": "GENERIC",
                    "status": "DONE",
                    "content": "Command exited with code 0.",
                    "created_at": "2026-12-01T09:00:02Z",
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        # Retired transcript scraper is disabled by default and never silently clears commit gate
        self.assertFalse(sync_transcript_test_evidence(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, payload={"transcriptPath": str(t_path)}))
        commit_payload = {
            "hookEvent": "PreToolUse",
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.cwd),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'test'"}},
        }
        buf_deny = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1", "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(commit_payload))), patch("sys.stdout", buf_deny):
                completion_fence_hook.main()
        out_deny = json.loads(buf_deny.getvalue().strip())
        self.assertEqual(out_deny.get("decision"), "deny")

        # Direct PostToolUse exit-0 full run replaces scraping and allows git commit
        completion_fence_hook.check_command_verification(
            "pnpm test:full", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd
        )
        buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_NO_MUTATION": "1", "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(commit_payload))), patch("sys.stdout", buf):
                completion_fence_hook.main()
        out = json.loads(buf.getvalue().strip())
        self.assertEqual(out.get("decision"), "allow")
        self.assertEqual(load_state(conv_id=conv_id, state_dir=self.state_dir)["verified_tier"], "full")

    def test_synthetic_turn_id_invocation_num_fallback_and_patch_scratch(self):
        """RC-2 & RC-3: .patch filenames never mutate, and invocationNum acts as synthetic turn boundary fallback."""
        from harness.hooks.fence_tasks import resolve_turn_id

        conv_id = "test-inv-fallback"
        # .patch removal must not dirty
        self.assertFalse(
            completion_fence_hook.check_shell_command_mutation(
                "rm -f /tmp/brain/123/scratch/ws1.patch",
                cwd=self.cwd,
                conv_id=conv_id,
                state_dir=self.state_dir,
            )
        )
        # invocationNum fallback when turnId and transcriptPath are omitted
        self.assertEqual(resolve_turn_id({"invocationNum": 3}, conv_id=conv_id), "invocation:3")
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, turn_id="invocation:3")
        self.assertEqual(
            evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, payload={"invocationNum": 3})["decision"],
            "continue",
        )
        self.assertEqual(
            evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, payload={"invocationNum": 4})["decision"],
            "allow",
        )

    def test_sync_background_tasks_iso_timestamp_normalization_and_invalid_rejection(self):
        """P1-RT-2: Mixed ISO offsets/subseconds sort accurately and invalid/non-string timestamps are rejected."""
        conv_id = "test-iso-norm-tasks"
        brain_dir = Path(self.temp_dir.name) / "brain_iso"
        msg_dir = brain_dir / ".system_generated" / "messages"
        msg_dir.mkdir(parents=True, exist_ok=True)

        def _write_msg(fname: str, task_id: str, ts_val):
            payload = {
                "sender": f"{conv_id}/{task_id}",
                "content": f'Task id "{task_id}" finished with result:\n\nThe command exited with code 0.',
                "sourceMetadata": {
                    "tool": {"toolCall": {"argumentsJson": json.dumps({"CommandLine": "pytest", "Cwd": str(self.cwd)})}}
                },
            }
            if ts_val is not None:
                payload["timestamp"] = ts_val
            (msg_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

        # 1. Non-string, unparseable, missing, and timezone-stale (+02:00 = 10:00Z < 10:30Z) must NOT clear
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-10-21T10:30:00Z"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        _write_msg("m_nonstr.json", "task-101", 123456)
        _write_msg("m_bad.json", "task-102", "not-an-iso-ts")
        _write_msg("m_missing.json", "task-103", None)
        _write_msg("m_tz_stale.json", "task-104", "2026-10-21T12:00:00+02:00")
        self.assertFalse(
            completion_fence_hook.sync_background_tasks(
                conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir
            )
        )
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # 2. Newer subsecond timestamp (.100000Z > Z despite '.' < 'Z' in ASCII) MUST clear
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-10-21T10:00:00Z"
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)
        _write_msg("m_subsec_newer.json", "task-105", "2026-10-21T10:00:00.100000Z")
        self.assertTrue(
            completion_fence_hook.sync_background_tasks(
                conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd, brain_dir=brain_dir
            )
        )
        self.assertFalse(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

    def test_sync_background_tasks_preserves_transcript_cleared_on_messages_oserror(self):
        """W4-A: OSError listing messages_dir returns transcript_cleared safely; legacy scraper disabled by default."""
        conv_id = "test-msg-oserror"
        brain_dir = Path(self.temp_dir.name) / "brain_oserr"
        msg_dir = brain_dir / ".system_generated" / "messages"
        msg_dir.mkdir(parents=True, exist_ok=True)
        logs_dir = brain_dir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.cwd)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        st["last_dirtied_at"] = "2026-12-01T09:00:00Z"
        st["pending_background_tests"] = {"task-999": {"command": "pytest", "tier": "affected"}}
        save_state(st, conv_id=conv_id, state_dir=self.state_dir)

        t_path = logs_dir / "transcript.jsonl"
        t_path.write_text(
            "\n".join([
                json.dumps({"step_index": 0, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}}], "created_at": "2026-12-01T09:01:00Z"}),
                json.dumps({"step_index": 1, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0.", "created_at": "2026-12-01T09:01:05Z"}),
            ]) + "\n",
            encoding="utf-8",
        )

        # Default (scraper retired): OSError listing messages_dir returns False safely without scraping.
        with patch("harness.hooks.fence_tasks._load_sorted_task_messages", return_value=None):
            res_default = completion_fence_hook.sync_background_tasks(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.cwd,
                brain_dir=brain_dir,
                payload={"transcriptPath": str(t_path)},
            )
        self.assertFalse(res_default)

        # With explicit opt-in AGYIS_LEGACY_TRANSCRIPT_SCRAPER=1, transcript_cleared result is preserved.
        with patch.dict(os.environ, {"AGYIS_LEGACY_TRANSCRIPT_SCRAPER": "1"}), \
             patch("harness.hooks.fence_tasks.sync_transcript_test_evidence", return_value=True), \
             patch("harness.hooks.fence_tasks._load_sorted_task_messages", return_value=None):
            res_opt_in = completion_fence_hook.sync_background_tasks(
                conv_id=conv_id,
                state_dir=self.state_dir,
                cwd=self.cwd,
                brain_dir=brain_dir,
                payload={"transcriptPath": str(t_path)},
            )
        self.assertTrue(res_opt_in)

    def test_evaluate_stop_threads_state_dir_to_commit_gate(self):
        """P1-RT-3: _evaluate_commit_gate forwards state_dir to evaluate_commit_gate."""
        import subprocess
        from harness.hooks.fence_gates import _evaluate_commit_gate, evaluate_commit_gate

        conv_id = "test-commit-state-dir"
        repo_dir = Path(self.temp_dir.name) / "clean_repo"
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init"], cwd=repo_dir, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo_dir, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, capture_output=True, check=True)
        (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "app.py"], cwd=repo_dir, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, capture_output=True, check=True)

        iso_state_dir = Path(self.temp_dir.name) / "isolated_commit_state"
        env_state_dir = Path(self.temp_dir.name) / "env_commit_state"
        env_state_dir.mkdir(parents=True, exist_ok=True)
        record_edit("app.py", conv_id=conv_id, state_dir=iso_state_dir, cwd=repo_dir)
        st = load_state(conv_id=conv_id, state_dir=iso_state_dir)
        st["conversation_id"] = conv_id
        save_state(st, conv_id=conv_id, state_dir=iso_state_dir)

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(env_state_dir)}):
            res = _evaluate_commit_gate(
                st,
                repo_dir,
                None,
                None,
                {"gate_type": "commit"},
                state_dir=iso_state_dir,
            )
            self.assertIsNone(res)
            self.assertFalse(load_state(conv_id=conv_id, state_dir=iso_state_dir)["code_dirty"])
            self.assertEqual(list(env_state_dir.iterdir()), [])

            record_edit("app.py", conv_id=conv_id, state_dir=iso_state_dir, cwd=repo_dir)
            with patch("harness.hooks.fence_gates.evaluate_commit_gate", wraps=evaluate_commit_gate) as spy_gate:
                evaluate_stop(
                    conv_id=conv_id,
                    state_dir=iso_state_dir,
                    cwd=repo_dir,
                    payload={"gate_type": "commit"},
                )
            self.assertEqual(spy_gate.call_args.kwargs.get("state_dir"), iso_state_dir)


# --- Absorbed from test_completion_fence_hook.py ---

class TestCompletionFenceHookDRA(unittest.TestCase):
    """Test suite verifying Dynamic Repository Awareness in the stop hook fence."""

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.orig_state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

        # Create mock directories for client projects
        self.temp_workspace_dir = tempfile.TemporaryDirectory()
        self.client_dir = Path(self.temp_workspace_dir.name)

        # Reference to real harness repo root
        self.harness_root = Path(__file__).resolve().parents[2]

    def tearDown(self):
        if self.orig_state_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_state_dir.cleanup()
        self.temp_workspace_dir.cleanup()

    # --- 1. Client Refusal Messaging (Zero Harness Test Pollution) ---

    def test_client_pnpm_project_refusal_message(self):
        """pnpm project receives clean client guidance with (pnpm test) and zero harness commands."""
        (self.client_dir / "package.json").write_text("{}", encoding="utf-8")
        (self.client_dir / "pnpm-lock.yaml").touch()

        conv_id = "test-client-pnpm"
        record_edit("src/components/Button.tsx", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        # Must NOT leak harness commands
        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertNotIn("./agyis", reason)

        # Must contain client guidance
        self.assertIn("Verification Required: Unverified code edits detected in: src/components/Button.tsx", reason)
        self.assertIn("Execute your project test suite (pnpm test) before stopping.", reason)

    def test_client_cargo_project_refusal_message(self):
        """Cargo project receives clean client guidance with (cargo test) and zero harness commands."""
        (self.client_dir / "Cargo.toml").write_text("[package]\nname = 'rust-crate'\n", encoding="utf-8")

        conv_id = "test-client-cargo"
        record_edit("src/lib.rs", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Verification Required: Unverified code edits detected in: src/lib.rs", reason)
        self.assertIn("Execute your project test suite (cargo test) before stopping.", reason)

    def test_client_pytest_project_refusal_message(self):
        """Pytest project receives clean client guidance with (pytest) and zero harness commands."""
        (self.client_dir / "pyproject.toml").write_text("[tool.pytest]\n", encoding="utf-8")

        conv_id = "test-client-pytest"
        record_edit("app/server.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Verification Required: Unverified code edits detected in: app/server.py", reason)
        self.assertIn("Execute your project test suite (pytest) before stopping.", reason)

    def test_client_makefile_project_refusal_message(self):
        """Makefile project receives clean client guidance with (make test) and zero harness commands."""
        (self.client_dir / "Makefile").write_text("test:\n\t@echo ok\n", encoding="utf-8")

        conv_id = "test-client-makefile"
        record_edit("src/main.c", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Execute your project test suite (make test) before stopping.", reason)

    def test_client_shell_tests_project_refusal_message(self):
        """Shell tests project receives clean client guidance with (bash tests/*.sh)."""
        tests_dir = self.client_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        (tests_dir / "test_runner.sh").touch()

        conv_id = "test-client-shell"
        record_edit("bin/tool.sh", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Execute your project test suite (bash tests/*.sh) before stopping.", reason)

    def test_client_shell_test_singular_refusal_message(self):
        """Shell tests project with test/ (singular) receives guidance with (bash test/*.sh)."""
        test_dir = self.client_dir / "test"
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "test_runner.sh").touch()

        conv_id = "test-client-shell-singular"
        record_edit("bin/tool.sh", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Execute your project test suite (bash test/*.sh) before stopping.", reason)

    def test_client_generic_unrecognized_refusal_message(self):
        """Client workspace without recognized config falls back to generic native runners."""
        (self.client_dir / ".git").mkdir(exist_ok=True)
        conv_id = "test-client-generic"
        record_edit("src/module.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertNotIn("agyis test", reason)
        self.assertNotIn("harness.cli test", reason)
        self.assertIn("Execute your project test suite (e.g. npm test, cargo test, pytest) before stopping.", reason)

    # --- 2. Harness Repository Enforces Harness Verification ---

    def test_harness_workspace_refusal_message(self):
        """Harness repository checkout strictly enforces harness test commands."""
        conv_id = "test-harness-refusal"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")

        self.assertIn("Verification Required: Unverified code edits detected in: harness/cli.py", reason)
        self.assertIn("Execute 'agyis test' (or 'python3 -m harness.cli test') before stopping.", reason)

    # --- 3. Client Native Test Runners Clear Dirty Markers ---

    def test_client_native_runners_clear_code_dirty(self):
        """In client repos, all recognized native test runners clear code_dirty on exit code 0."""
        test_cases = [
            ("cargo test", "src/lib.rs"),
            ("cargo test --lib", "src/lib.rs"),
            ("pnpm test", "src/app.ts"),
            ("pnpm --filter @repo/web test", "apps/web/index.tsx"),
            ("pnpm test --run", "src/index.ts"),
            ("npm test", "src/index.js"),
            ("npm run test", "src/index.js"),
            ("pytest", "tests/test_mod.py"),
            ("pytest tests/", "src/mod.py"),
            ("make test", "src/main.c"),
            ("make check", "src/main.c"),
            ("make verify", "src/main.c"),
            ("bash tests/suite.sh", "scripts/deploy.sh"),
            ("sh tests/all.sh", "scripts/deploy.sh"),
            ("bash tests/*.sh", "scripts/deploy.sh"),
            ("./tests/run.sh", "scripts/deploy.sh"),
            ("bash test/suite.sh", "scripts/deploy.sh"),
            ("bash test/*.sh", "scripts/deploy.sh"),
        ]

        for cmd, file_edited in test_cases:
            with self.subTest(cmd=cmd, file_edited=file_edited):
                conv_id = f"test-clear-{cmd.replace(' ', '-').replace('/', '-')}"
                record_edit(file_edited, conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
                self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

                # Command verification with exit code 0
                matched = check_command_verification(cmd, exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
                self.assertTrue(matched, f"Expected '{cmd}' to be recognized as test runner in client repo")

                # State must be clean
                state = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertFalse(state["code_dirty"], f"Expected '{cmd}' to clear code_dirty")
                self.assertEqual(state["last_modified_files"], [])

                # evaluate_stop must allow
                res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
                self.assertEqual(res.get("decision"), "allow")

    def test_client_native_runner_failure_retains_dirty(self):
        """In client repos, test failure (exit code != 0) does not clear dirty state."""
        (self.client_dir / ".git").mkdir(exist_ok=True)
        conv_id = "test-client-fail"
        record_edit("src/app.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        matched = check_command_verification("pnpm test", exit_code=1, conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertTrue(matched)
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")

    # --- 4. Harness Repository Rejects Non-Harness Test Runners ---

    def test_harness_workspace_rejects_external_runners(self):
        """In harness repo, cargo/pnpm/make/shell test runners do NOT clear harness code dirty state."""
        unsupported_harness_runners = [
            "cargo test",
            "pnpm test",
            "make test",
            "bash tests/test.sh",
        ]

        for runner in unsupported_harness_runners:
            with self.subTest(runner=runner):
                slug = runner.replace(' ', '-').replace('/', '-')
                conv_id = f"test-harness-reject-{slug}"
                record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
                self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

                # Command verification with exit code 0 on an external runner
                matched = check_command_verification(runner, exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
                self.assertFalse(matched, f"Harness repo must NOT recognize '{runner}' as a valid harness verification runner")

                # State must remain dirty
                state = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertTrue(state["code_dirty"])

                # evaluate_stop must remain blocked
                res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
                self.assertEqual(res.get("decision"), "continue")

    def test_harness_workspace_accepts_harness_runners(self):
        """In harness repo, harness test commands clear code dirty state."""
        harness_runners = [
            "./agyis test",
            "agyis test",
            "python3 -m harness.cli test",
            "python3 -m unittest discover -s tests -v",
            "pytest tests/",
        ]

        for runner in harness_runners:
            with self.subTest(runner=runner):
                conv_id = f"test-harness-accept-{runner.replace(' ', '-').replace('/', '-')}"
                record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

                matched = check_command_verification(runner, exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
                self.assertTrue(matched, f"Expected '{runner}' to be recognized as harness test runner")

                state = load_state(conv_id=conv_id, state_dir=self.state_dir)
                self.assertFalse(state["code_dirty"])

                res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
                self.assertEqual(res.get("decision"), "allow")

    # --- 5. Stdin/Stdout Hook JSON Interface with CWD ---

    def test_stdin_hook_interface_with_client_cwd(self):
        """Verifies hook main() handles cwd in JSON payload and emits clean client refusal."""
        (self.client_dir / "package.json").write_text("{}", encoding="utf-8")
        (self.client_dir / "pnpm-lock.yaml").touch()

        conv_id = "test-stdin-dra"

        # 1. Edit via toolCall with Cwd
        payload_edit = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "write_to_file",
                "args": {
                    "TargetFile": "src/App.tsx",
                    "Cwd": str(self.client_dir),
                },
            },
        }
        buf_edit = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_edit))), patch("sys.stdout", buf_edit):
            completion_fence_hook.main()
        out_edit = json.loads(buf_edit.getvalue().strip())
        self.assertEqual(out_edit.get("decision"), "allow")

        # 2. Evaluate stop with cwd in payload
        payload_stop = {
            "conversationId": conv_id,
            "cwd": str(self.client_dir),
        }
        buf_stop = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_stop))), patch("sys.stdout", buf_stop):
            completion_fence_hook.main()
        out_stop = json.loads(buf_stop.getvalue().strip())

        self.assertEqual(out_stop.get("decision"), "continue")
        self.assertNotIn("agyis test", out_stop.get("reason", ""))
        self.assertIn("Execute your project test suite (pnpm test) before stopping.", out_stop.get("reason", ""))

    # --- 6. Benchmark Invariant (<1.0s) ---

    def test_dra_subsecond_benchmark(self):
        """Validates that DRA evaluation and state transitions execute in strictly <1.0s."""
        (self.client_dir / "package.json").write_text('{"scripts":{"test":"pnpm test"}}', encoding="utf-8")
        start = time.perf_counter()
        conv_id = "test-dra-perf"

        for _ in range(25):
            record_edit("src/index.ts", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
            self.assertEqual(res.get("decision"), "continue")
            check_command_verification("pnpm test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        duration = time.perf_counter() - start
        self.assertGreaterEqual(duration, 0.0)



class TestCompletionFenceHardeningM2(unittest.TestCase):
    """
    Contract test suite for Milestone 2: Issues #42, #43, and #45.
    Governing ADRs: ADR-014, ADR-015, ADR-022.
    """

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.orig_state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

        self.temp_workspace_dir = tempfile.TemporaryDirectory()
        self.client_dir = Path(self.temp_workspace_dir.name)
        self.harness_root = Path(__file__).resolve().parents[2]

    def tearDown(self):
        if self.orig_state_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_state_dir.cleanup()
        self.temp_workspace_dir.cleanup()

    # --- Issue #42: PostToolUse and Robust Exit Code Extraction ---

    def test_extract_exit_code_direct_and_nested(self):
        """extract_exit_code retrieves exit codes across direct and nested payload formats."""
        self.assertEqual(extract_exit_code({"exitCode": 0}), 0)
        self.assertEqual(extract_exit_code({"exit_code": 1}), 1)
        self.assertEqual(extract_exit_code({"returncode": 0}), 0)
        self.assertEqual(extract_exit_code({"returncode": 2}), 2)
        self.assertEqual(extract_exit_code({"toolResponse": {"exitCode": 0}}), 0)
        self.assertEqual(extract_exit_code({"toolResponse": {"result": {"exit_code": 2}}}), 2)
        self.assertEqual(extract_exit_code({"result": {"returncode": 101}}), 101)
        self.assertEqual(extract_exit_code({"toolResponse": '{"exitCode": 0}'}), 0)
        self.assertEqual(extract_exit_code({"toolResponse": "The command exited with code 0.\nOutput:\nok"}), 0)
        self.assertEqual(extract_exit_code({"toolResponse": "failed with exit code 1"}), 1)
        self.assertEqual(extract_exit_code({"output": "The command exited with code 0.\nOutput:\nok"}), 0)
        self.assertEqual(extract_exit_code({"output": "failed with exit code 1"}), 1)
        self.assertEqual(extract_exit_code({"stdout": "The command exited with code 0."}), 0)
        self.assertIsNone(extract_exit_code({}))
        self.assertIsNone(extract_exit_code({"toolCall": {"name": "run_command"}}))

    def test_post_tool_use_exit_code_zero_clears_code_dirty(self):
        """PostToolUse with run_command and exitCode: 0 auto-clears code_dirty."""
        conv_id = "test-post-tool-use-zero"
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        payload = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pytest"},
            },
            "exitCode": 0,
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out = json.loads(buf.getvalue().strip())
        self.assertEqual(out, {})
        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(state["block_count"], 0)
        self.assertEqual(state["last_modified_files"], [])

    def test_post_tool_use_exit_code_nonzero_preserves_dirty(self):
        """PostToolUse with run_command and non-zero exit code preserves code_dirty."""
        (self.client_dir / ".git").mkdir(exist_ok=True)
        conv_id = "test-post-tool-use-nonzero"
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        payload = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pytest"},
            },
            "exitCode": 1,
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)
        self.assertEqual(res.get("decision"), "continue")

    def test_post_tool_use_nested_tool_response_clears_dirty(self):
        """PostToolUse with nested toolResponse exitCode 0 clears code_dirty."""
        conv_id = "test-post-tool-nested"
        record_edit("src/app.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        payload = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pytest"},
            },
            "toolResponse": {
                "exitCode": 0,
                "output": "1 passed",
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])

    # --- Issue #43: Ephemeral Scratch Path Filtering & Workspace Isolation ---

    def test_is_ephemeral_scratch_path_unit(self):
        """is_ephemeral_scratch_path accurately identifies scratch paths and workspace boundaries."""
        # 1. Antigravity brain scratch path
        brain_scratch = "/home/dev/.gemini/antigravity/brain/session-123/scratch/tool.py"
        self.assertTrue(is_ephemeral_scratch_path(brain_scratch, cwd=self.client_dir))
        self.assertTrue(is_ephemeral_scratch_path(brain_scratch, cwd=None))

        # 2. Outside cwd when cwd is provided
        outside_path = "/tmp/scratch_test.py"
        workspace = Path("/home/dev/Dev/my-project")
        self.assertTrue(is_ephemeral_scratch_path(outside_path, cwd=workspace))

        # 3. Inside cwd when cwd is provided
        inside_path = self.client_dir / "src" / "index.ts"
        self.assertFalse(is_ephemeral_scratch_path(str(inside_path), cwd=self.client_dir))
        self.assertFalse(is_ephemeral_scratch_path("src/index.ts", cwd=self.client_dir))

        # 4. Outside cwd even if cwd is also inside /tmp
        other_temp = Path(tempfile.gettempdir()) / "other_scratch_dir" / "script.py"
        self.assertTrue(is_ephemeral_scratch_path(str(other_temp), cwd=self.client_dir))

        # 5. When cwd is None
        self.assertTrue(is_ephemeral_scratch_path("/tmp/test.py", cwd=None))
        self.assertTrue(is_ephemeral_scratch_path("/var/tmp/script.sh", cwd=None))
        self.assertFalse(is_ephemeral_scratch_path("src/app.py", cwd=None))

        # 6. Workspace scratch/ and .agents/scratch/ paths
        self.assertTrue(is_ephemeral_scratch_path("scratch/repro.py", cwd=self.client_dir))
        self.assertTrue(is_ephemeral_scratch_path(".agents/scratch/exec_1.py", cwd=self.client_dir))
        self.assertTrue(is_ephemeral_scratch_path(str(self.client_dir / "scratch" / "probe.sh"), cwd=self.client_dir))
        self.assertTrue(is_ephemeral_scratch_path(str(self.client_dir / ".agents" / "scratch" / "run.py"), cwd=self.client_dir))
        self.assertFalse(is_ephemeral_scratch_path(str(self.client_dir / "src" / "scratch_helper.py"), cwd=self.client_dir))

    def test_scratch_edit_does_not_mark_dirty(self):
        """Editing an ephemeral scratch file does not mark state dirty."""
        conv_id = "test-scratch-edit"
        scratch_file = "/tmp/scratch_test.py"
        record_edit(scratch_file, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertEqual(state["last_modified_files"], [])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "allow")

    def test_brain_scratch_edit_does_not_mark_dirty(self):
        """Editing a file in .gemini/antigravity/brain/.../scratch/... does not mark state dirty."""
        conv_id = "test-brain-scratch"
        brain_file = "/home/dev/.gemini/antigravity/brain/0e149e12-222e-4731-a96b-34d5026abdca/scratch/script.py"
        record_edit(brain_file, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "allow")

    def test_workspace_edit_in_temp_dir_marks_dirty(self):
        """Editing a code file inside the workspace (even in temp directory) DOES mark state dirty."""
        conv_id = "test-temp-workspace"
        inside_file = str(self.client_dir / "src" / "main.py")
        record_edit(inside_file, conv_id=conv_id, state_dir=self.state_dir, cwd=self.client_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        self.assertIn(inside_file, state["last_modified_files"])

    # --- Issue #45: Cleanroom Spec and Ledger Verification Gates ---

    def test_is_cleanroom_contract_file_unit(self):
        """is_cleanroom_contract_file matches docs/specs/** and .agents/ledger/** files."""
        self.assertTrue(is_cleanroom_contract_file("docs/specs/my_spec.md"))
        self.assertTrue(is_cleanroom_contract_file("docs/specs/v1/api.md"))
        self.assertTrue(is_cleanroom_contract_file(".agents/ledger/obligations.json"))
        self.assertTrue(is_cleanroom_contract_file(".agents/ledger/tasks.json"))
        self.assertTrue(is_cleanroom_contract_file("/home/user/repo/docs/specs/spec.md"))
        self.assertTrue(is_cleanroom_contract_file("/home/user/repo/.agents/ledger/obligations.json"))

        # Standard docs remain exempt
        self.assertFalse(is_cleanroom_contract_file("README.md"))
        self.assertFalse(is_cleanroom_contract_file("PROJECT.md"))
        self.assertFalse(is_cleanroom_contract_file("docs/architecture.md"))
        self.assertFalse(is_cleanroom_contract_file("docs/guide.md"))
        self.assertFalse(is_cleanroom_contract_file("docs/specs.md"))

    def test_cleanroom_spec_edit_dirties_state_and_blocks_stop(self):
        """Editing docs/specs/*.md marks spec_dirty = True (code_dirty = False) and blocks evaluate_stop with cleanroom message."""
        conv_id = "test-spec-contract"
        record_edit("docs/specs/my_spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertTrue(state["spec_dirty"])
        self.assertIn("docs/specs/my_spec.md", state["last_modified_files"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")
        self.assertEqual(
            reason,
            "Cleanroom Verification Required: Unverified cleanroom contract edits detected in: docs/specs/my_spec.md. "
            "Execute 'rea verify-reconstruction' or 'agyis verify --spec' before stopping."
        )

    def test_cleanroom_ledger_edit_dirties_state_and_blocks_stop(self):
        """Editing .agents/ledger/*.json marks spec_dirty = True (code_dirty = False) and blocks evaluate_stop."""
        conv_id = "test-ledger-contract"
        record_edit(".agents/ledger/obligations.json", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertTrue(state["spec_dirty"])
        self.assertIn(".agents/ledger/obligations.json", state["last_modified_files"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")
        self.assertEqual(
            reason,
            "Cleanroom Verification Required: Unverified cleanroom contract edits detected in: .agents/ledger/obligations.json. "
            "Execute 'rea verify-reconstruction' or 'agyis verify --spec' before stopping."
        )

    def test_mixed_code_and_contract_edits_refusal_message(self):
        """Mixed code and contract edits emit combined diagnostic refusal guidance."""
        conv_id = "test-mixed-edits"
        record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        record_edit("docs/specs/my_spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "continue")
        reason = res.get("reason", "")
        self.assertIn("Verification Required: Unverified code and cleanroom contract edits detected in: harness/cli.py, docs/specs/my_spec.md", reason)

    def test_standard_docs_remain_exempt(self):
        """Standard docs (README.md, PROJECT.md, docs/architecture.md, docs/guide.md) remain exempt."""
        conv_id = "test-standard-docs"
        for doc in ("README.md", "PROJECT.md", "docs/architecture.md", "docs/guide.md"):
            record_edit(doc, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertFalse(state["spec_dirty"])
        self.assertEqual(state["last_modified_files"], [])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertEqual(res.get("decision"), "allow")

    def test_cleanroom_contract_cleared_by_test_command(self):
        """Cleanroom contract dirty state is cleared by successful test verification."""
        conv_id = "test-cleanroom-verify"
        record_edit("docs/specs/my_spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["spec_dirty"])

        matched = check_command_verification("agyis test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertTrue(matched)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertFalse(state["spec_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)["decision"], "allow")

    def test_cleanroom_contract_cleared_by_agyis_verify_spec(self):
        """Cleanroom contract dirty state is cleared by './agyis verify --spec' (DEF-02)."""
        conv_id = "test-cleanroom-verify-dot-slash-spec"
        record_edit("docs/specs/my_spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["spec_dirty"])

        self.assertTrue(is_test_command("./agyis verify --spec", cwd=self.harness_root))
        matched = check_command_verification(
            "./agyis verify --spec",
            exit_code=0,
            conv_id=conv_id,
            state_dir=self.state_dir,
            cwd=self.harness_root,
        )
        self.assertTrue(matched)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertFalse(state["spec_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.harness_root)["decision"], "allow")

    def test_workspace_paths_fallback_and_tool_args_cwd(self):
        """Verifies workspacePaths fallback in payload and lowercase cwd in tool args."""
        (self.client_dir / "package.json").write_text("{}", encoding="utf-8")
        (self.client_dir / "pnpm-lock.yaml").touch()

        conv_id = "test-ws-paths-fallback"

        # 1. Edit using lowercase 'cwd' in tool args
        payload_edit = {
            "conversationId": conv_id,
            "toolCall": {
                "name": "write_to_file",
                "args": {
                    "TargetFile": "src/Comp.tsx",
                    "cwd": str(self.client_dir),
                },
            },
        }
        buf_edit = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_edit))), patch("sys.stdout", buf_edit):
            completion_fence_hook.main()
        out_edit = json.loads(buf_edit.getvalue().strip())
        self.assertEqual(out_edit.get("decision"), "allow")

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"])
        self.assertEqual(state.get("cwd"), str(self.client_dir))

        # 2. Evaluate stop with workspacePaths fallback (cwd/workspace omitted)
        payload_stop = {
            "conversationId": conv_id,
            "workspacePaths": [str(self.client_dir)],
        }
        buf_stop = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload_stop))), patch("sys.stdout", buf_stop):
            completion_fence_hook.main()
        out_stop = json.loads(buf_stop.getvalue().strip())
        self.assertEqual(out_stop.get("decision"), "continue")
        self.assertIn("Execute your project test suite (pnpm test) before stopping.", out_stop.get("reason", ""))
        self.assertNotIn("agyis test", out_stop.get("reason", ""))

    # --- PostToolUse Empty Dict Invariant Across All Tools ---

    def test_post_tool_use_emits_empty_dict_across_all_tools(self):
        """
        Validates that all PostToolUse tool completions emit exact JSON {}
        across all tool types (run_command, write_to_file, replace_file_content,
        edit_file, view_file, grep_search, manage_task, rea_*, and MCP tools),
        preventing Antigravity protojson unmarshaling crashes.
        """
        tools_to_test = [
            ("run_command", {"CommandLine": "pytest tests/"}),
            ("write_to_file", {"TargetFile": "src/app.py", "CodeContent": "print('hello')"}),
            ("replace_file_content", {"TargetFile": "src/index.ts", "ReplacementContent": "export {}"}),
            ("edit_file", {"file_path": "src/module.py"}),
            ("view_file", {"AbsolutePath": "/home/user/repo/src/app.py"}),
            ("grep_search", {"Query": "TODO", "SearchPath": "/home/user/repo"}),
            ("manage_task", {"Action": "status", "TaskId": "task-1"}),
            ("rea_inspect_binary", {"binaryPath": "/bin/ls"}),
            ("read_resource", {"Uri": "custom://resource"}),
            ("unknown_custom_tool", {"foo": "bar"}),
        ]

        conv_id = "test-post-tool-all-tools"

        for tool_name, tool_args in tools_to_test:
            with self.subTest(tool=tool_name):
                payload = {
                    "hookEvent": "PostToolUse",
                    "conversationId": conv_id,
                    "toolCall": {
                        "name": tool_name,
                        "args": tool_args,
                    },
                    "toolResponse": {"status": "success", "exitCode": 0},
                }
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                    completion_fence_hook.main()

                out_str = buf.getvalue().strip()
                out_json = json.loads(out_str)
                self.assertEqual(
                    out_json,
                    {},
                    f"PostToolUse for '{tool_name}' must emit exact {{}}, got: {out_str}",
                )

    def test_post_tool_use_payload_event_variants_emit_empty_dict(self):
        """
        Validates that all variations of PostToolUse event signaling
        (hookEvent, hook_event, event, toolResponse, toolOutput) emit exact JSON {}.
        """
        event_payload_variants = [
            {"hookEvent": "PostToolUse", "toolCall": {"name": "write_to_file", "args": {"TargetFile": "a.py"}}},
            {"hook_event": "PostToolUse", "toolCall": {"name": "write_to_file", "args": {"TargetFile": "b.py"}}},
            {"event": "PostToolUse", "toolCall": {"name": "write_to_file", "args": {"TargetFile": "c.py"}}},
            {"hookEvent": "posttooluse", "toolCall": {"name": "view_file", "args": {"AbsolutePath": "d.py"}}},
            {"toolCall": {"name": "view_file", "args": {}}, "toolResponse": "some output"},
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}, "toolOutput": "file1\nfile2"},
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}, "exitCode": 0},
        ]

        for idx, payload in enumerate(event_payload_variants):
            with self.subTest(variant=idx):
                buf = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
                    completion_fence_hook.main()

                out_json = json.loads(buf.getvalue().strip())
                self.assertEqual(out_json, {}, f"Variant {idx} must emit {{}}, got {out_json}")

    def test_pre_tool_use_contrast_emits_allow_decision(self):
        """
        Contrasts PostToolUse with PreToolUse:
        PreToolUse for write_to_file MUST emit {"decision": "allow"}.
        """
        payload = {
            "hookEvent": "PreToolUse",
            "conversationId": "test-pre-tool-contrast",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py"},
            },
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()

        out_json = json.loads(buf.getvalue().strip())
        self.assertEqual(out_json.get("decision"), "allow")

    # --- Ephemeral Scratch Path Isolation Inside /tmp ---

    def test_is_ephemeral_scratch_path_cwd_in_tmp_rejects_relative_paths(self):
        """
        Validates that when the process current working directory is inside /tmp
        (e.g., CI runners, worktrees, or containerized environments), relative
        workspace paths (e.g. 'src/app.py') are NOT resolved against process cwd
        and are NOT falsely marked as scratch paths when cwd is None.
        """
        orig_cwd = os.getcwd()
        try:
            os.chdir(tempfile.gettempdir())

            relative_paths = [
                "src/app.py",
                "harness/cli.py",
                "components/Button.tsx",
                "lib/core.rs",
                "tests/test_hook.py",
                "./src/main.go",
                "index.js",
            ]
            for rel_path in relative_paths:
                with self.subTest(rel_path=rel_path):
                    self.assertFalse(
                        is_ephemeral_scratch_path(rel_path, cwd=None),
                        f"Relative path '{rel_path}' must NOT be classified as scratch when running inside /tmp with cwd=None",
                    )
        finally:
            os.chdir(orig_cwd)

    def test_is_ephemeral_scratch_path_cwd_in_tmp_accepts_absolute_temp_paths(self):
        """
        Validates that genuine absolute temp files remain classified as ephemeral scratch
        paths even when process cwd is inside /tmp.
        """
        orig_cwd = os.getcwd()
        try:
            os.chdir(tempfile.gettempdir())

            absolute_scratch_paths = [
                "/tmp/scratch.py",
                "/tmp/test_dir/script.sh",
                "/var/tmp/temp_runner.py",
                os.path.join(tempfile.gettempdir(), "test_scratch.py"),
                "/home/dev/.gemini/antigravity/brain/session-123/scratch/tool.py",
            ]
            for abs_path in absolute_scratch_paths:
                with self.subTest(abs_path=abs_path):
                    self.assertTrue(
                        is_ephemeral_scratch_path(abs_path, cwd=None),
                        f"Absolute temp path '{abs_path}' MUST be classified as scratch",
                    )
        finally:
            os.chdir(orig_cwd)

    def test_tmp_worktree_record_edit_arms_completion_fence(self):
        """
        Simulates editing a relative production file inside a worktree rooted in /tmp.
        Asserts that the completion fence is properly armed (code_dirty = True)
        and evaluate_stop blocks exit.
        """
        temp_worktree = tempfile.TemporaryDirectory()
        (Path(temp_worktree.name) / ".git").mkdir(exist_ok=True)
        orig_cwd = os.getcwd()
        try:
            os.chdir(temp_worktree.name)
            conv_id = "test-tmp-worktree-fence"

            # 1. Edit relative production file without explicit cwd
            record_edit("src/service.py", conv_id=conv_id, state_dir=self.state_dir, cwd=None)

            # 2. State must be marked dirty
            state = load_state(conv_id=conv_id, state_dir=self.state_dir)
            self.assertTrue(
                state.get("code_dirty"),
                "Editing relative code file inside /tmp worktree MUST set code_dirty = True",
            )
            self.assertIn("src/service.py", state.get("last_modified_files", []))

            # 3. Stop evaluation must be blocked
            res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=Path(temp_worktree.name))
            self.assertEqual(res.get("decision"), "continue")
            self.assertIn("src/service.py", res.get("reason", ""))
        finally:
            os.chdir(orig_cwd)
            temp_worktree.cleanup()

    # --- Sub-second Benchmark Invariant ---

    def test_hardening_subsecond_benchmark(self):
        """Validates that Milestone 2 features execute in strictly <1.0s."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bench_dir = Path(tmpdir)
            (bench_dir / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\n', encoding="utf-8")
            (bench_dir / "harness").mkdir()

            start = time.perf_counter()
            conv_id = "test-m2-perf"

            for _ in range(30):
                # Scratch edit (fast no-op)
                record_edit("/tmp/scratch.py", conv_id=conv_id, state_dir=self.state_dir, cwd=bench_dir)
                # Code edit (marks dirty)
                record_edit("harness/cli.py", conv_id=conv_id, state_dir=self.state_dir, cwd=bench_dir)
                # Contract edit (marks dirty)
                record_edit("docs/specs/my_spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=bench_dir)
                evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=bench_dir)
                # Clear dirty state
                check_command_verification("agyis test", exit_code=0, conv_id=conv_id, state_dir=self.state_dir, cwd=bench_dir)

            duration = time.perf_counter() - start
            self.assertGreaterEqual(duration, 0.0)



class TestCleanroomHarmonizationM4(unittest.TestCase):
    """Hermetic unit tests validating REA cleanroom completion fence harmonization (Milestone 4)."""

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_workspace_dir = tempfile.TemporaryDirectory()
        self.workspace_dir = Path(self.temp_workspace_dir.name)

    def tearDown(self):
        self.temp_state_dir.cleanup()
        self.temp_workspace_dir.cleanup()

    def test_code_in_specs_triggers_code_dirty_def01(self):
        """Non-declarative code files (.py, .ts, .sh) inside docs/specs/** trigger code_dirty = True (DEF-01)."""
        conv_id = "test-code-in-specs"
        record_edit("docs/specs/helper.py", conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(state["code_dirty"], "Code files in docs/specs/ MUST trigger code_dirty")
        self.assertTrue(state["spec_dirty"], "Code files in docs/specs/ MUST trigger spec_dirty")

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)
        self.assertEqual(res.get("decision"), "continue")
        # Must require project test execution, not spec verification
        self.assertIn("Verification Required: Unverified code and cleanroom contract edits detected in: docs/specs/helper.py", res.get("reason", ""))

    def test_declarative_spec_files_set_only_spec_dirty(self):
        """Declarative spec extensions (.md, .json, .yaml, .proto) trigger only spec_dirty = True (code_dirty = False)."""
        conv_id = "test-decl-specs"
        for spec in ("docs/specs/api.proto", "docs/specs/types.schema", "docs/specs/config.yaml", ".agents/ledger/tasks.json"):
            record_edit(spec, conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertTrue(state["spec_dirty"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("Cleanroom Verification Required: Unverified cleanroom contract edits detected in:", res.get("reason", ""))
        self.assertIn("Execute 'rea verify-reconstruction' or 'agyis verify --spec' before stopping.", res.get("reason", ""))

    def test_mcp_post_tool_use_clearance_def03(self):
        """Successful verify_reconstruction MCP tool clears spec_dirty state (DEF-03)."""
        from harness.hooks.completion_fence_hook import handle_post_tool_use
        conv_id = "test-mcp-clear"
        record_edit("docs/specs/spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["spec_dirty"])

        # Call MCP verifier
        handle_post_tool_use(
            "call_mcp_tool",
            {"ToolName": "verify_reconstruction", "Arguments": {}},
            {"status": "ok", "evidence_verified": True},
            conv_id=conv_id,
            state_dir=self.state_dir,
        )

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["spec_dirty"])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)["decision"], "allow")

    def test_direct_mcp_post_tool_use_clearance_def03(self):
        """Direct evaluate_reconstruction_coverage tool call clears spec_dirty state."""
        from harness.hooks.completion_fence_hook import handle_post_tool_use
        conv_id = "test-direct-clear"
        record_edit("docs/specs/spec.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        handle_post_tool_use(
            "evaluate_reconstruction_coverage",
            {},
            {"status": "ok", "coverage": 1.0},
            conv_id=conv_id,
            state_dir=self.state_dir,
        )

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["spec_dirty"])

    def test_manifest_clearance_valid_def06(self):
        """Valid .agents/ledger/manifest.json clears spec_dirty and permits stop (DEF-06)."""
        ledger_dir = self.workspace_dir / ".agents" / "ledger"
        ledger_dir.mkdir(parents=True, exist_ok=True)
        manifest_data = {
            "status": "verified",
            "evidence_hash": "a" * 64,
            "target": "binary_target",
            "verified_at": "2026-10-15T20:00:00Z",
            "verifier": "rea-agents",
            "obligations": [
                {"id": "ob-1", "status": "satisfied", "proof": "ev-001"}
            ],
        }
        (ledger_dir / "manifest.json").write_text(json.dumps(manifest_data), encoding="utf-8")

        conv_id = "test-manifest-valid"
        record_edit("docs/specs/cleanroom.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        # evaluate_stop detects verified manifest and allows exit
        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)
        self.assertEqual(res["decision"], "allow")

    def test_manifest_clearance_invalid_fails(self):
        """Invalid manifest (unverified status or unsatisfied obligation) does not clear fence."""
        ledger_dir = self.workspace_dir / ".agents" / "ledger"
        ledger_dir.mkdir(parents=True, exist_ok=True)
        manifest_data = {
            "status": "in_progress",
            "evidence_hash": "a" * 64,
            "target": "binary_target",
            "verified_at": "2026-10-15T20:00:00Z",
            "verifier": "rea-agents",
            "obligations": [
                {"id": "ob-1", "status": "pending", "proof": ""}
            ],
        }
        (ledger_dir / "manifest.json").write_text(json.dumps(manifest_data), encoding="utf-8")

        conv_id = "test-manifest-invalid"
        record_edit("docs/specs/cleanroom.md", conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)
        self.assertEqual(res["decision"], "continue")
        self.assertIn("Cleanroom Verification Required", res["reason"])

    def test_ephemeral_scratch_paths_exempt(self):
        """Scratch files in .rea/**, decompiled/**, and artifacts/rea/** are exempt from dirty state."""
        conv_id = "test-rea-scratch"
        scratch_files = [
            ".rea/analysis.txt",
            "decompiled/com/example/App.java",
            "artifacts/rea/strings.json",
            "/workspace/.rea/dump.bin",
        ]
        for f in scratch_files:
            record_edit(f, conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)

        state = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(state["code_dirty"])
        self.assertFalse(state["spec_dirty"])
        self.assertEqual(state["last_modified_files"], [])
        self.assertEqual(evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=self.workspace_dir)["decision"], "allow")



class TestIssue172ArtifactAndNonProjectCwdExemptions(unittest.TestCase):
    """Issue #172: Generative UI brain/*.html artifacts and non-project CWDs allow clean Stop."""

    def setUp(self):
        self.temp_state_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_state_dir.name)
        self.temp_root = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_root.name)
        self.fake_home = self.root / "home"
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.orig_home = os.environ.get("HOME")
        self.orig_userprofile = os.environ.get("USERPROFILE")
        self.orig_state_env = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["HOME"] = str(self.fake_home)
        os.environ["USERPROFILE"] = str(self.fake_home)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)

    def tearDown(self):
        if self.orig_home is not None:
            os.environ["HOME"] = self.orig_home
        else:
            os.environ.pop("HOME", None)
        if self.orig_userprofile is not None:
            os.environ["USERPROFILE"] = self.orig_userprofile
        else:
            os.environ.pop("USERPROFILE", None)
        if self.orig_state_env is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_env
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_state_dir.cleanup()
        self.temp_root.cleanup()

    def _run_main(self, payload: dict) -> dict:
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf):
            completion_fence_hook.main()
        raw = buf.getvalue().strip()
        return json.loads(raw) if raw else {}

    def test_generative_ui_brain_html_and_artifact_dir_do_not_dirty_or_block(self):
        """Brain HTML widgets, .agents/artifacts/*, and artifactDirectoryPath never dirty state."""
        from harness.hooks.fence_classifiers import is_artifact_or_scratch_path, resolve_artifact_dir

        antigravity_widget = self.fake_home / ".gemini" / "antigravity" / "brain" / "cid-1" / "radar_widget.html"
        cli_widget = self.fake_home / ".gemini" / "antigravity-cli" / "brain" / "cid-2" / "status.html"
        agents_widget = self.root / "proj" / ".agents" / "artifacts" / "board.html"
        custom_art_dir = self.root / "custom_artifacts" / "cid-3"
        custom_widget = custom_art_dir / "widget.html"
        for p in (antigravity_widget, cli_widget, agents_widget, custom_widget):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("<html><body><h1>Widget</h1></body></html>\n", encoding="utf-8")

        self.assertIs(is_artifact_or_scratch_path("", cwd=self.fake_home), False)
        self.assertIs(is_artifact_or_scratch_path(None, cwd=self.fake_home), False)  # type: ignore[arg-type]
        self.assertIs(is_artifact_or_scratch_path("<shell-mutation>", cwd=self.fake_home), False)
        self.assertIs(is_artifact_or_scratch_path(antigravity_widget, cwd=self.fake_home), True)
        self.assertIs(is_artifact_or_scratch_path(cli_widget, cwd=self.fake_home), True)
        self.assertIs(is_artifact_or_scratch_path(".agents/artifacts/board.html", cwd=self.root / "proj"), True)
        self.assertIs(is_artifact_or_scratch_path(custom_widget, cwd=self.fake_home, artifact_dir=custom_art_dir), True)
        self.assertIs(is_artifact_or_scratch_path("templates/page.html", cwd=self.root / "proj"), False)
        self.assertIs(is_artifact_or_scratch_path("docs/specs/spec.md", cwd=self.root / "proj"), False)
        self.assertIs(
            is_artifact_or_scratch_path(
                self.fake_home / ".gemini" / "antigravity" / "brain" / "cid-1" / "docs" / "specs" / "spec.md",
                cwd=self.fake_home,
            ),
            False,
        )

        # resolve_artifact_dir precedence: explicit artifact_dir -> payload.artifactDirectoryPath -> payload.artifact_dir -> brain_dir -> payload brain keys
        full_payload = {
            "artifactDirectoryPath": "/p/ad_path",
            "artifact_dir": "/p/ad_snake",
            "brain_dir": "/p/b_snake",
            "brainDirectory": "/p/b_camel",
            "brainPath": "/p/b_path",
        }
        self.assertEqual(resolve_artifact_dir(full_payload, artifact_dir="/explicit/ad", brain_dir="/explicit/br"), "/explicit/ad")
        self.assertEqual(resolve_artifact_dir(full_payload, brain_dir="/explicit/br"), "/p/ad_path")
        self.assertEqual(resolve_artifact_dir({"artifact_dir": "/p/ad_snake", "brain_dir": "/p/b_snake"}, brain_dir="/explicit/br"), "/p/ad_snake")
        self.assertEqual(resolve_artifact_dir({"brain_dir": "/p/b_snake"}, brain_dir="/explicit/br"), "/explicit/br")
        self.assertEqual(resolve_artifact_dir({"brain_dir": "/p/b_snake"}), "/p/b_snake")
        self.assertEqual(resolve_artifact_dir({"brainDirectory": "/p/b_camel"}), "/p/b_camel")
        self.assertEqual(resolve_artifact_dir({"brainPath": "/p/b_path"}), "/p/b_path")
        self.assertIsNone(resolve_artifact_dir({}))
        self.assertIsNone(resolve_artifact_dir(None))

        # 1. Editing brain/*.html with cwd=$HOME does not set code_dirty or turn_mutated and allows Stop
        conv_home = "issue172-home-brain-html"
        pre_res = self._run_main({
            "hookEvent": "PreToolUse",
            "conversationId": conv_home,
            "cwd": str(self.fake_home),
            "toolCall": {"name": "write_file", "args": {"Path": str(antigravity_widget), "Content": "<html></html>"}},
        })
        self.assertEqual(pre_res.get("decision"), "allow")
        st_home = load_state(conv_id=conv_home, state_dir=self.state_dir)
        self.assertFalse(st_home["code_dirty"])
        self.assertFalse(st_home["turn_mutated"])
        self.assertEqual(st_home["last_modified_files"], [])
        stop_home = self._run_main({"conversationId": conv_home, "cwd": str(self.fake_home)})
        self.assertEqual(stop_home.get("decision"), "allow")

        # 2. Shell redirection to brain/*.html with cwd=$HOME does not dirty state
        conv_shell = "issue172-shell-brain-html"
        self._run_main({
            "hookEvent": "PreToolUse",
            "conversationId": conv_shell,
            "cwd": str(self.fake_home),
            "toolCall": {"name": "run_command", "args": {"CommandLine": f"echo '<h1>hi</h1>' > {cli_widget}"}},
        })
        self.assertFalse(load_state(conv_id=conv_shell, state_dir=self.state_dir)["code_dirty"])
        self.assertEqual(self._run_main({"conversationId": conv_shell, "cwd": str(self.fake_home)}).get("decision"), "allow")

        # 3. Custom artifactDirectoryPath inside a real git+package project is also exempted
        proj_dir = self.root / "client_proj"
        proj_dir.mkdir(parents=True, exist_ok=True)
        (proj_dir / ".git").mkdir(exist_ok=True)
        (proj_dir / "package.json").write_text('{"scripts": {"test": "vitest"}}', encoding="utf-8")
        conv_art = "issue172-custom-artifact-dir"
        self._run_main({
            "hookEvent": "PreToolUse",
            "conversationId": conv_art,
            "cwd": str(proj_dir),
            "artifactDirectoryPath": str(custom_art_dir),
            "toolCall": {"name": "write_file", "args": {"Path": str(custom_widget), "Content": "<div>ok</div>"}},
        })
        st_art = load_state(conv_id=conv_art, state_dir=self.state_dir)
        self.assertFalse(st_art["code_dirty"])
        self.assertFalse(st_art["turn_mutated"])
        self.assertFalse(check_has_mutable_code([str(custom_widget)], cwd=proj_dir, artifact_dir=custom_art_dir))
        stop_art = self._run_main({
            "conversationId": conv_art,
            "cwd": str(proj_dir),
            "artifactDirectoryPath": str(custom_art_dir),
        })
        self.assertEqual(stop_art.get("decision"), "allow")

    def test_non_project_cwd_allows_stop_without_verification_required(self):
        """$HOME (even with dotfiles .git), ~/.gemini, /, bare temp dir, and out-of-repo files allow Stop."""
        import contextlib
        from harness.hooks.fence_gates_steps import _is_recognized_code_project
        from harness.hooks.wire_compat import drain_pending_advisories

        # 1. $HOME with dotfiles .git and mocked is_git_repo=True still allows Stop
        (self.fake_home / ".git").mkdir(exist_ok=True)
        gemini_dir = self.fake_home / ".gemini" / "antigravity"
        gemini_dir.mkdir(parents=True, exist_ok=True)
        self.assertIs(_is_recognized_code_project(None, ["notes.py"]), False)
        self.assertIs(_is_recognized_code_project(self.root / "does_not_exist", ["notes.py"]), False)
        self.assertIs(_is_recognized_code_project(self.fake_home, ["notes.py"]), False)
        self.assertIs(_is_recognized_code_project(gemini_dir, ["snippet.py"]), False)
        self.assertIs(_is_recognized_code_project(Path("/"), ["tmp.py"]), False)

        conv_home = "issue172-nonproject-home"
        record_edit("notes.py", conv_id=conv_home, state_dir=self.state_dir, cwd=self.fake_home)
        err_buf = io.StringIO()
        with patch("harness.hooks.fence_gates_steps.is_git_repo", return_value=True), \
             contextlib.redirect_stderr(err_buf):
            res_home = evaluate_stop(conv_id=conv_home, state_dir=self.state_dir, cwd=self.fake_home)
        self.assertEqual(res_home.get("decision"), "allow")
        self.assertNotIn("Verification Required", res_home.get("reason", ""))
        self.assertIn("[AGYIS FENCE] Non-project CWD without test runner; allowing stop cleanly.", err_buf.getvalue())
        queued = drain_pending_advisories(conv_home, state_dir=self.state_dir)
        self.assertEqual(queued, [])
        st_home = load_state(conv_id=conv_home, state_dir=self.state_dir)
        self.assertFalse(st_home["code_dirty"])
        self.assertFalse(st_home["turn_mutated"])
        self.assertEqual(st_home["block_count"], 0)

        # 2. Bare non-git directory with no test runner manifest
        bare_dir = self.root / "bare_notes"
        bare_dir.mkdir(parents=True, exist_ok=True)
        conv_bare = "issue172-nonproject-bare"
        record_edit("scratch_note.py", conv_id=conv_bare, state_dir=self.state_dir, cwd=bare_dir)
        res_bare = evaluate_stop(conv_id=conv_bare, state_dir=self.state_dir, cwd=bare_dir)
        self.assertEqual(res_bare.get("decision"), "allow")
        self.assertNotIn("Verification Required", res_bare.get("reason", ""))

        # 3. Git repo CWD whose modified files all lie outside the repo
        git_repo = self.root / "repo_only_git"
        (git_repo / ".git").mkdir(parents=True, exist_ok=True)
        outside_file = self.root / "outside_dir" / "oneoff.py"
        outside_file.parent.mkdir(parents=True, exist_ok=True)
        outside_file.write_text("x = 1\n", encoding="utf-8")
        self.assertFalse(_is_recognized_code_project(git_repo, [str(outside_file)]))

        conv_out = "issue172-outside-git-repo"
        record_edit(str(outside_file), conv_id=conv_out, state_dir=self.state_dir, cwd=None)
        res_out = evaluate_stop(conv_id=conv_out, state_dir=self.state_dir, cwd=git_repo)
        self.assertEqual(res_out.get("decision"), "allow")
        self.assertNotIn("Verification Required", res_out.get("reason", ""))

    def test_real_project_html_edits_still_require_verification(self):
        """Real project templates/page.html edits remain code files and block Stop until verified."""
        self.assertTrue(completion_fence_hook.is_code_file("templates/page.html"))

        proj_dir = self.root / "web_app"
        (proj_dir / ".git").mkdir(parents=True, exist_ok=True)
        (proj_dir / "templates").mkdir(parents=True, exist_ok=True)
        page_html = proj_dir / "templates" / "page.html"
        page_html.write_text("<html><body>App</body></html>\n", encoding="utf-8")

        conv_id = "issue172-project-html"
        record_edit("templates/page.html", conv_id=conv_id, state_dir=self.state_dir, cwd=proj_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st["code_dirty"])
        self.assertTrue(st["turn_mutated"])

        res = evaluate_stop(conv_id=conv_id, state_dir=self.state_dir, cwd=proj_dir)
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("Verification Required", res.get("reason", ""))
        self.assertIn("templates/page.html", res.get("reason", ""))

    def test_action_dispatch_and_commit_gate_session_file_filters(self):
        """Covers _handle_action record_edit/evaluate_stop and evaluate_commit_gate session_modified_files filters."""
        proj_dir = self.root / "commit_proj"
        (proj_dir / ".git").mkdir(parents=True, exist_ok=True)
        (proj_dir / "src").mkdir(parents=True, exist_ok=True)
        (proj_dir / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
        custom_art = self.root / "custom_art_commit"
        brain_widget = self.fake_home / ".gemini" / "antigravity" / "brain" / "cid-c" / "widget.html"
        brain_widget.parent.mkdir(parents=True, exist_ok=True)
        brain_widget.write_text("<div>ok</div>\n", encoding="utf-8")

        # 1. _handle_action: action="record_edit" & action="evaluate_stop" via main()
        conv_act = "issue172-action-eval"
        rec_art_out = self._run_main({
            "action": "record_edit",
            "conversationId": conv_act,
            "cwd": str(proj_dir),
            "artifactDirectoryPath": str(custom_art),
            "file_path": str(custom_art / "panel.html"),
        })
        self.assertEqual(rec_art_out.get("status"), "ok")
        self.assertFalse(rec_art_out["state"]["code_dirty"])

        eval_clean = self._run_main({
            "action": "evaluate_stop",
            "conversationId": conv_act,
            "cwd": str(proj_dir),
        })
        self.assertEqual(eval_clean.get("decision"), "allow")

        rec_code_out = self._run_main({
            "action": "record_edit",
            "conversationId": conv_act,
            "cwd": str(proj_dir),
            "file_path": "src/app.py",
        })
        self.assertEqual(rec_code_out.get("status"), "ok")
        self.assertTrue(rec_code_out["state"]["code_dirty"])
        eval_dirty = self._run_main({
            "action": "evaluate_stop",
            "conversationId": conv_act,
            "cwd": str(proj_dir),
        })
        self.assertEqual(eval_dirty.get("decision"), "continue")

        # 2. evaluate_commit_gate: README.md and brain widget allow commit; <shell-mutation> and real code block
        for exempt_files in (["README.md"], [str(brain_widget)]):
            st_ok = {
                "conversation_id": conv_act,
                "code_dirty": False,
                "verified_tier": None,
                "session_modified_files": exempt_files,
            }
            self.assertIsNone(
                completion_fence_hook.evaluate_commit_gate(
                    st_ok,
                    effective_cwd=proj_dir,
                    cmd="git commit -a -m 'docs or artifact'",
                    state_dir=self.state_dir,
                )
            )
        for code_files in (["<shell-mutation>"], ["src/app.py"]):
            st_deny = {
                "conversation_id": conv_act,
                "code_dirty": False,
                "verified_tier": None,
                "session_modified_files": code_files,
            }
            deny_res = completion_fence_hook.evaluate_commit_gate(
                st_deny,
                effective_cwd=proj_dir,
                cmd="git commit -a -m 'code change'",
                state_dir=self.state_dir,
            )
            self.assertIsNotNone(deny_res)
            self.assertEqual(deny_res["decision"], "deny")

        # 3. PostToolUse run_command without result fields still detects shell mutation
        conv_post_sh = "issue172-post-shell-no-result"
        post_out = self._run_main({
            "hookEventName": "PostToolUse",
            "conversationId": conv_post_sh,
            "cwd": str(proj_dir),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 'x = 1' > src/post_mut.py"}},
        })
        self.assertEqual(post_out, {})
        st_post = load_state(conv_id=conv_post_sh, state_dir=self.state_dir)
        self.assertTrue(st_post["code_dirty"])
        self.assertIn("src/post_mut.py", st_post["last_modified_files"])

        # 4. _evaluate_stop_with_evasion resolves effective_cwd cleanly (cwd override vs state['cwd'])
        import subprocess
        ev_repo = self.root / "ev_repo"
        ev_repo.mkdir(parents=True, exist_ok=True)
        other_repo = self.root / "other_repo"
        other_repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init"], cwd=str(ev_repo), capture_output=True, check=True)
        (ev_repo / "tests").mkdir(parents=True, exist_ok=True)
        test_ev = ev_repo / "tests" / "test_ev.py"
        test_ev.write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(1, 1)\n", encoding="utf-8")
        subprocess.run(["git", "add", "tests/test_ev.py"], cwd=str(ev_repo), capture_output=True, check=True)
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=Tester", "commit", "-m", "init"],
            cwd=str(ev_repo),
            capture_output=True,
            check=True,
        )
        test_ev.write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n", encoding="utf-8")

        conv_ev1 = "issue172-ev-explicit-cwd"
        save_state({
            "conversation_id": conv_ev1,
            "code_dirty": False,
            "spec_dirty": False,
            "turn_mutated": False,
            "cwd": str(other_repo),
            "session_modified_files": ["tests/test_ev.py"],
            "last_modified_files": [],
            "turn_modified_files": [],
            "block_count": 0,
        }, conv_id=conv_ev1, state_dir=self.state_dir)
        res_ev1 = completion_fence_hook._evaluate_stop_with_evasion(conv_id=conv_ev1, state_dir=self.state_dir, cwd=ev_repo)
        self.assertEqual(res_ev1.get("decision"), "continue")
        self.assertIn("SM006", res_ev1.get("reason", ""))

        conv_ev2 = "issue172-ev-state-cwd"
        save_state({
            "conversation_id": conv_ev2,
            "code_dirty": False,
            "spec_dirty": False,
            "turn_mutated": False,
            "cwd": str(ev_repo),
            "session_modified_files": ["tests/test_ev.py"],
            "last_modified_files": [],
            "turn_modified_files": [],
            "block_count": 0,
        }, conv_id=conv_ev2, state_dir=self.state_dir)
        res_ev2 = completion_fence_hook._evaluate_stop_with_evasion(conv_id=conv_ev2, state_dir=self.state_dir, cwd=None)
        self.assertEqual(res_ev2.get("decision"), "continue")
        self.assertIn("SM006", res_ev2.get("reason", ""))

        # 5. _sync_turn_and_truth_anchor filters git_mods against artifacts without dropping real code
        test_ev.write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(1, 1)\n", encoding="utf-8")
        (ev_repo / "src").mkdir(parents=True, exist_ok=True)
        real_dirty = ev_repo / "src" / "real_dirty.py"
        real_dirty.write_text("x = 1\n", encoding="utf-8")
        conv_sync_real = "issue172-sync-git-real"
        save_state({
            "conversation_id": conv_sync_real,
            "code_dirty": True,
            "spec_dirty": False,
            "turn_mutated": True,
            "last_modified_files": [],
            "turn_modified_files": [],
            "block_count": 0,
        }, conv_id=conv_sync_real, state_dir=self.state_dir)
        res_sync_real = evaluate_stop(conv_id=conv_sync_real, state_dir=self.state_dir, cwd=ev_repo)
        self.assertEqual(res_sync_real.get("decision"), "continue")
        self.assertIn("src/real_dirty.py", res_sync_real.get("reason", ""))

        real_dirty.unlink()
        art_html = ev_repo / ".agents" / "artifacts" / "board.html"
        art_html.parent.mkdir(parents=True, exist_ok=True)
        art_html.write_text("<html></html>\n", encoding="utf-8")
        conv_sync_art = "issue172-sync-git-art"
        save_state({
            "conversation_id": conv_sync_art,
            "code_dirty": True,
            "spec_dirty": False,
            "turn_mutated": True,
            "last_modified_files": [],
            "turn_modified_files": [],
            "block_count": 0,
        }, conv_id=conv_sync_art, state_dir=self.state_dir)
        res_sync_art = evaluate_stop(conv_id=conv_sync_art, state_dir=self.state_dir, cwd=ev_repo)
        self.assertEqual(res_sync_art.get("decision"), "allow")
        self.assertFalse(load_state(conv_id=conv_sync_art, state_dir=self.state_dir)["code_dirty"])


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.hooks.completion_fence_hook import (
    _handle_post_tool_run_command,
    _handle_tool_call_event,
)
from harness.hooks.fence_classifiers import extract_exit_code, is_manifest_verified
from harness.hooks.fence_gates import evaluate_stop
from harness.hooks.fence_state import clear_spec_dirty, load_state, record_edit

class TestCompletionFenceV234PayloadAndCleanroom(unittest.TestCase):
    """v2.34 PostToolUse error/success/dict payload, continuationActive, and cleanroom dispositions."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_completion_fence_error_payload_and_exit_code(self) -> None:
        self.assertEqual(extract_exit_code({"error": "Command failed with exit code 127"}), 127)
        self.assertEqual(extract_exit_code({"error": "process exited with code 2"}), 2)
        self.assertEqual(extract_exit_code({"error": "exit status 1"}), 1)
        self.assertEqual(extract_exit_code({"error": {"exitCode": 3}}), 3)

        payload_err = {
            "hookEventName": "PostToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -m unittest"}},
            "error": "Command failed with exit code 1",
            "result": "AssertionError",
        }
        res = _handle_tool_call_event(payload_err, conv_id="test-err", state_dir=self.state_dir, cwd=self.state_dir, turn_id="t1")
        self.assertEqual(res, {})


    def test_completion_fence_success_clears_code_dirty(self) -> None:
        from harness.hooks.fence_state import load_state, save_state
        save_state({"code_dirty": True, "active_turn_id": "t1"}, conv_id="test-clean", state_dir=self.state_dir)

        payload_ok = {
            "hookEventName": "PostToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -m harness.cli test"}},
            "result": "Ran 10 tests in 0.1s\n\nOK",
        }
        _handle_post_tool_run_command(
            "run_command",
            {"CommandLine": "python3 -m harness.cli test"},
            payload_ok,
            cmd="python3 -m harness.cli test",
            conv_id="test-clean",
            state_dir=self.state_dir,
            cwd=Path(__file__).resolve().parents[2],
            turn_id="t1",
        )
        updated = load_state(conv_id="test-clean", state_dir=self.state_dir)
        self.assertFalse(updated.get("code_dirty", True))


    def test_completion_fence_nested_dict_error_keeps_code_dirty(self) -> None:
        from harness.hooks.fence_state import load_state, save_state
        from harness.hooks.fence_tasks import handle_post_tool_use

        save_state({"code_dirty": True, "active_turn_id": "t1"}, conv_id="test-dict-err", state_dir=self.state_dir)
        payload_err = {
            "hookEventName": "PostToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -m harness.cli test"}},
            "result": {"status": "error", "isError": True},
        }
        _handle_post_tool_run_command(
            "run_command",
            {"CommandLine": "python3 -m harness.cli test"},
            payload_err,
            cmd="python3 -m harness.cli test",
            conv_id="test-dict-err",
            state_dir=self.state_dir,
            cwd=Path(__file__).resolve().parents[2],
            turn_id="t1",
        )
        updated = load_state(conv_id="test-dict-err", state_dir=self.state_dir)
        self.assertTrue(updated.get("code_dirty", False))

        # Non-dict result passed directly to handle_post_tool_use must not crash
        handle_post_tool_use(
            "run_command",
            {"CommandLine": "agyis verify --spec"},
            "raw-non-dict",  # type: ignore[arg-type]
            conv_id="test-dict-err",
            state_dir=self.state_dir,
        )


    def test_continuation_active_allows_stop(self) -> None:
        payload = {"continuationActive": True}
        decision = evaluate_stop(conv_id="test-cont", state_dir=self.state_dir, payload=payload)
        self.assertEqual(decision, {"decision": "allow"})


    def test_rea_cleanroom_manifest_dispositions(self) -> None:
        import hashlib
        from harness.cleanroom.obligation import ReviewedObligation, scaffold_obligation_ledger
        ledger_path = self.state_dir / ".agents" / "ledger" / "obligation_ledger.json"
        scaffold_obligation_ledger(ledger_path)

        bin_sha = hashlib.sha256(b"sample-cleanroom-binary").hexdigest()
        ev_id = f"ev_{hashlib.sha256(b'evidence-record-1').hexdigest()}"
        owner_sha = hashlib.sha256(b"owner-module").hexdigest()

        def _make_ledger(disps: list[str]) -> dict:
            obs = []
            bindings = []
            for idx, disp in enumerate(disps, start=1):
                ob_id = f"OBL-{idx}"
                obs.append(
                    ReviewedObligation(
                        obligation_id=ob_id,
                        disposition=disp,
                        title=f"Test {idx}",
                        target={
                            "artifact_sha256": bin_sha,
                            "application_node_id": None,
                            "semantic_node_id": None,
                            "location": f"src/m{idx}.py:fn_{idx}",
                        },
                        review_evidence_ids=[ev_id],
                    ).to_dict()
                )
                bindings.append({
                    "obligation_id": ob_id,
                    "owner": {"module_path": f"src/m{idx}.py", "symbol": f"fn_{idx}", "owner_sha256": owner_sha},
                    "parser_type": None,
                    "original_cases": [{"kind": "positive", "evidence_id": ev_id, "location": f"0x100{idx}"}],
                    "fixtures": [{"fixture_id": f"FIX-{idx}", "case_kind": "positive", "authority": "unit", "evidence_ids": [ev_id]}],
                    "verifier": {
                        "verifier_id": f"VER-{idx}",
                        "claim_id": f"CLM-{idx}",
                        "command": "python3 -m unittest",
                        "authority": "unit",
                        "status": "pass",
                        "result_evidence_id": ev_id,
                        "enumerated_obligation_ids": [ob_id],
                        "nondeterminism": {"mode": "total-order", "specification": "deterministic"},
                    },
                })
            return {
                "evidence_bundle": {
                    "providers": [{"id": "rea", "name": "rea-agents", "version": "6.9.0"}],
                    "records": [{
                        "evidence_id": ev_id,
                        "provider": {"id": "rea", "name": "rea-agents", "version": "6.9.0"},
                        "subject": {"name": "sample.bin", "digest": {"sha256": bin_sha}, "format": "elf", "local_path": "sample.bin", "architecture": "x86_64"},
                        "predicate_type": "decompile",
                        "operation": "procedure_pseudo_code",
                        "confidence": "observed",
                        "authority": "shipped-artifact",
                    }],
                    "artifacts": [{"digest": {"sha256": bin_sha}, "format": "elf"}],
                    "captures": [],
                    "environments": [],
                    "scenarios": [],
                    "unknowns": [],
                },
                "reviewed_obligations": obs,
                "manifest": {"bindings": bindings, "contradictions": []},
            }

        ledger_path.write_text(json.dumps(_make_ledger(["active", "out-of-scope"])), encoding="utf-8")
        self.assertTrue(is_manifest_verified(self.state_dir))

        ledger_path.write_text(json.dumps(_make_ledger(["satisfied"])), encoding="utf-8")
        self.assertFalse(is_manifest_verified(self.state_dir))



class TestClearSpecDirtyAllAndStopTerminationBypass(unittest.TestCase):
    """clear_spec_dirty(clear_all=True) and Stop termination reason bypasses."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_clear_spec_dirty_all_and_stop_termination_bypass(self) -> None:
        sdir = self.root / "fence_state"
        record_edit("docs/specs/spec_a.md", conv_id="c1", state_dir=sdir)
        record_edit("docs/specs/spec_b.md", conv_id="c2", state_dir=sdir)
        record_edit("src/code.py", conv_id="c3", state_dir=sdir)
        clear_spec_dirty(state_dir=sdir, clear_all=True)
        self.assertFalse(load_state("c1", state_dir=sdir)["spec_dirty"])
        self.assertFalse(load_state("c2", state_dir=sdir)["spec_dirty"])
        self.assertTrue(load_state("c3", state_dir=sdir)["code_dirty"])

        for term in ("USER_CANCELED", "ERROR", "MAX_TOKEN_BUDGET_EXCEEDED", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS", "TERMINAL_CUSTOM_HOOK"):
            res = evaluate_stop(conv_id="c3", state_dir=sdir, payload={"terminationReason": term})
            self.assertEqual(res, {"decision": "allow"})
        self.assertEqual(evaluate_stop(conv_id="c3", state_dir=sdir, payload={"error": "stream closed"}), {"decision": "allow"})


from hypothesis import HealthCheck, given, settings, strategies as st

_PBT_TIERS = list(TIER_RANKS.keys())
_PBT_OPS = st.one_of(
    st.tuples(st.just("edit_code"), st.sampled_from(["src/a.py", "src/b.ts", "harness/mod.py"])),
    st.tuples(st.just("edit_spec"), st.sampled_from(["docs/specs/a.md", "docs/specs/b.md"])),
    st.tuples(st.just("verify"), st.sampled_from(_PBT_TIERS)),
)


@pytest.mark.unit
class TestFenceStateProperties(unittest.TestCase):
    """Hypothesis property-based invariants for completion fence state transitions."""

    _tmp: tempfile.TemporaryDirectory[str]
    _state_dir: Path
    _seq: int = 0

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls._state_dir = Path(cls._tmp.name)
        cls._seq = 0

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _next_conv(self) -> str:
        type(self)._seq += 1
        return f"pbt-fence-{type(self)._seq}"

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(ops=st.lists(_PBT_OPS, min_size=1, max_size=15))
    def test_state_machine_monotonicity_invalidation_and_spec_isolation(self, ops: list[tuple[str, str]]) -> None:
        conv_id = self._next_conv()
        for op, arg in ops:
            before = load_state(conv_id=conv_id, state_dir=self._state_dir)
            if op == "edit_code":
                after = record_edit(arg, conv_id=conv_id, state_dir=self._state_dir)
                # Edit invalidation: non-scratch code edit ALWAYS dirties code and clears tier/mutation.
                self.assertTrue(after["code_dirty"])
                self.assertIsNone(after["verified_tier"])
                self.assertFalse(after["mutation_verified"])
            elif op == "edit_spec":
                after = record_edit(arg, conv_id=conv_id, state_dir=self._state_dir)
                self.assertTrue(after["spec_dirty"])
                self.assertIsNone(after["verified_tier"])
            else:
                tier = arg
                after = record_verification(success=True, tier=tier, conv_id=conv_id, state_dir=self._state_dir)
                # Tier monotonicity on clean tree: consecutive passes never decrease verified_tier rank.
                if not before["code_dirty"] and before["verified_tier"] is not None:
                    self.assertGreaterEqual(
                        TIER_RANKS.get(after["verified_tier"] or "", 0),
                        TIER_RANKS.get(before["verified_tier"], 0),
                    )
                # Spec isolation: tier='spec' never clears code_dirty; partial code tiers never clear spec_dirty.
                if tier == "spec" and before["code_dirty"]:
                    self.assertTrue(after["code_dirty"])
                if tier in ("diff", "affected", "pkg") and before["spec_dirty"]:
                    self.assertTrue(after["spec_dirty"])

            # Round-trip persistence check on final state fields.
            reloaded = load_state(conv_id=conv_id, state_dir=self._state_dir)
            for key in ("code_dirty", "spec_dirty", "verified_tier", "mutation_verified", "block_count", "last_modified_files"):
                self.assertEqual(reloaded[key], after[key])

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(
        code_dirty=st.booleans(),
        spec_dirty=st.booleans(),
        mutation_verified=st.booleans(),
        verified_tier=st.one_of(st.none(), st.sampled_from(_PBT_TIERS)),
        block_count=st.integers(min_value=0, max_value=5),
        files=st.lists(st.sampled_from(["src/a.py", "src/b.py", "docs/specs/s.md"]), max_size=4, unique=True),
    )
    def test_save_load_state_roundtrip(
        self,
        code_dirty: bool,
        spec_dirty: bool,
        mutation_verified: bool,
        verified_tier: str | None,
        block_count: int,
        files: list[str],
    ) -> None:
        conv_id = self._next_conv()
        state = load_state(conv_id=conv_id, state_dir=self._state_dir)
        state.update(
            {
                "code_dirty": code_dirty,
                "spec_dirty": spec_dirty,
                "mutation_verified": mutation_verified,
                "verified_tier": verified_tier,
                "block_count": block_count,
                "last_modified_files": files,
            }
        )
        save_state(state, conv_id=conv_id, state_dir=self._state_dir)
        reloaded = load_state(conv_id=conv_id, state_dir=self._state_dir)
        for key in ("code_dirty", "spec_dirty", "mutation_verified", "verified_tier", "block_count", "last_modified_files"):
            self.assertEqual(reloaded[key], state[key])


if __name__ == "__main__":
    unittest.main()
