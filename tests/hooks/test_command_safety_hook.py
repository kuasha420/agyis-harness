#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit Tests for command_safety_hook (Phase 1 Remediation: PSL-SPEC-2026-DRA-001).

Validates:
1. Double quotes in commands and f-strings are preserved without corruption or stripping.
2. Grep commands do not receive automatic `|| [ $? -eq 1 ]` tail rewrite.
3. PreToolUse hook JSON interface execution via main().
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks.command_safety_hook import (
    main as safety_main,
    sanitize_command,
    should_sanitize_grep_or_diff,
)


_PLAT_PATCHER = None


def setUpModule():
    global _PLAT_PATCHER
    _PLAT_PATCHER = patch("harness.hooks.command_safety_hook.sys.platform", "linux")
    _PLAT_PATCHER.start()


def tearDownModule():
    global _PLAT_PATCHER
    if _PLAT_PATCHER is not None:
        _PLAT_PATCHER.stop()
        _PLAT_PATCHER = None


class TestCommandSafetyHookPhase1(unittest.TestCase):
    """Targeted verification for Phase 1 command safety hook fixes."""

    def test_double_quotes_and_fstrings_preserved_without_corruption(self):
        """Asserts bash commands containing double quotes inside expressions pass without syntax corruption."""
        commands = [
            'python3 -c "print(\'hello\')"',
            'python3 -c "import sys; print(f\\\"{sys.version}\\\")"',
            'python3 -c "data = {\'key\': \'val\'}; print(f\\\"{data.get(\'key\')}\\\")"',
            'python3 -c "msg = \\\"hello world\\\"; print(msg)"',
            'python3 -c "import os; print(f\\\"{os.environ.get(\'HOME\')}\\\")"',
        ]
        for cmd in commands:
            decision, mod_cmd, reason = sanitize_command(cmd)
            self.assertEqual(decision, "allow")
            effective_cmd = mod_cmd if mod_cmd is not None else cmd
            # Command must contain the exact payload without stripped or altered quotes
            self.assertIn(cmd, effective_cmd)
            # Ensure no backslash-quote stripping caused corruption
            self.assertNotIn('\\"', effective_cmd.replace(cmd, ""))

    def test_grep_commands_get_exit1_sanitization(self):
        """Asserts that standalone local grep/rg/diff pipelines receive || [ $? -eq 1 ] exit-1 sanitization."""
        grep_commands = [
            ("grep -rn 'needle' src/", "grep -rn 'needle' src/ || [ $? -eq 1 ]"),
            ("grep 'TODO' README.md", "grep 'TODO' README.md || [ $? -eq 1 ]"),
            ("git diff | grep 'class '", "PAGER=cat git diff | grep 'class ' || [ $? -eq 1 ]"),
            ("cat output.log | grep -E 'ERROR|WARN'", "cat output.log | grep -E 'ERROR|WARN' || [ $? -eq 1 ]"),
            ("diff file1.txt file2.txt", "diff file1.txt file2.txt || [ $? -eq 1 ]"),
            ("rg 'needle' src/", "rg 'needle' src/ || [ $? -eq 1 ]"),
        ]
        for cmd, expected in grep_commands:
            decision, mod_cmd, reason = sanitize_command(cmd)
            self.assertEqual(decision, "allow")
            self.assertEqual(mod_cmd, expected)
            self.assertIn("Exit Code 1", reason or "")

        for already_guarded in (
            "grep -rn 'needle' src/ || [ $? -eq 1 ]",
            "grep 'foo' file || true",
            "if grep -q 'foo' file; then echo yes; fi",
        ):
            decision, mod_cmd, _ = sanitize_command(already_guarded)
            self.assertEqual(decision, "allow")
            self.assertIsNone(mod_cmd)

    def test_hook_main_json_preserves_quotes_and_sanitizes_grep(self):
        """Asserts end-to-end stdin/stdout hook main() contract."""
        # 1. Local grep command gets benign Exit Code 1 sanitization overwrite
        payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "grep -rn 'foo' ."},
            }
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            safety_main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertNotIn("reason", res)
            self.assertEqual(res["overwrite"]["CommandLine"], "grep -rn 'foo' . || [ $? -eq 1 ]")
            self.assertIn("Exit Code 1", mock_err.getvalue())

        # 2. Already-guarded grep does not emit overwrite
        guarded_payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "grep -rn 'foo' . || [ $? -eq 1 ]"},
            }
        }
        with patch("sys.stdin", io.StringIO(json.dumps(guarded_payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            safety_main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertNotIn("overwrite", res)

        # 3. Python inline script with double quotes should preserve quotes
        py_payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": 'python3 -c "print(\'hello\')"' },
            }
        }
        with patch("sys.stdin", io.StringIO(json.dumps(py_payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            safety_main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            if "overwrite" in res:
                overwritten_cmd = res["overwrite"]["CommandLine"]
                self.assertIn('python3 -c "print(\'hello\')"', overwritten_cmd)


class TestCommandSafetyReaHarmonization(unittest.TestCase):
    """Hermetic unit tests validating REA toolchain & disassembler batch harmonization (Milestone 4)."""

    def test_user_toolchains_includes_rea(self):
        """USER_TOOLCHAINS includes rea."""
        from harness.hooks.command_safety_hook import USER_TOOLCHAINS
        self.assertIn("rea", USER_TOOLCHAINS)

    def test_rea_path_shim_injection(self):
        """rea commands receive user path shims unless already first on PATH."""
        import os
        from harness.hooks.command_safety_hook import inject_path_shims
        with patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=["/home/user/.npm-global/bin", "/home/user/.local/bin"]):
            with patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=False):
                mod, changed = inject_path_shims("rea verify-reconstruction")
                self.assertTrue(changed)
                self.assertIn('export PATH="/home/user/.npm-global/bin:/home/user/.local/bin:$PATH"; rea verify-reconstruction', mod)
            with patch.dict(os.environ, {"PATH": "/home/user/.npm-global/bin:/home/user/.local/bin:/usr/bin"}, clear=False), \
                 patch("harness.hooks.command_safety_hook.os.pathsep", ":"):
                mod2, changed2 = inject_path_shims("rea --version")
                self.assertFalse(changed2)
                self.assertEqual(mod2, "rea --version")

    def test_command_wrapper_prefix_triggers_shim_injection(self):
        """Wrappers like 'command rea' or 'command -v rea' match USER_TOOLCHAIN_REGEX."""
        from harness.hooks.command_safety_hook import USER_TOOLCHAIN_REGEX, extract_command_binary
        self.assertIsNotNone(USER_TOOLCHAIN_REGEX.search("command rea verify"))
        self.assertIsNotNone(USER_TOOLCHAIN_REGEX.search("command -v rea"))
        self.assertEqual(extract_command_binary("command rea verify"), "rea")
        self.assertEqual(extract_command_binary("command -v rea"), "rea")

    def test_rea_preflight_package_suggestion(self):
        """Preflight tool check emits actionable suggestion for missing rea."""
        import os
        import tempfile
        from harness.hooks.command_safety_hook import check_preflight_tool_availability
        with tempfile.TemporaryDirectory() as empty_bin, patch.dict(os.environ, {"PATH": empty_bin, "HOME": empty_bin}, clear=False):
            res = check_preflight_tool_availability("rea verify")
            self.assertFalse(res["available"])
            self.assertEqual(res["binary"], "rea")
            self.assertIn("pnpm add -g rea-agents", res["suggestion"])

    def test_disassembler_batch_mode_gdb_rewrite(self):
        """Raw gdb commands are automatically rewritten to include -batch."""
        decision, mod_cmd, reason = sanitize_command("gdb /usr/bin/ls")
        self.assertEqual(decision, "allow")
        self.assertIsNotNone(mod_cmd)
        self.assertIn("gdb -batch /usr/bin/ls", mod_cmd)
        self.assertIn("enforced non-interactive gdb -batch mode", reason)

        # Idempotent if -batch already present
        decision, mod_cmd2, reason2 = sanitize_command("gdb -batch /usr/bin/ls")
        self.assertEqual(decision, "allow")
        self.assertIsNone(mod_cmd2)

    def test_disassembler_batch_mode_rizin_rewrite(self):
        """Raw rizin commands are automatically rewritten to include -q."""
        decision, mod_cmd, reason = sanitize_command("rizin -c 'pdf @main' /usr/bin/ls")
        self.assertEqual(decision, "allow")
        self.assertIsNotNone(mod_cmd)
        self.assertIn("rizin -q -c 'pdf @main' /usr/bin/ls", mod_cmd)
        self.assertIn("enforced non-interactive rizin -q batch mode", reason)

        # Idempotent if -q already present
        decision, mod_cmd2, reason2 = sanitize_command("rizin -q -c 'pdf @main' /usr/bin/ls")
        self.assertEqual(decision, "allow")
        self.assertIsNone(mod_cmd2)



class TestZeroKillPauseSafetyGuard(unittest.TestCase):
    """Hermetic unit tests for Zero-Kill Swarm Parking PreToolUse safety guard."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)
        self.artifacts_dir = self.workspace / ".agents" / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_manage_subagents_kill_blocked_when_pause_gate_active(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "paused", "reason": "token_fence"}))

        from harness.hooks.command_safety_hook import check_pause_safety
        decision, reason = check_pause_safety("manage_subagents", {"Action": "kill", "Target": "worker-1"}, self.workspace)
        self.assertEqual(decision, "deny")
        self.assertIn("Zero-Kill Swarm Parking Invariant", reason)

    def test_manage_subagents_kill_all_and_cancel_blocked(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "pausing"}))

        from harness.hooks.command_safety_hook import check_pause_safety
        for action in ["kill_all", "cancel"]:
            decision, reason = check_pause_safety("manage_subagents", {"Action": action}, self.workspace)
            self.assertEqual(decision, "deny")
            self.assertIn("Zero-Kill Swarm Parking Invariant", reason)

    def test_manage_task_kill_and_cancel_blocked(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "paused"}))

        from harness.hooks.command_safety_hook import check_pause_safety
        for action in ["kill", "cancel"]:
            decision, reason = check_pause_safety("manage_task", {"Action": action, "TaskId": "task-1"}, self.workspace)
            self.assertEqual(decision, "deny")
            self.assertIn("Zero-Kill Swarm Parking Invariant", reason)

    def test_manage_task_status_and_subagents_list_allowed(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "paused"}))

        from harness.hooks.command_safety_hook import check_pause_safety
        decision, reason = check_pause_safety("manage_task", {"Action": "status", "TaskId": "task-1"}, self.workspace)
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

        decision2, reason2 = check_pause_safety("manage_subagents", {"Action": "list"}, self.workspace)
        self.assertEqual(decision2, "allow")
        self.assertIsNone(reason2)

    def test_shell_kill_9_and_pkill_9_blocked_when_pause_gate_active(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "paused"}))

        from harness.hooks.command_safety_hook import check_pause_safety
        for cmd in ["kill -9 1234", "pkill -9 python", "killall -SIGKILL node", "kill -KILL 5678"]:
            decision, reason = check_pause_safety("run_command", {"CommandLine": cmd}, self.workspace)
            self.assertEqual(decision, "deny")
            self.assertIn("Zero-Kill Swarm Parking Invariant", reason)

    def test_fail_open_on_malformed_json_or_io_error(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text("{not-valid-json!!")

        from harness.hooks.command_safety_hook import check_pause_safety
        decision, reason = check_pause_safety("manage_subagents", {"Action": "kill"}, self.workspace)
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

    def test_execution_allowed_when_no_pause_gate(self):
        from harness.hooks.command_safety_hook import check_pause_safety
        decision, reason = check_pause_safety("manage_subagents", {"Action": "kill"}, self.workspace)
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

    def test_hook_main_integration_with_pause_gate(self):
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": "paused"}))

        from harness.hooks.command_safety_hook import main as safety_main
        payload = {
            "toolCall": {
                "name": "manage_subagents",
                "args": {"Action": "kill", "Target": "worker-1"},
            }
        }
        with patch("harness.hooks.command_safety_hook.Path.cwd", return_value=self.workspace), \
             patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            safety_main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "deny")
            self.assertIn("Zero-Kill Swarm Parking Invariant", res["reason"])

    def test_resumed_pause_gate_json_overrides_parked_state_md_and_allows_swarm_kill(self):
        from harness.hooks.command_safety_hook import check_pause_safety, is_pause_gate_active

        pause_file = self.artifacts_dir / "pause_gate.json"
        parked_md = self.artifacts_dir / "PARKED_STATE.md"
        parked_md.write_text(
            "---\nstatus: \"paused\"\n---\n\nSee pause_gate.json (status: \"paused\").\n",
            encoding="utf-8",
        )
        sentinel = self.workspace / ".pause_gate"
        sentinel.write_text("", encoding="utf-8")

        for non_paused in ("resumed", "active", "cleared", "inactive", "completed"):
            with self.subTest(status=non_paused):
                pause_file.write_text(json.dumps({"status": non_paused}), encoding="utf-8")
                self.assertFalse(is_pause_gate_active(self.workspace))
                dec, rsn = check_pause_safety("swarm", {"action": "kill", "name": "worker-1"}, self.workspace)
                self.assertEqual((dec, rsn), ("allow", None))

        for paused_status in ("paused", "pausing", " PAUSED "):
            with self.subTest(status=paused_status):
                pause_file.write_text(json.dumps({"status": paused_status}), encoding="utf-8")
                self.assertTrue(is_pause_gate_active(self.workspace))
                dec, rsn = check_pause_safety("swarm", {"action": "kill", "name": "worker-1"}, self.workspace)
                self.assertEqual(dec, "deny")
                self.assertIn("Zero-Kill Swarm Parking Invariant", rsn)

    def test_parked_state_md_fallback_requires_explicit_status_line(self):
        from harness.hooks.command_safety_hook import is_pause_gate_active

        parked_md = self.artifacts_dir / "PARKED_STATE.md"
        # Prose mentioning pause_gate.json (status: "paused") must NOT trigger pause gate
        parked_md.write_text(
            "# Parked State\n\nPreviously parked via pause_gate.json (status: \"paused\") and now resumed.\n",
            encoding="utf-8",
        )
        self.assertFalse(is_pause_gate_active(self.workspace))

        for content in (
            "---\nstatus: paused\n---\n",
            "status: \"pausing\"\n",
            "- **Status**: \"paused\"\n",
            "  - **Status**: pausing\n",
        ):
            with self.subTest(content=content):
                parked_md.write_text(content, encoding="utf-8")
                self.assertTrue(is_pause_gate_active(self.workspace))

        parked_md.write_text("---\nstatus: \"resumed\"\n---\n", encoding="utf-8")
        self.assertFalse(is_pause_gate_active(self.workspace))

        # Corrupt pause_gate.json fails open without matching prose in PARKED_STATE.md
        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text("{corrupt json", encoding="utf-8")
        parked_md.write_text("Note: status: \"paused\" in docs.\n", encoding="utf-8")
        self.assertFalse(is_pause_gate_active(self.workspace))

        # Present pause_gate.json with empty status does not fall through to PARKED_STATE.md
        pause_file.write_text(json.dumps({"status": ""}), encoding="utf-8")
        parked_md.write_text("---\nstatus: paused\n---\n", encoding="utf-8")
        self.assertFalse(is_pause_gate_active(self.workspace))

    def test_pause_gate_sentinel_when_json_absent(self):
        from harness.hooks.command_safety_hook import is_pause_gate_active

        sentinel = self.workspace / ".pause_gate"
        sentinel.write_text("", encoding="utf-8")
        self.assertTrue(is_pause_gate_active(self.workspace))

    def test_mcp_normalizer_strips_whitespace_on_pause_gate_status(self):
        from harness.hooks.mcp_normalizer import _check_cua_safety_guard

        pause_file = self.artifacts_dir / "pause_gate.json"
        pause_file.write_text(json.dumps({"status": " paused "}), encoding="utf-8")
        msg = _check_cua_safety_guard("cua-driver", "click", workspace_dir=self.workspace)
        self.assertIsNotNone(msg)
        self.assertIn("PAUSED", msg.upper())

        pause_file.write_text(json.dumps({"status": " resumed "}), encoding="utf-8")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_ROLE", None)
            os.environ.pop("ANTIGRAVITY_MODE", None)
            os.environ.pop("AGY_MODE", None)
            os.environ.pop("AGYIS_MODE", None)
            self.assertIsNone(_check_cua_safety_guard("cua-driver", "click", workspace_dir=self.workspace))


class TestInlineScriptHygieneHook(unittest.TestCase):
    """Hermetic unit tests for PSL-INV-003 inline script hygiene hook (<0.05s SLA)."""

    def test_short_safe_inline_script_allowed(self):
        """Short safe one-liners without newlines or excessive length are allowed."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        decision, reason = check_inline_script_hygiene("python3 -c \"print('ok')\"")
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

        decision2, reason2 = check_inline_script_hygiene("node -e \"console.log('ok')\"")
        self.assertEqual(decision2, "allow")
        self.assertIsNone(reason2)

        decision3, reason3 = check_inline_script_hygiene("bash -c \"echo ok\"")
        self.assertEqual(decision3, "allow")
        self.assertIsNone(reason3)

    def test_multiline_script_literal_or_escaped_newline_denied(self):
        """Multi-line inline script with literal newline or \\n escape is denied."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        # Literal newline
        literal_cmd = "python3 -c \"import os\nprint(os.getcwd())\""
        decision, reason = check_inline_script_hygiene(literal_cmd)
        self.assertEqual(decision, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason)
        self.assertIn("scratch/probe.py", reason)

        # Escaped newline (\n in command string)
        escaped_cmd = r'python3 -c "import os\nprint(os.getcwd())"'
        decision2, reason2 = check_inline_script_hygiene(escaped_cmd)
        self.assertEqual(decision2, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason2)

    def test_single_line_up_to_250_chars_allowed_and_over_250_denied(self):
        """Single-line inline script <= 250 chars is allowed; > 250 chars is denied (Issue #102)."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        # 1. 200 chars newline-free -> allowed
        body_200 = "x = '" + ("a" * 180) + "'; print(x)"
        cmd_200 = f'python3 -c "{body_200}"'
        decision, reason = check_inline_script_hygiene(cmd_200)
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

        # 2. Exactly 250 chars stripped -> allowed
        prefix = "x = '"
        suffix = "'; print(x)"
        body_250 = prefix + ("a" * (250 - len(prefix) - len(suffix))) + suffix
        self.assertEqual(len(body_250.strip()), 250)
        cmd_250 = f'python3 -c "{body_250}"'
        decision, reason = check_inline_script_hygiene(cmd_250)
        self.assertEqual(decision, "allow")
        self.assertIsNone(reason)

        # 3. 251 chars -> denied by hygiene validator
        body_251 = prefix + ("a" * (251 - len(prefix) - len(suffix))) + suffix
        self.assertEqual(len(body_251.strip()), 251)
        cmd_251 = f'python3 -c "{body_251}"'
        decision, reason = check_inline_script_hygiene(cmd_251)
        self.assertEqual(decision, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason)
        self.assertIn(">250 chars or newlines", reason)

    def test_node_and_bash_multiline_and_long_scripts_denied(self):
        """node -e, bash -c, and sh -c multi-line scripts are denied by hygiene validator."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        node_cmd = "node -e \"const fs = require('fs')\nconsole.log(fs.readdirSync('.'))\""
        decision_node, reason_node = check_inline_script_hygiene(node_cmd)
        self.assertEqual(decision_node, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason_node)

        bash_cmd = "bash -c \"echo line1\necho line2\""
        decision_bash, reason_bash = check_inline_script_hygiene(bash_cmd)
        self.assertEqual(decision_bash, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason_bash)

        sh_cmd = "sh -c \"echo line1\necho line2\""
        decision_sh, reason_sh = check_inline_script_hygiene(sh_cmd)
        self.assertEqual(decision_sh, "deny")
        self.assertIn("PSL-INV-003 VIOLATION", reason_sh)

    def test_inline_comment_bypass(self):
        """Directive comments (# agyis: allow-inline-script / # allow-inline) bypass hygiene deny."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        cmd1 = "python3 -c \"import os\nprint(os.getcwd())\" # agyis: allow-inline-script"
        decision1, reason1 = check_inline_script_hygiene(cmd1)
        self.assertEqual(decision1, "allow")
        self.assertIsNone(reason1)

        cmd2 = "python3 -c \"import os\nprint(os.getcwd())\" # allow-inline"
        decision2, reason2 = check_inline_script_hygiene(cmd2)
        self.assertEqual(decision2, "allow")
        self.assertIsNone(reason2)

    def test_env_var_bypass(self):
        """Setting AGYIS_ALLOW_INLINE_SCRIPTS=1 environment variable bypasses hygiene deny."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene
        cmd = "python3 -c \"import os\nprint(os.getcwd())\""
        with patch.dict("os.environ", {"AGYIS_ALLOW_INLINE_SCRIPTS": "1"}):
            decision, reason = check_inline_script_hygiene(cmd)
            self.assertEqual(decision, "allow")
            self.assertIsNone(reason)

    def test_sanitize_command_integration(self):
        """sanitize_command promotes multi-line scripts to verified absolute scratch paths (#101)."""
        from harness.hooks.command_safety_hook import sanitize_command
        cmd = "python3 -c \"import os\nprint(os.getcwd())\""
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents").mkdir(parents=True, exist_ok=True)
            (ws / ".agyis").mkdir(parents=True, exist_ok=True)
            (ws / ".agyis" / "test_manifest.json").write_text("{}", encoding="utf-8")
            decision, mod_cmd, reason = sanitize_command(cmd, workspace_dir=ws)
            self.assertEqual(decision, "allow")
            self.assertIsNotNone(mod_cmd)
            self.assertIn("/inline_exec/exec_", mod_cmd.replace("\\", "/"))
            self.assertFalse((ws / ".agents" / "scratch").exists())
            self.assertIn("[AGYIS COGNITIVE HINT]", reason)

        dec_fallback, mod_fallback, reason_fallback = sanitize_command(cmd, promote_scratch=False)
        self.assertEqual(dec_fallback, "deny")
        self.assertIsNone(mod_fallback)
        self.assertIn("PSL-INV-003 VIOLATION", reason_fallback)

    def test_swarm_add_name_prevalidation_suggests_sanitized_prefix(self):
        """swarm(add) rejects >24-char names with a sanitized <=24-char suggestion derived from input."""
        from harness.hooks.command_safety_hook import validate_swarm_add_args

        err = validate_swarm_add_args({"action": "add", "name": "TooLongWorkerNameExceeding24Chars"})
        self.assertIsNotNone(err)
        self.assertEqual(err["decision"], "deny")
        self.assertIn("toolongworkernameexceedi", err["reason"])
        self.assertIsNone(validate_swarm_add_args({"action": "add", "name": "valid-worker-1"}))

        # get_user_path_shims includes /opt/homebrew/bin only on darwin
        from harness.hooks.command_safety_hook import get_user_path_shims

        with patch.object(Path, "is_dir", return_value=True):
            with patch("harness.hooks.command_safety_hook.sys.platform", "darwin"):
                self.assertIn("/opt/homebrew/bin", [s.replace("\\", "/") for s in get_user_path_shims()])
            with patch("harness.hooks.command_safety_hook.sys.platform", "linux"):
                self.assertNotIn("/opt/homebrew/bin", [s.replace("\\", "/") for s in get_user_path_shims()])

    def test_workspace_paths_preference_and_plugin_cwd_brain_fallback(self):
        """workspacePaths picks <ws>/scratch/ or onboarded <ws>/.agents/scratch/, else artifact/brain/state."""
        from harness.hooks.command_safety_hook import resolve_scratch_target_path

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ws1 = root / "ws_scratch"
            (ws1 / "scratch").mkdir(parents=True, exist_ok=True)
            t1, ref1 = resolve_scratch_target_path(".py", "abc12345", workspace_dir=ws1)
            self.assertTrue(t1.is_absolute() and t1.is_relative_to(ws1 / "scratch"))
            self.assertEqual(ref1, str(t1))

            ws2 = root / "ws_agents"
            (ws2 / ".agents").mkdir(parents=True, exist_ok=True)
            (ws2 / ".agyis").mkdir(parents=True, exist_ok=True)
            (ws2 / ".agyis" / "test_manifest.json").write_text("{}", encoding="utf-8")
            t2, _ = resolve_scratch_target_path(".py", "def67890", workspace_dir=ws2)
            self.assertTrue(t2.is_absolute() and t2.is_relative_to(ws2 / ".agents" / "scratch"))

            brain = root / "brain"
            plugin_cwd = root / ".gemini" / "config" / "plugins" / "agyis-harness"
            plugin_cwd.mkdir(parents=True, exist_ok=True)
            with patch("harness.hooks.command_safety_hook.get_active_brain_dir", return_value=brain), \
                 patch("harness.hooks.command_safety_hook.Path.cwd", return_value=plugin_cwd), \
                 patch.dict("os.environ", {"AGYIS_CONVERSATION_ID": "conv-123"}):
                t3, _ = resolve_scratch_target_path(".py", "11223344")
                self.assertTrue(t3.is_relative_to(brain / "conv-123" / "scratch"))

    def test_unonboarded_external_repo_routes_outside_and_respects_git_exclude(self):
        """Un-onboarded external repos route scratch to artifactDir/brain/state; .git/info/exclude opts in (#171)."""
        from harness.delivery.constants import GIT_EXCLUDE_PATTERNS
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch, resolve_scratch_target_path

        self.assertIn(".agents/scratch/", GIT_EXCLUDE_PATTERNS)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ext_repo = root / "external_repo"
            ext_repo.mkdir(parents=True, exist_ok=True)
            art_dir = root / "artifacts"

            multi_cmd = "python3 -c 'import os\nprint(os.getcwd())'"
            dec, mod_cmd, _ = promote_inline_script_to_scratch(
                multi_cmd, workspace_dir=ext_repo, artifact_dir=art_dir
            )
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod_cmd)
            self.assertIn("/inline_exec/exec_", mod_cmd.replace("\\", "/"))
            self.assertFalse((ext_repo / ".agents").exists())
            self.assertFalse((art_dir / "scratch").exists())

            # Without artifact_dir, routes to brain/<cid>/scratch (when cid != default) or state_dir
            brain = root / "brain"
            with patch("harness.hooks.command_safety_hook.get_active_brain_dir", return_value=brain), \
                 patch.dict("os.environ", {"AGYIS_CONVERSATION_ID": "conv-ext-1"}, clear=False):
                t_brain, _ = resolve_scratch_target_path(".py", "deadbeef", workspace_dir=ext_repo)
                self.assertTrue(t_brain.is_relative_to(brain / "conv-ext-1" / "scratch"))
                self.assertFalse((ext_repo / ".agents").exists())

            # With .git/info/exclude containing .agents/scratch/, workspace becomes scratch-safe
            (ext_repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
            (ext_repo / ".git" / "info" / "exclude").write_text(".agents/scratch/\n", encoding="utf-8")
            t_excl, _ = resolve_scratch_target_path(".py", "cafebabe", workspace_dir=ext_repo)
            self.assertTrue(t_excl.is_relative_to(ext_repo / ".agents" / "scratch"))

    def test_export_path_syntax_valid_before_for_loop(self):
        """Hermetic python / shim PATH injection emits `export PATH="..."; ` valid before shell `for` loops."""
        import shutil
        import subprocess
        from harness.hooks.command_safety_hook import sanitize_command

        bash_bin: str | None = "bash"
        if os.name == "nt":
            cands = [
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
            ]
            found = next((p for p in cands if Path(p).is_file()), None)
            if found is None:
                which_bash = shutil.which("bash")
                if which_bash and "system32" not in which_bash.lower() and "windowsapps" not in which_bash.lower():
                    found = which_bash
            bash_bin = found

        with patch("harness.hooks.command_safety_hook.find_hermetic_uv_python_bin", return_value=Path("/opt/uv python/bin")), \
             patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=["/home/user/.local/bin"]):
            for cmd in (
                'for f in a b; do python3 -c "print(\'hi\')"; done',
                'for f in a b; do uv run pytest && python3 -c "print(1)"; done',
            ):
                dec, mod_cmd, _ = sanitize_command(cmd)
                self.assertEqual(dec, "allow")
                self.assertIsNotNone(mod_cmd)
                self.assertTrue(mod_cmd.startswith('export PATH="'))
                if bash_bin is not None:
                    res = subprocess.run([bash_bin, "-n", "-c", mod_cmd], capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, f"bash -n failed on {mod_cmd}: {res.stderr}")

    def test_trivial_shell_pipelines_quoted_nl_and_commit_args_not_rewritten(self):
        """Trivial bash pipelines, quoted \\n print literals, and git commit strings stay un-rewritten."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene, sanitize_command

        safe_cmds = [
            "bash -c 'cd /tmp && head -n 5 foo.txt'",
            "bash -c \"cd /tmp &&\\\nhead -n 5 foo.txt\"",
            "bash -c 'rg pattern src/ | tail -n 10'",
            'python3 -c \'print("line1\\nline2")\'',
            'git commit -m "Fix python3 -c \\"import a\\nprint(1)\\""',
        ]
        for cmd in safe_cmds:
            dec, rsn = check_inline_script_hygiene(cmd)
            self.assertEqual(dec, "allow", f"Should allow without rewrite: {cmd} -> {rsn}")
            dec2, mod2, _ = sanitize_command(cmd)
            self.assertEqual(dec2, "allow")
            if mod2 is not None:
                self.assertNotIn("/scratch/exec_", mod2)

    def test_fence_exemption_for_workspace_scratch_paths(self):
        """Shell mutations targeting workspace scratch/ or .agents/scratch/ do not trigger code_dirty."""
        from harness.hooks.fence_tasks import check_shell_command_mutation

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            for cmd in (
                "echo 'x=1' > scratch/tmp.py",
                "echo 'x=1' > .agents/scratch/exec_12345678.py",
            ):
                mutated = check_shell_command_mutation(cmd, cwd=ws, conv_id="c-scratch", state_dir=state_dir)
                self.assertFalse(mutated, f"Scratch write must remain exempt: {cmd}")


class TestInlineScriptGuardPosixScannerV112(unittest.TestCase):
    """Regression suite for #101 POSIX shell scanner, quote unescaping, and CPython 3.14 preference."""

    def test_reexports_from_inline_script_guard_and_command_safety_hook(self):
        """Extracted symbols remain identically exported from both modules."""
        from harness.hooks import command_safety_hook as csh, inline_script_guard as isg

        for sym in (
            "INLINE_INTERPRETER_CONFIGS",
            "INLINE_SCRIPT_DENY_REASON",
            "check_inline_script_hygiene",
            "promote_inline_script_to_scratch",
            "resolve_scratch_target_path",
        ):
            self.assertIs(getattr(csh, sym), getattr(isg, sym))

    def test_escaped_single_quote_splice_short_and_multiline(self):
        """Handles '\\'' single-quote splices cleanly without truncating or corrupting quotes (#101)."""
        import py_compile
        import subprocess
        from harness.hooks.command_safety_hook import check_inline_script_hygiene, promote_inline_script_to_scratch

        short_cmd = "python3 -c 'print('\\''it works'\\'')'"
        dec_short, reason_short = check_inline_script_hygiene(short_cmd)
        self.assertEqual(dec_short, "allow", f"Short splice must stay allowed: {reason_short}")

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            multi_cmd = "python3 -c 'import sys\nprint('\\''it works'\\'')' && echo ok"
            dec, mod_cmd, _ = promote_inline_script_to_scratch(multi_cmd, workspace_dir=ws)
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod_cmd)
            self.assertTrue(mod_cmd.endswith(" && echo ok"), f"Trailing pipeline lost: {mod_cmd}")
            scratch_path = Path(mod_cmd.split()[1])
            self.assertEqual(mod_cmd.split()[0], "python3")
            body = scratch_path.read_text(encoding="utf-8")
            self.assertIn("print('it works')", body)
            py_compile.compile(str(scratch_path), doraise=True)
            syntax_res = subprocess.run(["sh", "-n", "-c", mod_cmd], capture_output=True, text=True)
            self.assertEqual(syntax_res.returncode, 0, syntax_res.stderr)

    def test_ansi_c_quotes_triple_quotes_and_trailing_pipeline(self):
        """Handles $'...' ANSI-C escapes, embedded triple quotes, and trailing shell pipelines."""
        import py_compile
        import subprocess
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()

            # 1. ANSI-C $'...' inside bash -c
            ansi_bash = r"bash -c $'echo line1\necho '\''line2'\''' | grep line"
            dec_b, mod_b, _ = promote_inline_script_to_scratch(ansi_bash, workspace_dir=ws)
            self.assertEqual(dec_b, "allow")
            self.assertIsNotNone(mod_b)
            self.assertTrue(mod_b.endswith(" | grep line"))
            sh_path = Path(mod_b.split()[1])
            sh_text = sh_path.read_text(encoding="utf-8")
            self.assertIn("echo line1\necho 'line2'", sh_text)
            self.assertEqual(subprocess.run(["sh", "-n", str(sh_path)], capture_output=True, text=True).returncode, 0)

            # 2. Embedded triple quotes inside bash -c
            nested_tq = "bash -c 'python3 -c \"\"\"\nprint(\"hi\")\n\"\"\"'"
            dec_tq, mod_tq, _ = promote_inline_script_to_scratch(nested_tq, workspace_dir=ws)
            self.assertEqual(dec_tq, "allow")
            tq_path = Path(mod_tq.split()[1])
            self.assertIn('python3 -c """\nprint("hi")\n"""', tq_path.read_text(encoding="utf-8"))
            self.assertEqual(subprocess.run(["sh", "-n", str(tq_path)], capture_output=True, text=True).returncode, 0)

            # 3. Triple quotes + '\'' inside python3 -c
            py_tq = "python3 -c 'doc = \"\"\"\nhello '\\''world'\\''\n\"\"\"\nprint(doc)'"
            dec_py, mod_py, _ = promote_inline_script_to_scratch(py_tq, workspace_dir=ws)
            self.assertEqual(dec_py, "allow")
            py_path = Path(mod_py.split()[1])
            self.assertIn("hello 'world'", py_path.read_text(encoding="utf-8"))
            py_compile.compile(str(py_path), doraise=True)

    def test_positional_script_and_quoted_commit_not_misclassified(self):
        """Script args after positional script or inside git commit quotes are never promoted."""
        from harness.hooks.command_safety_hook import check_inline_script_hygiene

        for safe_cmd in (
            'python3 my_tool.py -c "line1\nline2"',
            r"""git commit -m "Fix python3 -c 'print('\''a\nb'\'')'" """,
        ):
            dec, rsn = check_inline_script_hygiene(safe_cmd)
            self.assertEqual(dec, "allow", f"False positive promotion on {safe_cmd}: {rsn}")

    def test_hermetic_uv_python_bin_prefers_cpython_314(self):
        """find_hermetic_uv_python_bin picks CPython 3.14 ahead of 3.12/3.13 via tool_checks_common."""
        from harness.hooks.command_safety_hook import find_hermetic_uv_python_bin

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            uv_dir = root / ".local" / "share" / "uv" / "python"
            for ver in ("cpython-3.12.13-linux-x86_64", "cpython-3.13.2-linux-x86_64", "cpython-3.14.0-linux-x86_64"):
                py_bin = uv_dir / ver / "bin" / "python3"
                py_bin.parent.mkdir(parents=True, exist_ok=True)
                py_bin.write_text("#!/bin/sh\n", encoding="utf-8")
                py_bin.chmod(0o755)
            with patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": "", "XDG_DATA_HOME": "", "APPDATA": "", "LOCALAPPDATA": ""}), \
                 patch.object(Path, "home", return_value=root):
                resolved = find_hermetic_uv_python_bin()
        self.assertIsNotNone(resolved)
        self.assertIn("cpython-3.14.0", str(resolved))

    def test_win32_powershell_pager_case_insensitive_and_smart_quote_cwd(self):
        """Windows PowerShell PAGER detection is case-insensitive and smart quotes in Cwd are doubled."""
        from harness.hooks.command_safety_hook import sanitize_command, sanitize_run_command_args

        with patch("harness.hooks.command_safety_hook.sys.platform", "win32"):
            for cmd in (
                "$ENV:PAGER='cat'; git status",
                "$Env:GIT_PAGER='cat'; git diff",
                "$env:GH_PAGER=''; gh pr view",
            ):
                dec, mod_cmd, _ = sanitize_command(cmd)
                self.assertEqual(dec, "allow")
                self.assertIsNone(mod_cmd, f"Must not double-prefix pager for: {cmd}")

            raw_cwd = "C:\\Users\\O\u2018\u2019\u201a\u201b'Brien\\repo"
            cleaned, modified, _ = sanitize_run_command_args({"Cwd": raw_cwd, "CommandLine": "git status"})
            self.assertTrue(modified)
            expected_esc = "C:\\Users\\O\u2018\u2018\u2019\u2019\u201a\u201a\u201b\u201b''Brien\\repo"
            self.assertIn(f"Set-Location -LiteralPath '{expected_esc}' -ErrorAction Stop; git status", cleaned["CommandLine"])


if __name__ == "__main__":
    unittest.main()
