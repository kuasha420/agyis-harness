#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for harness/hooks/runner.py (ADR-016 / Issue #31)
Verifies fail-open deadlock prevention, lifecycle hook dispatch, and error telemetry.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks import runner


class TestHookRunner(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_psl_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.old_agyis_dir = self.old_psl_dir
        os.environ["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name

    def tearDown(self):
        if self.old_psl_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.old_psl_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)

        if self.old_agyis_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.old_agyis_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_dir.cleanup()

    def test_resolve_hook_module_canonical(self):
        """Verifies canonical hook names resolve to proper module paths."""
        self.assertEqual(runner.resolve_hook_module("anti-drift"), "harness.hooks.anti_drift_hook")
        self.assertEqual(runner.resolve_hook_module("anti-loop"), "harness.hooks.anti_loop_hook")
        self.assertEqual(runner.resolve_hook_module("command-safety"), "harness.hooks.command_safety_hook")
        self.assertEqual(runner.resolve_hook_module("compactor"), "harness.hooks.output_compactor_hook")
        self.assertEqual(runner.resolve_hook_module("verification-fence"), "harness.hooks.completion_fence_hook")

    def test_resolve_hook_module_aliases(self):
        """Verifies aliases and formatting (casing, underscores) normalize properly."""
        self.assertEqual(runner.resolve_hook_module("drift"), "harness.hooks.anti_drift_hook")
        self.assertEqual(runner.resolve_hook_module("ANTI_DRIFT"), "harness.hooks.anti_drift_hook")
        self.assertEqual(runner.resolve_hook_module("loop"), "harness.hooks.anti_loop_hook")
        self.assertEqual(runner.resolve_hook_module("safety"), "harness.hooks.command_safety_hook")
        self.assertEqual(runner.resolve_hook_module("output-compactor"), "harness.hooks.output_compactor_hook")
        self.assertEqual(runner.resolve_hook_module("fence"), "harness.hooks.completion_fence_hook")
        self.assertEqual(runner.resolve_hook_module("stop-fence"), "harness.hooks.completion_fence_hook")
        self.assertEqual(runner.resolve_hook_module("stop"), "harness.hooks.completion_fence_hook")

    def test_resolve_hook_module_unknown(self):
        """Unknown hook names raise ValueError."""
        with self.assertRaises(ValueError) as ctx:
            runner.resolve_hook_module("unrecognized-hook")
        self.assertIn("Unknown hook 'unrecognized-hook'", str(ctx.exception))

    def test_dispatch_command_safety(self):
        """Verifies normal execution of command-safety hook."""
        payload = {
            "conversationId": "test-runner-cs",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "ls -la"},
            },
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.run_hook("command-safety", payload_str=json.dumps(payload))
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_dispatch_anti_loop(self):
        """Verifies normal execution of anti-loop hook."""
        payload = {
            "conversationId": "test-runner-loop-new",
            "toolCall": {
                "name": "view_file",
                "args": {"AbsolutePath": "/workspace/main.py"},
            },
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.run_hook("anti-loop", payload_str=json.dumps(payload))
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_dispatch_compactor(self):
        """Verifies normal execution of compactor hook (PostToolUse contract: {})."""
        payload = {
            "conversationId": "test-runner-compactor",
            "toolOutput": "sample short output",
            "exitCode": 0,
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.run_hook("compactor", payload_str=json.dumps(payload))
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res, {})

    def test_dispatch_verification_fence(self):
        """Verifies normal execution of verification-fence hook."""
        payload = {
            "conversationId": "test-runner-fence",
            "action": "evaluate_stop",
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.run_hook("verification-fence", payload_str=json.dumps(payload))
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
        self.assertFalse(runner.is_post_tool_use_context("hook", json.dumps({"terminationReason": "USER_CANCELED", "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(runner.is_post_tool_use_context("hook", json.dumps({"continuationActive": True, "toolCall": {"name": "x"}, "output": "ok"})))

    def test_dispatch_anti_drift(self):
        """Verifies normal execution of anti-drift hook."""
        payload = {
            "conversationId": "test-runner-drift",
            "action": "check_drift",
            "target_file": "src/app.py",
            "plan_files": ["src/app.py"],
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.run_hook("anti-drift", payload_str=json.dumps(payload))
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_fail_open_on_syntax_error(self):
        """When a hook module raises SyntaxError, runner emits allow and logs diagnostic trace."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with patch("harness.hooks.runner.importlib.import_module", side_effect=SyntaxError("invalid syntax at line 42")):
                code = runner.run_hook("command-safety", payload_str="{}")
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                err_text = mock_err.getvalue()
                self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)
                self.assertIn("SyntaxError", err_text)
                self.assertIn("invalid syntax at line 42", err_text)

    def test_fail_open_on_import_error(self):
        """When a hook module raises ImportError, runner emits allow and exits 0."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with patch("harness.hooks.runner.importlib.import_module", side_effect=ImportError("No module named 'missing_dependency'")):
                code = runner.run_hook("anti-drift", payload_str="{}")
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                err_text = mock_err.getvalue()
                self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)
                self.assertIn("ImportError", err_text)

    def test_fail_open_on_runtime_exception(self):
        """When a hook main() raises RuntimeError, runner emits allow and exits 0."""
        mock_mod = MagicMock()
        mock_mod.main.side_effect = RuntimeError("database or memory buffer corruption")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                code = runner.run_hook("anti-loop", payload_str="{}")
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                err_text = mock_err.getvalue()
                self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)
                self.assertIn("RuntimeError", err_text)

    def test_fail_open_on_missing_main_callable(self):
        """When a hook module lacks a callable main(), runner emits allow and exits 0."""
        mock_mod = MagicMock(spec=[])  # no attributes

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                code = runner.run_hook("verification-fence", payload_str="{}")
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                err_text = mock_err.getvalue()
                self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)
                self.assertIn("AttributeError", err_text)

    def test_fail_open_on_non_zero_system_exit(self):
        """When a hook main() raises SystemExit(1), runner catches it, logs trace, and emits allow."""
        mock_mod = MagicMock()
        mock_mod.main.side_effect = SystemExit(1)

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                code = runner.run_hook("command-safety", payload_str="{}")
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                err_text = mock_err.getvalue()
                self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)

    def test_fail_open_on_unknown_hook(self):
        """When unknown hook name is requested, runner logs error and emits allow without crashing."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = runner.run_hook("nonexistent-hook-xyz")
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            err_text = mock_err.getvalue()
            self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_text)
            self.assertIn("Unknown hook 'nonexistent-hook-xyz'", err_text)

    def test_main_cli_entrypoint_no_args(self):
        """runner.main() without args writes usage and fail-open allow decision."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = runner.main([])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertIn("Usage:", mock_err.getvalue())

    def test_main_cli_entrypoint_valid_arg(self):
        """runner.main(['command-safety']) processes valid stdin payload cleanly."""
        payload = {
            "conversationId": "test-main-cs",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}},
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = runner.main(["command-safety"])
            self.assertEqual(code, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_inprocess_standalone_execution(self):
        """Hermetic in-process execution of runner via runner.main."""
        payload = json.dumps({
            "conversationId": "test-inprocess",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo test"}},
        })
        with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            ret = runner.main(["command-safety"])
            self.assertEqual(ret, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_inprocess_unknown_hook_fail_open(self):
        """In-process execution with invalid hook returns 0 and outputs fail-open allow JSON."""
        with patch("sys.stdin", io.StringIO("")), patch("sys.stdout", new_callable=io.StringIO) as mock_out, patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            ret = runner.main(["invalid-hook-name"])
            self.assertEqual(ret, 0)
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", mock_err.getvalue())

    @pytest.mark.integration
    def test_subprocess_smoke_entrypoint(self):
        """Validates real subprocess invocation (python3 -m harness.hooks.runner <hook>)."""
        payload = json.dumps({
            "conversationId": "test-subprocess-smoke",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo test"}},
        })
        sub_env = dict(
            os.environ,
            AGYIS_HARNESS_STATE_DIR=self.temp_dir.name,
        )
        # 1. Valid hook execution
        proc = subprocess.run(
            [sys.executable, "-m", "harness.hooks.runner", "command-safety"],
            input=payload,
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parents[2]),
            env=sub_env,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["decision"], "allow")

        # 2. Unknown hook fail-open execution
        proc_unknown = subprocess.run(
            [sys.executable, "-m", "harness.hooks.runner", "invalid-hook-name"],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parents[2]),
            env=sub_env,
            timeout=5,
        )
        self.assertEqual(proc_unknown.returncode, 0)
        res_unknown = json.loads(proc_unknown.stdout.strip())
        self.assertEqual(res_unknown["decision"], "allow")
        # 3. Fail-open PostToolUse compactor execution emits {}
        proc_compactor = subprocess.run(
            [sys.executable, "-m", "harness.hooks.runner", "compactor"],
            input="INVALID_JSON",
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parents[2]),
            env=sub_env,
            timeout=5,
        )
        self.assertEqual(proc_compactor.returncode, 0)
        res_compactor = json.loads(proc_compactor.stdout.strip())
        self.assertEqual(res_compactor, {}, f"Subprocess fail-open compactor must emit {{}}, got: {res_compactor}")

    # --- PostToolUse Contract & Fail-Open Protection in Hook Runner ---

    def test_fail_open_post_tool_use_compactor_emits_empty_dict(self):
        """
        When compactor hook raises SyntaxError/ImportError/RuntimeError, runner MUST
        emit fail-open JSON {} (NOT {"decision": "allow"}), preventing protojson unmarshal errors.
        """
        for exc in (
            SyntaxError("syntax error in compactor"),
            ImportError("missing module in compactor"),
            RuntimeError("compactor buffer overflow"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    with patch("harness.hooks.runner.importlib.import_module", side_effect=exc):
                        code = runner.run_hook("compactor", payload_str="{}")
                        self.assertEqual(code, 0)
                        res = json.loads(mock_out.getvalue().strip())
                        self.assertEqual(
                            res,
                            {},
                            f"Fail-open compactor must emit {{}}, got: {res}",
                        )
                        self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", mock_err.getvalue())

    def test_fail_open_post_tool_use_verification_fence_emits_empty_dict(self):
        """
        When verification-fence hook crashes during a PostToolUse event,
        runner MUST emit fail-open JSON {} (NOT {"decision": "allow"}).
        """
        post_payloads = [
            json.dumps({"hookEvent": "PostToolUse", "toolCall": {"name": "run_command"}}),
            json.dumps({"toolCall": {"name": "run_command"}, "toolResponse": {"exitCode": 0}}),
            json.dumps({"toolCall": {"name": "run_command"}, "exitCode": 0}),
        ]

        for payload_str in post_payloads:
            with self.subTest(payload=payload_str):
                mock_mod = MagicMock()
                mock_mod.main.side_effect = RuntimeError("fence crashed in PostToolUse")

                with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                        code = runner.run_hook("verification-fence", payload_str=payload_str)
                        self.assertEqual(code, 0)
                        res = json.loads(mock_out.getvalue().strip())
                        self.assertEqual(
                            res,
                            {},
                            f"Fail-open PostToolUse verification-fence must emit {{}}, got: {res}",
                        )

    def test_fail_open_pre_tool_use_retains_allow_decision(self):
        """
        Contrasts with PostToolUse: When a PreToolUse hook crashes,
        runner MUST emit fail-open {"decision": "allow"}.
        """
        pre_payload = json.dumps({
            "hookEvent": "PreToolUse",
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "test.py"}},
        })
        mock_mod = MagicMock()
        mock_mod.main.side_effect = RuntimeError("pre-tool hook crash")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO):
            with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                code = runner.run_hook("command-safety", payload_str=pre_payload)
                self.assertEqual(code, 0)
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res, {"decision": "allow"})

    # --- PreInvocation Contract & Fail-Open Protection in Hook Runner (Issue #82) ---

    def test_fail_open_pre_invocation_emits_inject_steps(self):
        """
        Issue #82 / AC1 & AC3: When a PreInvocation hook crashes (SyntaxError, ImportError, RuntimeError),
        runner MUST emit fail-open JSON {"injectSteps": []} (NOT {"decision": "allow"}),
        preventing language server protojson unmarshal errors.
        """
        for exc in (
            SyntaxError("syntax error in pre_invocation"),
            ImportError("missing module in pre_invocation"),
            RuntimeError("pre_invocation runtime crash"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    with patch("harness.hooks.runner.importlib.import_module", side_effect=exc):
                        code = runner.run_hook("pre-invocation", payload_str="{}")
                        self.assertEqual(code, 0)
                        res = json.loads(mock_out.getvalue().strip())
                        self.assertEqual(
                            res,
                            {"injectSteps": []},
                            f"Fail-open PreInvocation must emit {{'injectSteps': []}}, got: {res}",
                        )
                        self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", mock_err.getvalue())

    def test_fail_open_pre_invocation_from_payload_emits_inject_steps(self):
        """
        Issue #82: When hook_name is generic but payload indicates PreInvocation event,
        runner MUST emit {"injectSteps": []} on crash.
        """
        payloads = [
            json.dumps({"hookEvent": "PreInvocation"}),
            json.dumps({"event": "pre-invocation"}),
            json.dumps({"invocationNum": 42}),
        ]
        for payload_str in payloads:
            with self.subTest(payload=payload_str):
                mock_mod = MagicMock()
                mock_mod.main.side_effect = RuntimeError("hook crashed")

                with patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO):
                    with patch("harness.hooks.runner.importlib.import_module", return_value=mock_mod):
                        code = runner.run_hook("token-proximity", payload_str=payload_str)
                        self.assertEqual(code, 0)
                        res = json.loads(mock_out.getvalue().strip())
                        self.assertEqual(
                            res,
                            {"injectSteps": []},
                            f"Fail-open PreInvocation payload must emit {{'injectSteps': []}}, got: {res}",
                        )

    @pytest.mark.integration
    def test_subprocess_smoke_pre_invocation_fail_open(self):
        """
        Issue #82: Real subprocess execution of runner with 'pre-invocation'
        outputs {"injectSteps": []} with exit code 0.
        """
        sub_env = dict(os.environ)
        sub_env["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name
        proc = subprocess.run(
            [sys.executable, "-m", "harness.hooks.runner", "pre-invocation"],
            input="{}",
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parents[2]),
            env=sub_env,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res, {"injectSteps": []})


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import time
from unittest import mock
from harness.hooks import pre_invocation_hook
from harness.hooks.completion_fence_hook import _is_pre_tool_denied_by_guards
from harness.hooks.fence_gates import _has_dispatched_subagents
from harness.hooks.pre_invocation_hook import main as pre_invocation_main
from harness.hooks.runner import is_post_tool_use_context, is_pre_invocation_context, run_hook
from harness.utils import state as state_utils
from harness.utils.state import load_history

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


class TestRunnerFenceAndStateBranding(unittest.TestCase):
    """Unified [AGYIS] fence, pre-invocation, runner, and state prefixes."""

    def test_fence_preinvocation_runner_and_state_prefixes(self) -> None:
        err_fence = io.StringIO()
        with patch("sys.stderr", err_fence), patch("harness.hooks.anti_drift_hook.check_plan_mode_lock", side_effect=RuntimeError("boom")):
            _is_pre_tool_denied_by_guards("edit_file", {}, {}, None)
        self.assertIn("[AGYIS FENCE] Warning:", err_fence.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            tw = Path(tmp) / ".agents" / "teamwork"
            tw.mkdir(parents=True, exist_ok=True)
            err_tw = io.StringIO()
            with patch("sys.stderr", err_tw), patch("pathlib.Path.iterdir", side_effect=OSError("perm")):
                _has_dispatched_subagents(tmp, None)
            self.assertIn("[AGYIS FENCE] Warning:", err_tw.getvalue())

            hist = Path(tmp) / "history_bad_hist.json"
            hist.write_text("{invalid", encoding="utf-8")
            err_state = io.StringIO()
            with patch("sys.stderr", err_state):
                self.assertEqual(load_history("bad_hist", target_dir=Path(tmp)), [])
            self.assertIn("[AGYIS STATE] Warning:", err_state.getvalue())

        err_pre = io.StringIO()
        out_pre = io.StringIO()
        with patch("harness.hooks.pre_invocation_hook.evaluate_pre_invocation", side_effect=RuntimeError("boom")), \
             patch("sys.stdin", io.StringIO("{}")), \
             patch("sys.stdout", out_pre), \
             patch("sys.stderr", err_pre):
            self.assertEqual(pre_invocation_main([]), 0)
        self.assertIn("[AGYIS PRE-INVOCATION HOOK] Error:", err_pre.getvalue())

        err_run = io.StringIO()
        out_run = io.StringIO()
        with patch("sys.stdout", out_run), patch("sys.stderr", err_run):
            rc = run_hook("nonexistent-hook-xyz", payload_str="{}")
        self.assertEqual(rc, 0)
        self.assertIn("[AGYIS FAIL-OPEN HOOK RUNNER]", err_run.getvalue())



class TestRunnerHookEventNameRecognition(unittest.TestCase):
    """Runner hookEventName recognition for PreInvocation and PostToolUse."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_runner_hook_event_name_recognition(self) -> None:
        self.assertTrue(is_pre_invocation_context("pre-invocation", json.dumps({"hookEventName": "PreInvocation"})))
        self.assertTrue(is_post_tool_use_context("verification-fence", json.dumps({"hookEventName": "PostToolUse"})))
        self.assertFalse(is_post_tool_use_context("verification-fence", json.dumps({"hookEventName": "PreToolUse"})))



class TestRunnerAndUserMarkdownBadges(unittest.TestCase):
    """Tests Stop termination keys and high-signal metadata.user_markdown badges."""

    def test_runner_stop_termination_and_continuation_keys(self) -> None:
        from harness.hooks.runner import is_post_tool_use_context

        self.assertFalse(is_post_tool_use_context("stop-fence", json.dumps({"terminationReason": "completed"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"terminationReason": "USER_CANCELED", "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"termination_reason": "completed", "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"continuationActive": True, "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"continuation_active": True, "toolCall": {"name": "x"}, "output": "ok"})))


    def test_high_signal_user_markdown_badges(self) -> None:
        from harness.hooks.compaction_advisory import evaluate_red_zone_advisory, evaluate_safety_retry_advisory
        from harness.hooks.pre_invocation_steps import _build_pinning_and_reanchor_steps, _maybe_emit_horizon_advisory
        from harness.hooks.session_start_hook import evaluate_session_start
        from harness.trajectory import get_scaled_step_horizon

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # 1. Horizon badge vs routine step 20 (zero periodic cadence re-anchors)
            horizon_256k = get_scaled_step_horizon(256_000)
            steps_h: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps_h,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=horizon_256k,
                state_dir=None,
            )
            self.assertIn("user_markdown", steps_h[0]["systemMessage"].get("metadata", {}))

            steps_c: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps_c,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=20,
                state_dir=None,
            )
            self.assertEqual(steps_c, [])

            # 2. Post-compaction badge vs Turn-0 persona prompt
            pc_steps, _, _ = _build_pinning_and_reanchor_steps(
                role="deep_execution",
                conv_id="cid-pc",
                cp_idx=1,
                cp_rel=".agents/artifacts/checkpoints/cid-pc.md",
                max_ctx=256_000,
                has_explicit_step=True,
                step_count=0,
                is_post_compaction=True,
                is_fallback=False,
                defer_fallback_step0=False,
                state_dir=ws / "state",
                alert_file=None,
                existing_alert={},
                workspace_dir=ws,
            )
            self.assertIn("user_markdown", pc_steps[0]["systemMessage"].get("metadata", {}))

            t0_steps, _, _ = _build_pinning_and_reanchor_steps(
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                cp_rel="",
                max_ctx=256_000,
                has_explicit_step=True,
                step_count=0,
                is_post_compaction=False,
                is_fallback=False,
                defer_fallback_step0=False,
                state_dir=None,
                alert_file=None,
                existing_alert={},
                workspace_dir=ws,
            )
            self.assertNotIn("user_markdown", t0_steps[0]["systemMessage"].get("metadata", {}))

            # 3. Red-Zone & safety retry badges (512k & 0 max_ctx edge)
            rz = evaluate_red_zone_advisory(
                conv_id="cid-rz",
                cp_idx=0,
                role="deep_execution",
                tokens=470_000,
                eff_thresh=460_000,
                max_ctx=512_000,
                cp_rel=".agents/artifacts/checkpoints/cid-rz.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=10,
                state_dir=ws / "state",
                alert_file=ws / "state" / "alert.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            rz_md = rz[0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("/ 512,000", rz_md)
            self.assertIn("92%", rz_md)

            rz_zero = evaluate_red_zone_advisory(
                conv_id="cid-rz-zero",
                cp_idx=0,
                role="deep_execution",
                tokens=100,
                eff_thresh=100,
                max_ctx=0,
                cp_rel=".agents/artifacts/checkpoints/cid-rz-zero.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=1,
                state_dir=ws / "state",
                alert_file=ws / "state" / "alert_zero.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            self.assertIn("0%", rz_zero[0]["systemMessage"]["metadata"]["user_markdown"])

            t_dir = ws / "brain" / ".system_generated" / "logs"
            t_dir.mkdir(parents=True)
            (t_dir / "transcript.jsonl").write_text("{}\n", encoding="utf-8")
            with patch(
                "harness.hooks.compaction_advisory.inspect_safety_retry_tail",
                return_value={
                    "safety_warning": True,
                    "safety_retry_streak": 2,
                    "last_error_step_index": 6,
                    "safety_retries_remaining": 3,
                },
            ):
                sr = evaluate_safety_retry_advisory(conv_id="cid-sr", brain_path=ws / "brain", state_dir=ws / "state")
            self.assertIn("user_markdown", sr[0]["systemMessage"].get("metadata", {}))

            # 4. Pause gate session-start banner (explicit workspace & None fallback)
            from harness.hooks.session_start_hook import _build_pause_gate_session_step

            self.assertIsNone(_build_pause_gate_session_step([], None))
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
            self.assertIsNotNone(_build_pause_gate_session_step([], ws))
            ss_res = evaluate_session_start({"hookEventName": "SessionStart", "workspace": str(ws)}, workspace_dir=ws)
            self.assertTrue(any("Pause Gate Active" in (s.get("systemMessage", {}).get("metadata", {}).get("user_markdown") or "") for s in ss_res["injectSteps"]))


    def test_ui_only_update_notice_emits_empty_system_message_while_steering_keeps_text(self) -> None:
        from harness.hooks.compaction_advisory import evaluate_red_zone_advisory
        from harness.hooks.pre_invocation_steps import _maybe_emit_horizon_advisory
        from harness.hooks.session_start_hook import _build_update_notice_step

        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            fake_notice = {
                "update_available": True,
                "installed_version": "2.0.0-rc4",
                "latest_version": "2.0.0",
                "channel": "rc",
            }
            with patch("harness.delivery.upgrade_notifier.is_update_check_disabled", return_value=False), \
                 patch("harness.delivery.upgrade_notifier.read_cached_update_notice", return_value=fake_notice):
                step = _build_update_notice_step("cid-ui-only", state_dir)

            self.assertIsNotNone(step)
            assert step is not None
            self.assertEqual(step["systemMessage"]["systemMessage"], "")
            self.assertIn("Agyis Update Available", step["systemMessage"]["metadata"]["user_markdown"])

            # Steering nudges retain non-empty model-facing systemMessage alongside user_markdown
            horizon_steps: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=horizon_steps,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=80,
                state_dir=None,
            )
            self.assertTrue(horizon_steps[0]["systemMessage"]["systemMessage"].strip())
            self.assertTrue(horizon_steps[0]["systemMessage"]["metadata"]["user_markdown"].strip())

            rz = evaluate_red_zone_advisory(
                conv_id="cid-steer-rz",
                cp_idx=0,
                role="deep_execution",
                tokens=235_000,
                eff_thresh=230_000,
                max_ctx=256_000,
                cp_rel=".agents/artifacts/checkpoints/cid-steer-rz.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=10,
                state_dir=state_dir,
                alert_file=state_dir / "alert.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            self.assertTrue(rz[0]["systemMessage"]["systemMessage"].strip())
            self.assertTrue(rz[0]["systemMessage"]["metadata"]["user_markdown"].strip())



class TestPluginDataStatePrecedence(unittest.TestCase):

    def test_state_dir_env_precedence_and_uid_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agyis_dir = root / "agyis_state"
            psl_dir = root / "psl_state"
            plugin_dir = root / "plugin_data"

            with mock.patch.dict(os.environ, {
                "AGYIS_HARNESS_STATE_DIR": str(agyis_dir),
                "PSL_HARNESS_STATE_DIR": str(psl_dir),
                "PLUGIN_DATA": str(plugin_dir),
            }, clear=True):
                self.assertEqual(state_utils.get_state_dir(), agyis_dir)

            with mock.patch.dict(os.environ, {
                "PSL_HARNESS_STATE_DIR": str(psl_dir),
                "PLUGIN_DATA": str(plugin_dir),
            }, clear=True):
                self.assertEqual(state_utils.get_state_dir(), plugin_dir / "state")

            with mock.patch.dict(os.environ, {"PLUGIN_DATA": str(plugin_dir)}, clear=True):
                resolved = state_utils.get_state_dir()
                self.assertEqual(resolved, plugin_dir / "state")
                self.assertTrue(resolved.is_dir())
                self.assertEqual(state_utils.get_state_dir("custom"), plugin_dir / "custom")

            with mock.patch.dict(os.environ, {}, clear=True):
                uid = os.getuid() if hasattr(os, "getuid") else 0
                expected = Path(tempfile.gettempdir()) / f"agyis_harness_state_{uid}" if os.name == "nt" else Path(f"/tmp/agyis_harness_state_{uid}")
                self.assertEqual(state_utils.get_state_dir(), expected)



class TestSessionStartBatonAndUserMarkdown(unittest.TestCase):
    """SessionStart inbound baton consumption and freshness/workspace matching."""

    def test_session_start_consumes_inbound_cid_baton_once_with_user_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "repo"
            ws.mkdir()
            state_dir = root / "state"
            state_dir.mkdir()
            xt_dir = ws / ".agents" / "artifacts" / "crosstalk"
            xt_dir.mkdir(parents=True)

            cid = "cid-target-001"
            baton_path = xt_dir / f"inbound_{cid}.json"
            baton_path.write_text(json.dumps({
                "baton_id": "baton-1",
                "from_cid": "cid-origin-999",
                "from_title": "Root Director",
                "from_project": "alpha-core",
                "to_project": "agyis-harness",
                "hop": 1,
                "max_hops": 2,
                "role_hint": "reviewer",
                "redacted": True,
                "checkpoint_path": ".agents/artifacts/checkpoints/cid-origin-999.md",
                "intent": "Verify Track C hook schema compliance.",
            }), encoding="utf-8")

            payload = {
                "hookEventName": "SessionStart",
                "conversationId": cid,
                "workspacePaths": [str(ws)],
            }
            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                out1 = pre_invocation_hook.evaluate_pre_invocation(json.dumps(payload), workspace_dir=ws)
                out2 = pre_invocation_hook.evaluate_pre_invocation(json.dumps(payload), workspace_dir=ws)

            self.assertEqual(len(out1["injectSteps"]), 1)
            step = out1["injectSteps"][0]
            sys_obj = step["systemMessage"]
            user_md = sys_obj["metadata"]["user_markdown"]
            self.assertIn("[Root Director](conversation://cid-origin-999)", user_md)
            self.assertIn("Hop `1/2`", user_md)
            self.assertIn("Redacted OK", user_md)
            self.assertIn("[Checkpoint](file://", user_md)
            self.assertIn("[AGYIS CROSSTALK SESSION BOOT]", sys_obj["systemMessage"])
            self.assertIn("Role Hint: reviewer", sys_obj["systemMessage"])

            stored = json.loads(baton_path.read_text(encoding="utf-8"))
            self.assertTrue(stored.get("consumed"))
            self.assertEqual(stored.get("consumed_by"), cid)
            self.assertEqual(out2, {"injectSteps": []})


    def test_inbound_latest_matches_fresh_workspace_and_skips_stale_or_foreign(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_a = root / "ws_a"
            ws_b = root / "ws_b"
            ws_c = root / "ws_c"
            state_dir = root / "state"
            (ws_a / ".agents" / "artifacts" / "crosstalk").mkdir(parents=True)
            (ws_b / ".agents" / "artifacts" / "crosstalk").mkdir(parents=True)
            (ws_c / ".agents" / "artifacts" / "crosstalk").mkdir(parents=True)
            state_dir.mkdir()

            latest_a = ws_a / ".agents" / "artifacts" / "crosstalk" / "inbound_latest.json"
            latest_a.write_text(json.dumps({
                "baton_id": "latest-1",
                "from_cid": "cid-origin-a",
                "target_workspace": str(ws_a),
                "created_at": time.time(),
                "role_hint": "auditor",
                "hop": 1,
                "max_hops": 2,
            }), encoding="utf-8")

            stale_b = ws_b / ".agents" / "artifacts" / "crosstalk" / "inbound_latest.json"
            stale_b.write_text(json.dumps({
                "baton_id": "stale-1",
                "from_cid": "cid-origin-b",
                "target_workspace": str(ws_b),
                "created_at": time.time() - 7200,
                "hop": 1,
                "max_hops": 2,
            }), encoding="utf-8")

            mismatch_c = ws_c / ".agents" / "artifacts" / "crosstalk" / "inbound_latest.json"
            mismatch_c.write_text(json.dumps({
                "baton_id": "mismatch-1",
                "from_cid": "cid-origin-c",
                "target_workspace": str(root / "other_project"),
                "created_at": time.time(),
                "hop": 1,
                "max_hops": 2,
            }), encoding="utf-8")

            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                stale_res = pre_invocation_hook.evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "cid-2"},
                    workspace_dir=ws_b,
                )
                self.assertEqual(stale_res, {"injectSteps": []})

                mismatch_res = pre_invocation_hook.evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "cid-2", "workspacePaths": [str(ws_c)]},
                )
                self.assertEqual(mismatch_res, {"injectSteps": []})

                matched = pre_invocation_hook.evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "cid-2", "workspacePaths": [str(ws_a)]},
                    workspace_dir=ws_a,
                )
                self.assertEqual(len(matched["injectSteps"]), 1)
                self.assertIn("user_markdown", matched["injectSteps"][0]["systemMessage"]["metadata"])



class TestSessionStartTitleSanitization(unittest.TestCase):
    """SessionStart sanitizes brackets/newlines in origin title and rejects invalid CIDs."""

    def test_session_start_sanitizes_origin_title_brackets_and_invalid_cid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "repo"
            state_dir = root / "state"
            xt_dir = ws / ".agents" / "artifacts" / "crosstalk"
            xt_dir.mkdir(parents=True)
            state_dir.mkdir()

            # Valid CID with nested [v1] brackets & newline inside origin title
            cid_ok = "cid-target-ok"
            (xt_dir / f"inbound_{cid_ok}.json").write_text(json.dumps({
                "baton_id": "b-ok",
                "from_cid": "cid-origin-ok",
                "from_title": "Release [v1]\nVerify",
                "to_project": "agyis-harness",
            }), encoding="utf-8")

            # Invalid CID must fall back cleanly without malformed conversation:// link
            cid_bad = "cid-target-bad"
            (xt_dir / f"inbound_{cid_bad}.json").write_text(json.dumps({
                "baton_id": "b-bad",
                "from_cid": "../bad cid?x=1",
                "from_title": "Unsafe [v2]\nOrigin",
                "to_project": "agyis-harness",
            }), encoding="utf-8")

            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                res_ok = pre_invocation_hook.evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": cid_ok, "workspacePaths": [str(ws)]},
                    workspace_dir=ws,
                )
                res_bad = pre_invocation_hook.evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": cid_bad, "workspacePaths": [str(ws)]},
                    workspace_dir=ws,
                )

            umd_ok = res_ok["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("[Release (v1) Verify](conversation://cid-origin-ok)", umd_ok)
            self.assertNotIn("[Release [v1]", umd_ok)

            umd_bad = res_bad["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("Unsafe (v2) Origin", umd_bad)
            self.assertNotIn("conversation://", umd_bad)


if __name__ == "__main__":
    unittest.main()
