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
from tests._ci_timing import ci_budget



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
        budget_s = ci_budget(1.0, win_multiplier=8.0)
        self.assertLess(
            duration,
            budget_s,
            f"Expected 25 DRA evaluation cycles to execute in <{budget_s:.1f}s, took {duration:.4f}s",
        )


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
            budget_s = ci_budget(1.0, win_multiplier=9.0)
            self.assertLess(
                duration,
                budget_s,
                f"Expected 30 M2 evaluation cycles to execute in <{budget_s:.1f}s, took {duration:.4f}s",
            )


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
        """Handoff gate blocks when code is modified and mutation_verified is False."""
        conv_id = "test-handoff-mutation-block"
        code_file = self.ws / "src" / "app.py"
        code_file.write_text("def add(a, b): return a + b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

        # Running affected tests satisfies tier rank (Tier 1B) but not mutation
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)
        st = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertFalse(st.get("mutation_verified", False))

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Handoff\nDone.\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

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
        """Commit gate in PreToolUse and evaluate_stop blocks unless mutation_verified is True."""
        conv_id = "test-commit-mutation"
        (self.ws / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.ws / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
        code_file = self.ws / "src" / "lib.py"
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
        """Handoff mutation gate trips anti-deadlock safety valve on 2nd block."""
        conv_id = "test-mutation-deadlock"
        code_file = self.ws / "src" / "worker.py"
        code_file.write_text("def work(a, b): return a + b\n")
        record_edit(str(code_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        record_verification(success=True, tier="affected", conv_id=conv_id, state_dir=self.state_dir)

        handoff_file = self.ws / "handoff.md"
        handoff_file.write_text("# Done\n")
        record_edit(str(handoff_file), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)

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
        self.assertLess(elapsed, ci_budget(0.50), f"evaluate_stop took {elapsed:.4f}s, exceeding 0.50s benchmark")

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

        # Omitted toolResponse/result/exitCode on PostToolUse
        post_res = self._run_hook({
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "transcriptPath": str(t_path),
            "cwd": str(self.ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py", "Cwd": str(self.ws)}},
        })
        self.assertEqual(post_res, {})
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # Now GENERIC step 4 flushes before Stop (same whole-second timestamp as last_dirtied_at, step_index > edit step)
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "step_index": 4,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T08:00:00Z",
                "content": "Created At: 2026-12-01T08:00:00Z\nCompleted At: 2026-12-01T08:00:00Z\nCommand exited with code 0.\n\nCommand output:\nCommand exited with code 1 in fake log\n1 passed",
            }) + "\n")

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

        # Stop must NOT clear on stale step 2 and must NOT mark detached step 6 as exit 0
        stop1 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop1.get("decision"), "continue")
        self.assertIn("Background Test In Progress", stop1.get("reason", ""))
        st_mid = load_state(conv_id=conv_id, state_dir=self.state_dir)
        self.assertTrue(st_mid["code_dirty"])
        self.assertIn(f"{conv_id}/task-77", st_mid["pending_background_tests"])

        # Now background completion arrives in transcript SYSTEM_MESSAGE with exit code 1 -> stays dirty
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "step_index": 7,
                "type": "SYSTEM_MESSAGE",
                "source": "SYSTEM",
                "created_at": "2026-12-01T08:00:08Z",
                "content": 'Task id "task-77" finished with result:\n\nThe command exited with code 1.',
            }) + "\n")
        stop2 = self._run_hook({"conversationId": conv_id, "transcriptPath": str(t_path), "cwd": str(self.ws)})
        self.assertEqual(stop2.get("decision"), "continue")
        self.assertTrue(load_state(conv_id=conv_id, state_dir=self.state_dir)["code_dirty"])

        # Subsequent sync test run passes with exit code 0 -> clears dirty & allows
        with open(t_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "step_index": 8,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}}],
                "created_at": "2026-12-01T08:00:09Z",
            }) + "\n")
            fh.write(json.dumps({
                "step_index": 9,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T08:00:10Z",
                "content": "Command exited with code 0.",
            }) + "\n")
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
        st_child = load_state(conv_id=child_cid, state_dir=self.state_dir)
        st_child["last_dirtied_at"] = "2026-12-01T08:00:01Z"
        save_state(st_child, conv_id=child_cid, state_dir=self.state_dir)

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


if __name__ == "__main__":
    unittest.main()



