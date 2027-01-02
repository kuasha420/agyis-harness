#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for harness/hooks/command_safety_hook.py
"""

import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import stat
import subprocess
import tempfile
import unittest

from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


from harness.hooks.command_safety_hook import (
    SSH_PATTERN,
    ensure_ssh_socket_dir,
    get_user_path_shims,
    inject_path_shims,
    inject_ssh_timeouts,
    is_inline_python_command,
    sanitize_command,
    sanitize_ssh_remote_payload,
    should_sanitize_grep_or_diff,
)


_AMBIENT_ENV_KEYS = (
    "AGYIS_HARNESS_STATE_DIR",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_ROOT_CONVERSATION_ID",
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_SOURCE_METADATA",
    "ANTIGRAVITY_BRAIN_DIR",
)
_ENV_PATCHER = None
_PLAT_PATCHER = None


def setUpModule():
    global _ENV_PATCHER, _PLAT_PATCHER
    _ENV_PATCHER = patch.dict(os.environ, {}, clear=False)
    _ENV_PATCHER.start()
    for key in _AMBIENT_ENV_KEYS:
        os.environ.pop(key, None)
    _PLAT_PATCHER = patch("harness.hooks.command_safety_hook.sys.platform", "linux")
    _PLAT_PATCHER.start()


def tearDownModule():
    global _ENV_PATCHER, _PLAT_PATCHER
    if _PLAT_PATCHER is not None:
        _PLAT_PATCHER.stop()
        _PLAT_PATCHER = None
    if _ENV_PATCHER is not None:
        _ENV_PATCHER.stop()
        _ENV_PATCHER = None


class TestCommandSafety(unittest.TestCase):
    def setUp(self):
        self._orig_home = os.environ.get("HOME")
        self._tmp_home_ctx = tempfile.TemporaryDirectory()
        self._tmp_home = Path(self._tmp_home_ctx.name)
        (self._tmp_home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
        os.environ["HOME"] = str(self._tmp_home)

    def tearDown(self):
        if self._orig_home is not None:
            os.environ["HOME"] = self._orig_home
        else:
            os.environ.pop("HOME", None)
        self._tmp_home_ctx.cleanup()

    def test_dangerous_patterns_blocked(self):
        dangerous = [
            "rm -rf /",
            "rm -rf /*",
            "rm -r -f /",
            "rm -rf ./*",
            "rm -rf *",
            "rm -rf ~",
            "rm -rf ~/*",
            "rm -rf $HOME",
            "rm -rf ${HOME}",
            "git reset --hard",
            "git checkout -- .",
            "git clean -fd",
            "git clean -f",
            "mkfs /dev/sda1",
            "dd if=/dev/zero of=/dev/sda",
        ]
        for cmd in dangerous:
            decision, mod, reason = sanitize_command(cmd)
            self.assertEqual(decision, "deny", f"Command should be denied: {cmd}")
            self.assertIn("prohibited destructive pattern", reason)

    def test_interactive_commands_blocked(self):
        interactive = [
            "nano file.txt",
            "vim script.py",
            "vi config.yaml",
            "htop",
            "top",
            "less output.log",
        ]
        for cmd in interactive:
            decision, mod, reason = sanitize_command(cmd)
            self.assertEqual(decision, "deny", f"Interactive command should be denied: {cmd}")
            self.assertIn("Interactive command", reason)

    def test_pager_enforcement(self):
        decision, mod, reason = sanitize_command("git diff")
        self.assertEqual(decision, "allow")
        self.assertEqual(mod, "PAGER=cat git diff")

        decision, mod, reason = sanitize_command("git log -n 5")
        self.assertEqual(decision, "allow")
        self.assertEqual(mod, "PAGER=cat git log -n 5")

        # Already non-interactive
        decision, mod, reason = sanitize_command("git --no-pager diff")
        self.assertEqual(decision, "allow")
        self.assertIsNone(mod)

    def test_inline_python_detection(self):
        self.assertTrue(is_inline_python_command('python3 -c "print(1)"'))
        self.assertTrue(is_inline_python_command('python -c "import sys; print(sys.version)"'))
        self.assertFalse(is_inline_python_command('pytest tests/'))
        self.assertFalse(is_inline_python_command('python script.py'))
        self.assertFalse(is_inline_python_command('python3 -m unittest discover'))

    @patch("harness.hooks.command_safety_hook.find_hermetic_uv_python_bin")
    def test_hermetic_python_injection(self, mock_find):
        mock_find.return_value = Path("/home/mock/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu/bin")
        decision, mod, reason = sanitize_command('python3 -c "data = {}; print(f\\\"{data.get(\'k\')}\\\")"')
        self.assertEqual(decision, "allow")
        self.assertIsNotNone(mod)
        self.assertIn('PATH="', mod)
        self.assertIn("cpython-3.1", mod)
        self.assertIn("python3 -c", mod)

    @patch("harness.hooks.command_safety_hook.find_hermetic_uv_python_bin")
    def test_hermetic_python_injection_script(self, mock_find):
        mock_find.return_value = Path("/home/mock/.local/share/uv/python/cpython-3.12.0-linux-x86_64-gnu/bin")
        decision, mod, reason = sanitize_command("python3 scripts/task.py")
        self.assertEqual(decision, "allow")
        self.assertIsNotNone(mod)
        self.assertIn('export PATH="', mod)
        self.assertIn("cpython-3.1", mod)
        self.assertIn("python3 scripts/task.py", mod)

    def test_systemd_pager_neutralization(self):
        for cmd in ("systemctl status", "journalctl -u docker", "udevadm monitor"):
            decision, mod, reason = sanitize_command(cmd)
            self.assertEqual(decision, "allow")
            self.assertIsNotNone(mod)
            self.assertTrue(mod.startswith("SYSTEMD_PAGER=cat "))
            self.assertIn("enforced non-interactive SYSTEMD_PAGER=cat", reason)

        # Commands already containing --no-pager or PAGER= should not be modified
        for cmd in ("systemctl status --no-pager", "PAGER=cat journalctl", "SYSTEMD_PAGER=cat udevadm"):
            decision, mod, reason = sanitize_command(cmd)
            self.assertEqual(decision, "allow")
            self.assertIsNone(mod)

    def test_should_sanitize_grep_or_diff(self):
        # Valid candidates for surgical tail sanitization
        self.assertTrue(should_sanitize_grep_or_diff("grep 'foo' file.txt"))
        self.assertTrue(should_sanitize_grep_or_diff("git diff | grep 'def '"))
        self.assertTrue(should_sanitize_grep_or_diff("diff file1 file2"))
        self.assertTrue(should_sanitize_grep_or_diff("cat log.txt | grep -E 'ERROR|WARN'"))

        # Ineligible (compound conditionals, already guarded, or non-terminal)
        self.assertFalse(should_sanitize_grep_or_diff("if grep -q 'foo' file; then echo yes; fi"))
        self.assertFalse(should_sanitize_grep_or_diff("grep 'foo' file && rm bar"))
        self.assertFalse(should_sanitize_grep_or_diff("grep 'foo' file || exit 1"))
        self.assertFalse(should_sanitize_grep_or_diff("grep 'foo' file || true"))
        self.assertFalse(should_sanitize_grep_or_diff("grep 'foo' file || [ $? -eq 1 ]"))
        self.assertFalse(should_sanitize_grep_or_diff("cat log.txt | grep 'foo' | sort"))

    def test_local_grep_tail_rewrite_and_compound_exclusion(self):
        # Simple grep/rg commands receive benign exit-1 sanitization
        decision, mod, reason = sanitize_command("grep -rn 'needle' src/")
        self.assertEqual(decision, "allow")
        self.assertEqual(mod, "grep -rn 'needle' src/ || [ $? -eq 1 ]")
        self.assertIn("Exit Code 1", reason or "")

        decision_rg, mod_rg, _ = sanitize_command("rg -n 'needle' src/")
        self.assertEqual(decision_rg, "allow")
        self.assertEqual(mod_rg, "rg -n 'needle' src/ || [ $? -eq 1 ]")

        # Pipeline with git receives PAGER=cat and terminal grep exit-1 sanitization
        decision, mod, reason = sanitize_command("git diff | grep 'class '")
        self.assertEqual(decision, "allow")
        self.assertEqual(mod, "PAGER=cat git diff | grep 'class ' || [ $? -eq 1 ]")

        # Compound conditionals are excluded from tail rewrite
        decision_cmp, mod_cmp, _ = sanitize_command("grep -rn 'needle' src/ && echo found")
        self.assertEqual(decision_cmp, "allow")
        self.assertIsNone(mod_cmp)

    def test_fstring_and_double_quotes_preserved_without_corruption(self):
        """Verifies that bash commands containing double quotes inside expressions are not corrupted."""
        cmds = [
            'python3 -c "print(\'hello\')"',
            'python3 -c "import sys; print(f\\\"{sys.version}\\\")"',
            'python3 -c "data = {\'k\': \'v\'}; print(f\\\"{data.get(\'k\')}\\\")"',
            'python3 -c "msg = \\\"test\\\"; print(msg)"',
        ]
        for raw in cmds:
            decision, mod, reason = sanitize_command(raw)
            self.assertEqual(decision, "allow")
            checked_cmd = mod if mod is not None else raw
            self.assertIn(raw, checked_cmd)

    def test_get_user_path_shims(self):
        shims = get_user_path_shims()
        self.assertIsInstance(shims, list)
        for s in shims:
            self.assertTrue(Path(s).is_dir())

        # Test discovery with mocked directories on Linux (5 shims) and macOS (8 shims incl. Homebrew/pnpm/bun)
        with patch("pathlib.Path.is_dir", return_value=True):
            with patch("harness.hooks.command_safety_hook.sys.platform", "linux"):
                mocked_shims = [s.replace("\\", "/") for s in get_user_path_shims()]
                self.assertEqual(len(mocked_shims), 5)
                self.assertTrue(any(".local/bin" in s for s in mocked_shims))
                self.assertTrue(any(".cargo/bin" in s for s in mocked_shims))
                self.assertTrue(any(".local/share/pnpm" in s for s in mocked_shims))
                self.assertTrue(any(".npm-global/bin" in s for s in mocked_shims))
                self.assertTrue(any(".pyenv/shims" in s for s in mocked_shims))
            with patch("harness.hooks.command_safety_hook.sys.platform", "darwin"):
                mac_shims = [s.replace("\\", "/") for s in get_user_path_shims()]
                self.assertEqual(len(mac_shims), 8)
                self.assertIn("/opt/homebrew/bin", mac_shims)
                self.assertTrue(any("Library/pnpm" in s for s in mac_shims))
                self.assertLess(mac_shims.index("/opt/homebrew/bin"), mac_shims.index(str(Path.home() / ".pyenv/shims").replace("\\", "/")))

    def test_user_path_shim_injection(self):
        # Candidate toolchains
        for tool in ("pnpm test", "uv run pytest", "cargo build --release", "pytest tests/"):
            mod, changed = inject_path_shims(tool)
            self.assertTrue(changed, f"Expected injection for: {tool}")
            self.assertTrue(mod.startswith('export PATH="'), f"Expected PATH export for: {tool}")
            self.assertIn(f':$PATH"; {tool}', mod)

            decision, mod_cmd, reason = sanitize_command(tool)
            self.assertEqual(decision, "allow")
            self.assertIsNotNone(mod_cmd)
            self.assertIn("injected user-space toolchain PATH shims", reason)

        # Non-toolchain commands should not trigger injection
        non_tools = ["ls -la", "echo 'hello'", "python script.py", "cat README.md"]
        for cmd in non_tools:
            mod, changed = inject_path_shims(cmd)
            self.assertFalse(changed, f"Should not inject for: {cmd}")
            self.assertEqual(mod, cmd)

        # Already configured PATH should be ignored
        already_configured = [
            'export PATH="/custom/bin:$PATH"; pnpm test',
            'PATH=/usr/bin cargo build',
        ]
        for cmd in already_configured:
            mod, changed = inject_path_shims(cmd)
            self.assertFalse(changed, f"Should not inject when PATH already present: {cmd}")
            self.assertEqual(mod, cmd)

        # Existing candidate path in command should not re-inject
        with_candidate = "~/.local/bin/uv run pytest"
        mod, changed = inject_path_shims(with_candidate)
        self.assertFalse(changed)
        self.assertEqual(mod, with_candidate)

    def test_psl_subcommands_trigger_path_shims(self):
        """Asserts that invoking `agyis` and `psl` subcommands triggers inject_path_shims (USER_TOOLCHAINS)."""
        commands = (
            "agyis test",
            "agyis doctor",
            "agyis harmonize",
            "agyis init",
            "agyis skills",
            "agyis agents",
            "psl test",
            "psl doctor",
            "psl harmonize",
            "psl init",
        )
        for cmd in commands:
            mod, changed = inject_path_shims(cmd)
            self.assertTrue(changed, f"Expected injection for: {cmd}")
            self.assertTrue(mod.startswith('export PATH="'), f"Expected PATH export for: {cmd}")
            self.assertIn(f':$PATH"; {cmd}', mod)

            decision, mod_cmd, reason = sanitize_command(cmd)
            self.assertEqual(decision, "allow")
            self.assertIsNotNone(mod_cmd)
            self.assertIn("injected user-space toolchain PATH shims", reason)

    def test_ssh_timeout_injection(self):
        # Simple SSH invocation
        mod, changed = inject_ssh_timeouts("ssh worker-a")
        self.assertTrue(changed)
        expected = "ssh -o ControlMaster=auto -o ControlPath=~/.cache/agyis/ssh/cm_%C -o ControlPersist=10m -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 worker-a"
        self.assertEqual(mod, expected)

        # SSH with user, host, and remote command
        mod, changed = inject_ssh_timeouts("ssh user@worker-b uptime")
        self.assertTrue(changed)
        expected = "ssh -o ControlMaster=auto -o ControlPath=~/.cache/agyis/ssh/cm_%C -o ControlPersist=10m -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 user@worker-b uptime"
        self.assertEqual(mod, expected)

        # Absolute binary path
        mod, changed = inject_ssh_timeouts("/usr/bin/ssh worker-c")
        self.assertTrue(changed)
        expected = "/usr/bin/ssh -o ControlMaster=auto -o ControlPath=~/.cache/agyis/ssh/cm_%C -o ControlPersist=10m -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 worker-c"
        self.assertEqual(mod, expected)

        # Chained command
        mod, changed = inject_ssh_timeouts("echo ping && ssh worker-a")
        self.assertTrue(changed)
        expected = "echo ping && ssh -o ControlMaster=auto -o ControlPath=~/.cache/agyis/ssh/cm_%C -o ControlPersist=10m -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 worker-a"
        self.assertEqual(mod, expected)

        # End-to-end via sanitize_command
        decision, mod_cmd, reason = sanitize_command("ssh worker-a")
        self.assertEqual(decision, "allow")
        self.assertIn("-o ControlMaster=auto", mod_cmd)
        self.assertIn("-o ConnectTimeout=10", mod_cmd)
        self.assertIn("-o BatchMode=yes", mod_cmd)
        self.assertIn("injected non-blocking SSH timeout and batch mode guards", reason)

        # Existing ConnectTimeout should not be touched
        existing_timeout = "ssh -o ConnectTimeout=10 worker-a"
        mod, changed = inject_ssh_timeouts(existing_timeout)
        self.assertFalse(changed)
        self.assertEqual(mod, existing_timeout)

        # Non-ssh commands containing 'ssh' substring or path
        non_ssh = [
            "cat ~/.ssh/config",
            "ssh-keygen -t ed25519",
            "ssh-copy-id worker-a",
            "git clone git@github.com:foo/bar.git",
        ]
        for cmd in non_ssh:
            mod, changed = inject_ssh_timeouts(cmd)
            self.assertFalse(changed, f"Should not inject for non-ssh command: {cmd}")
            self.assertEqual(mod, cmd)

    def test_idempotency(self):
        # PATH shims idempotency
        for cmd in ("pnpm build", "uv run pytest", "cargo test", "pytest tests/"):
            mod1, changed1 = inject_path_shims(cmd)
            self.assertTrue(changed1)
            mod2, changed2 = inject_path_shims(mod1)
            self.assertFalse(changed2)
            self.assertEqual(mod1, mod2)

        # SSH timeout idempotency
        mod1, changed1 = inject_ssh_timeouts("ssh worker-a")
        self.assertTrue(changed1)
        mod2, changed2 = inject_ssh_timeouts(mod1)
        self.assertFalse(changed2)
        self.assertEqual(mod1, mod2)

        # Full sanitize_command pipeline idempotency
        for cmd in ("pnpm test", "ssh worker-a"):
            decision1, mod1, reason1 = sanitize_command(cmd)
            self.assertEqual(decision1, "allow")
            self.assertIsNotNone(mod1)
            decision2, mod2, reason2 = sanitize_command(mod1)
            self.assertEqual(decision2, "allow")
            self.assertIsNone(mod2)
            self.assertIsNone(reason2)

    def test_historical_fstring_failures_replay(self):
        """
        Replays representative multi-line f-string failing command lines from a synthetic
        SQLite tool_calls fixture under sanitize_command() to verify hermetic promotion and denial.
        """
        from harness.telemetry.schema import SCHEMA_SQL

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            db_path = tmp_path / "synthetic_telemetry.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(SCHEMA_SQL)
            sample_cmd = (
                "python3 -c \"import json\n"
                "data = {'k': 'v'}\n"
                "print(f'val={data[\\\"k\\\"]}')\""
            )
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, start_time, end_time, duration_seconds, total_steps,
                    model, workspace_path, transcript_path, file_size_bytes, has_errors,
                    tool_call_count, tool_error_count, intervention_count, origin_developer
                ) VALUES (
                    '270b7abc-9b59-4f50-9c49-de3ed7e04f06', '2026-10-01T00:00:00Z',
                    '2026-10-01T00:05:00Z', 300.0, 200, 'gemini-4-neon',
                    '/workspace/app', 't.jsonl', 1024, 1, 1, 1, 0, 'test'
                )
                """
            )
            conn.execute(
                """
                INSERT INTO tool_calls (
                    session_id, step_index, tool_name, command_line, arguments_snippet, status, exit_code
                ) VALUES (
                    '270b7abc-9b59-4f50-9c49-de3ed7e04f06', 176, 'run_command', ?, '{}', 'FAILED', 1
                )
                """,
                (json.dumps(sample_cmd),),
            )
            conn.commit()
            c = conn.cursor()
            c.execute(
                """
                SELECT command_line FROM tool_calls
                WHERE session_id = '270b7abc-9b59-4f50-9c49-de3ed7e04f06' AND step_index = 176
                """
            )
            rows = c.fetchall()
            conn.close()

            self.assertEqual(len(rows), 1)
            for (raw_cmd,) in rows:
                cmd = json.loads(raw_cmd) if raw_cmd.startswith('"') else raw_cmd
                # Under PSL-INV-003 and Issue #101 (RC10), this complex multi-line command is
                # transparently promoted to a temporary scratch file and allowed
                decision, mod_cmd, reason = sanitize_command(cmd, workspace_dir=tmp_path)
                self.assertEqual(decision, "allow")
                self.assertIsNotNone(mod_cmd)
                self.assertIsNotNone(re.search(r"inline_exec[\\/]exec_[0-9a-f]{8}\.py\b", mod_cmd))
                extracted_scripts = [tok for tok in shlex.split(mod_cmd.replace("\\", "/")) if tok.endswith(".py")]
                self.assertEqual(len(extracted_scripts), 1)
                self.assertTrue(Path(extracted_scripts[0]).is_file())
                self.assertIn("[AGYIS COGNITIVE HINT]", reason or "")

                # Deterministically exercise the CI cid == "default" fallback path
                # (<state_dir>/scratch/default/exec_<hash>.py) on both CI and local workstations
                ci_state = tmp_path / "state"
                ci_home = tmp_path / "home"
                ci_home.mkdir(parents=True, exist_ok=True)
                ci_env_keys = (
                    "AGYIS_CONVERSATION_ID",
                    "ANTIGRAVITY_CONVERSATION_ID",
                    "ANTIGRAVITY_SOURCE_METADATA",
                    "GEMINI_CONVERSATION_ID",
                    "ANTIGRAVITY_ARTIFACT_DIR",
                    "ANTIGRAVITY_BRAIN_DIR",
                    "ANTIGRAVITY_APP_DATA_DIR",
                    "GEMINI_BRAIN_DIR",
                    "AGYIS_HARNESS_STATE_DIR",
                    "HOME",
                )
                saved_env = {k: os.environ.get(k) for k in ci_env_keys}
                try:
                    for k in ci_env_keys:
                        os.environ.pop(k, None)
                    os.environ["AGYIS_CONVERSATION_ID"] = ""
                    os.environ["AGYIS_HARNESS_STATE_DIR"] = str(ci_state)
                    os.environ["HOME"] = str(ci_home)
                    ci_dec, ci_mod, ci_reason = sanitize_command(cmd, workspace_dir=tmp_path)
                    self.assertEqual(ci_dec, "allow")
                    self.assertIsNotNone(ci_mod)
                    self.assertRegex(ci_mod.replace("\\", "/"), r"inline_exec/exec_[0-9a-f]{8}\.py\b")
                    ci_scripts = [tok for tok in shlex.split(ci_mod.replace("\\", "/")) if tok.endswith(".py")]
                    self.assertEqual(len(ci_scripts), 1)
                    ci_script_path = Path(ci_scripts[0])
                    self.assertTrue(ci_script_path.is_file())
                    self.assertTrue(
                        ci_script_path.resolve().is_relative_to((ci_state / "inline_exec").resolve())
                    )
                    self.assertIn("[AGYIS COGNITIVE HINT]", ci_reason or "")
                finally:
                    for k, old_val in saved_env.items():
                        if old_val is not None:
                            os.environ[k] = old_val
                        else:
                            os.environ.pop(k, None)

                # When promote_scratch is False, verify it is safely denied per PSL-INV-003
                denied_dec, denied_mod, denied_reason = sanitize_command(cmd, promote_scratch=False)
                self.assertEqual(denied_dec, "deny")
                self.assertIsNone(denied_mod)
                self.assertIn("PSL-INV-003 VIOLATION", denied_reason or "")

                # When bypassed via AGYIS_ALLOW_INLINE_SCRIPTS=1, verify hermetic Python injection occurs
                fake_py = (
                    tmp_path
                    / ".local"
                    / "share"
                    / "uv"
                    / "python"
                    / "cpython-3.14.0-linux-x86_64-gnu"
                    / "bin"
                    / "python3"
                )
                fake_py.parent.mkdir(parents=True, exist_ok=True)
                fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                fake_py.chmod(0o755)
                with patch.dict(os.environ, {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "AGYIS_ALLOW_INLINE_SCRIPTS": "1", "APPDATA": "", "LOCALAPPDATA": "", "UV_PYTHON_INSTALL_DIR": "", "XDG_DATA_HOME": ""}):
                    decision, mod_cmd, reason = sanitize_command(cmd)
                    self.assertEqual(decision, "allow")
                    self.assertIsNotNone(mod_cmd)
                    self.assertRegex(mod_cmd, r"cpython-3\.(?:1[2-9]|[2-9]\d)")
                    self.assertIn("PATH=", mod_cmd)
                    self.assertIn("python3 -c", mod_cmd)

    def test_agyis_remote_exec_and_psl_remote_exec_ssh_pattern_matching(self):
        """Verifies SSH_PATTERN regex matches agyis remote exec, psl remote exec, and standard ssh."""
        m_agyis = SSH_PATTERN.search("agyis remote exec user@host 'uname -a'")
        self.assertIsNotNone(m_agyis)
        self.assertEqual(m_agyis.group(2), "agyis remote exec")

        m_psl = SSH_PATTERN.search("psl remote exec user@host 'uname -a'")
        self.assertIsNotNone(m_psl)
        self.assertEqual(m_psl.group(2), "psl remote exec")

        # Prefixed with sudo or nohup
        m_sudo_agyis = SSH_PATTERN.search("sudo agyis remote exec worker-a 'whoami'")
        self.assertIsNotNone(m_sudo_agyis)
        self.assertEqual(m_sudo_agyis.group(2), "agyis remote exec")

        m_nohup_psl = SSH_PATTERN.search("nohup psl remote exec worker-b 'sleep 10' &")
        self.assertIsNotNone(m_nohup_psl)
        self.assertEqual(m_nohup_psl.group(2), "psl remote exec")

        m_nohup_agyis = SSH_PATTERN.search("nohup agyis remote exec worker-c 'sleep 10' &")
        self.assertIsNotNone(m_nohup_agyis)
        self.assertEqual(m_nohup_agyis.group(2), "agyis remote exec")

        # Standard ssh still matches
        m_ssh = SSH_PATTERN.search("ssh user@target 'ls'")
        self.assertIsNotNone(m_ssh)
        self.assertEqual(m_ssh.group(2), "ssh")

    def test_agyis_remote_exec_and_psl_remote_exec_path_shims(self):
        """Verifies toolchain PATH shims apply cleanly to agyis remote exec and psl remote exec."""
        mod_agyis, changed_agyis = inject_path_shims("agyis remote exec worker-a 'uptime'")
        self.assertTrue(changed_agyis)
        self.assertIn('export PATH="', mod_agyis)
        self.assertIn(':$PATH"; agyis remote exec worker-a \'uptime\'', mod_agyis)

        mod_psl, changed_psl = inject_path_shims("psl remote exec worker-b 'uptime'")
        self.assertTrue(changed_psl)
        self.assertIn('export PATH="', mod_psl)
        self.assertIn(':$PATH"; psl remote exec worker-b \'uptime\'', mod_psl)

    def test_remote_exec_does_not_inject_openssh_options(self):
        """agyis remote exec and psl remote exec do not receive OpenSSH -o multiplex options directly."""
        mod_agyis, changed_agyis = inject_ssh_timeouts("agyis remote exec worker-a 'uptime'")
        self.assertFalse(changed_agyis)
        self.assertEqual(mod_agyis, "agyis remote exec worker-a 'uptime'")

        mod_psl, changed_psl = inject_ssh_timeouts("psl remote exec worker-b 'uptime'")
        self.assertFalse(changed_psl)
        self.assertEqual(mod_psl, "psl remote exec worker-b 'uptime'")

    def test_remote_exec_remote_sanitization(self):
        """Verifies agyis remote exec and psl remote exec sanitize remote grep pattern probes and toolchains."""
        mod1, changed1, reasons1 = sanitize_ssh_remote_payload("agyis remote exec worker-a 'grep -rn needle src/'")
        self.assertTrue(changed1)
        self.assertIn("|| [ $? -eq 1 ]", mod1)

        mod2, changed2, reasons2 = sanitize_ssh_remote_payload("psl remote exec user@node 'pm2 restart all'")
        self.assertTrue(changed2)
        self.assertIn("bash -l -c 'pm2 restart all'", mod2)

        mod3, changed3, reasons3 = sanitize_ssh_remote_payload("agyis remote exec user@node 'pm2 restart all'")
        self.assertTrue(changed3)
        self.assertIn("bash -l -c 'pm2 restart all'", mod3)

        mod4, changed4, reasons4 = sanitize_ssh_remote_payload("agyis remote exec laptop 'grep -rn needle src/'")
        self.assertTrue(changed4)
        self.assertIn("|| [ $? -eq 1 ]", mod4)

    def test_preflight_tool_availability_guard(self):
        """
        Verifies command safety hook behavior on missing CLI binaries (Exit Code 127)
        and validates package install suggestions per ADR-013 §1.
        """
        import io
        from harness.hooks.command_safety_hook import (
            check_preflight_tool_availability,
            extract_command_binary,
            main as safety_main,
        )

        # 1. Test binary extraction
        self.assertEqual(extract_command_binary("pnpm test --filter foo"), "pnpm")
        self.assertEqual(extract_command_binary("PAGER=cat git log"), "git")
        self.assertEqual(extract_command_binary("sudo apt update"), "apt")
        self.assertEqual(extract_command_binary("VAR=1 OTHER=2 ollama serve"), "ollama")
        self.assertIsNone(extract_command_binary(""))

        # 2. Builtin / shell commands pass without error
        builtin_res = check_preflight_tool_availability("echo 'hello world'")
        self.assertTrue(builtin_res["available"])
        self.assertEqual(builtin_res["binary"], "echo")

        # 3. Simulate missing binaries (Exit 127 prevention)
        with patch("shutil.which", return_value=None), patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=[]):
            # pnpm missing -> returns suggestion
            pnpm_res = check_preflight_tool_availability("pnpm install")
            self.assertFalse(pnpm_res["available"])
            self.assertEqual(pnpm_res["exit_code_risk"], 127)
            self.assertIn("pnpm", pnpm_res["suggestion"])
            self.assertIn("[AGYIS PREFLIGHT]", pnpm_res["warning"])

            # ollama missing -> returns ollama install suggestion
            ollama_res = check_preflight_tool_availability("ollama run llama3")
            self.assertFalse(ollama_res["available"])
            self.assertEqual(ollama_res["exit_code_risk"], 127)
            self.assertIn("ollama", ollama_res["suggestion"].lower())

            # arbitrary unknown tool -> returns generic suggestion
            unknown_res = check_preflight_tool_availability("unknown_custom_cli_xyz --flag")
            self.assertFalse(unknown_res["available"])
            self.assertEqual(unknown_res["exit_code_risk"], 127)
            self.assertIn("unknown_custom_cli_xyz", unknown_res["suggestion"])

            # 4. Direct sanitize_command with check_preflight=True
            decision, mod, reason = sanitize_command("pawthy run", check_preflight=True)
            self.assertEqual(decision, "deny")
            self.assertIn("Missing CLI binary 'pawthy'", reason)

            # 5. End-to-end hook main() execution with check_preflight payload
            payload = {
                "check_preflight": True,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "cargo test"}},
            }
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                safety_main()
                res = json.loads(mock_out.getvalue().strip())
                self.assertFalse(res["available"])
                self.assertEqual(res["binary"], "cargo")
                self.assertEqual(res["exit_code_risk"], 127)


class TestCommandSafetyDualToolchains(unittest.TestCase):
    """Hermetic unit tests validating dual toolchain recognition for agyis and psl."""

    def test_user_toolchains_contains_both_agyis_and_psl(self):
        """Verifies USER_TOOLCHAINS in command_safety_hook includes both agyis and psl."""
        from harness.hooks.command_safety_hook import USER_TOOLCHAINS
        self.assertIn("agyis", USER_TOOLCHAINS)
        self.assertIn("psl", USER_TOOLCHAINS)

    def test_preflight_binary_extraction_dual(self):
        """Verifies extract_command_binary recognizes agyis and psl with various wrappers."""
        from harness.hooks.command_safety_hook import extract_command_binary
        self.assertEqual(extract_command_binary("agyis doctor"), "agyis")
        self.assertEqual(extract_command_binary("psl doctor"), "psl")
        self.assertEqual(extract_command_binary("sudo agyis test"), "agyis")
        self.assertEqual(extract_command_binary("nohup psl test &"), "psl")
        self.assertEqual(extract_command_binary("time agyis harmonize"), "agyis")

    def test_remote_payload_sanitization_dual(self):
        """Verifies sanitize_ssh_remote_payload treats agyis remote exec and psl remote exec identically."""
        # Toolchain promotion
        c1, ch1, _ = sanitize_ssh_remote_payload("agyis remote exec host 'pm2 restart all'")
        self.assertTrue(ch1)
        self.assertIn("bash -l -c 'pm2 restart all'", c1)

        c2, ch2, _ = sanitize_ssh_remote_payload("psl remote exec host 'pm2 restart all'")
        self.assertTrue(ch2)
        self.assertIn("bash -l -c 'pm2 restart all'", c2)

        # Pattern probe sanitization
        p1, pch1, _ = sanitize_ssh_remote_payload("agyis remote exec host 'grep needle file.txt'")
        self.assertTrue(pch1)
        self.assertIn("|| [ $? -eq 1 ]", p1)

        p2, pch2, _ = sanitize_ssh_remote_payload("psl remote exec host 'grep needle file.txt'")
        self.assertTrue(pch2)
        self.assertIn("|| [ $? -eq 1 ]", p2)


class TestRC10Cluster1ToolResilience(unittest.TestCase):
    """Hermetic unit tests for RC10 Cluster 1: Issues #101, #102, #104."""

    def test_argument_sanitization_prepends_cwd_and_deletes_key(self):
        """Foreign Cwd and cwd properties are safely converted to cd navigation and stripped (#104)."""
        from harness.hooks.command_safety_hook import sanitize_run_command_args

        # 1. Capitalized Cwd
        args1 = {"CommandLine": "pnpm test", "Cwd": "/repo/project"}
        cleaned1, mod1, reasons1 = sanitize_run_command_args(args1)
        self.assertTrue(mod1)
        self.assertEqual(cleaned1["CommandLine"], 'cd "/repo/project" && pnpm test')
        self.assertNotIn("Cwd", cleaned1)
        self.assertNotIn("cwd", cleaned1)

        # 2. Lowercase cwd
        args2 = {"CommandLine": "cargo check", "cwd": "/home/user/rust"}
        cleaned2, mod2, reasons2 = sanitize_run_command_args(args2)
        self.assertTrue(mod2)
        self.assertEqual(cleaned2["CommandLine"], 'cd "/home/user/rust" && cargo check')
        self.assertNotIn("cwd", cleaned2)

        # 3. Cwd with empty CommandLine
        args3 = {"Cwd": "/tmp"}
        cleaned3, mod3, reasons3 = sanitize_run_command_args(args3)
        self.assertTrue(mod3)
        self.assertEqual(cleaned3["CommandLine"], 'cd "/tmp"')
        self.assertNotIn("Cwd", cleaned3)

    def test_argument_sanitization_strips_foreign_properties(self):
        """Unrecognized foreign properties (toolAction, timeout) are stripped while schema keys are preserved (#104)."""
        from harness.hooks.command_safety_hook import RUN_COMMAND_ALLOWED_KEYS, sanitize_run_command_args

        args = {
            "CommandLine": "git status",
            "WaitMsBeforeAsync": 5000,
            "IsDaemon": False,
            "toolSummary": "Git status check",
            "toolAction": "execute",
            "timeout": 30,
            "description": "Run git status",
        }
        cleaned, mod, reasons = sanitize_run_command_args(args)
        self.assertTrue(mod)
        self.assertEqual(cleaned["CommandLine"], "git status")
        self.assertEqual(cleaned["WaitMsBeforeAsync"], 5000)
        self.assertEqual(cleaned["IsDaemon"], False)
        self.assertEqual(cleaned["toolSummary"], "Git status check")

        # Foreign keys stripped
        self.assertNotIn("toolAction", cleaned)
        self.assertNotIn("timeout", cleaned)
        self.assertNotIn("description", cleaned)

        # All output keys must conform to native schema
        for k in cleaned.keys():
            self.assertIn(k, RUN_COMMAND_ALLOWED_KEYS)

    def test_argument_sanitization_hook_main_json_overwrite(self):
        """End-to-end stdin/stdout hook main() sanitizes foreign properties into overwrite (#104)."""
        import io
        from harness.hooks.command_safety_hook import main as safety_main

        payload = {
            "toolCall": {
                "name": "run_command",
                "args": {
                    "CommandLine": "pytest tests/",
                    "Cwd": "/workspace/service",
                    "toolAction": "test_runner",
                    "WaitMsBeforeAsync": 2000,
                },
            }
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            safety_main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertNotIn("reason", res)
            self.assertIn("overwrite", res)
            ow = res["overwrite"]
            self.assertIn('cd "/workspace/service" && pytest tests/', ow["CommandLine"])
            self.assertEqual(ow["WaitMsBeforeAsync"], 2000)
            self.assertNotIn("Cwd", ow)
            self.assertNotIn("toolAction", ow)
            self.assertIn("prepended directory navigation", mock_err.getvalue())

    def test_scratch_promotion_python(self):
        """Multi-line Python inline script is promoted to a verified absolute .agents/scratch/exec_<hash>.py (#101)."""
        import tempfile
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            multiline_cmd = "python3 -c \"import os\nprint(os.environ.get('USER'))\""
            decision, mod_cmd, reason = promote_inline_script_to_scratch(multiline_cmd, workspace_dir=ws)

            self.assertEqual(decision, "allow")
            self.assertIsNotNone(mod_cmd)
            parts = mod_cmd.split()
            self.assertEqual(parts[0], "python3")
            scratch_file = Path(parts[1])
            self.assertTrue(scratch_file.is_absolute())
            self.assertEqual(scratch_file.parent.name, "inline_exec")
            self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
            self.assertTrue(mod_cmd.endswith(".py"))
            self.assertIn("[AGYIS COGNITIVE HINT]", reason)
            self.assertTrue(scratch_file.is_file())
            content = scratch_file.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("# Transparently promoted by PSL command_safety_hook (PSL-INV-003)\n"))
            self.assertIn("import os\nprint(os.environ.get('USER'))", content)

    def test_scratch_promotion_bash_and_sh_executable(self):
        """Multi-line Bash and Sh scripts are promoted to verified absolute paths with chmod +x (#101)."""
        import tempfile
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            bash_cmd = "bash -c \"echo line1\necho line2\""
            dec_b, mod_b, _ = promote_inline_script_to_scratch(bash_cmd, workspace_dir=ws)
            self.assertEqual(dec_b, "allow")
            scratch_b = Path(mod_b.split()[1])
            self.assertEqual(mod_b.split()[0], "bash")
            self.assertTrue(scratch_b.is_absolute() and scratch_b.parent.name == "inline_exec")
            self.assertTrue(mod_b.endswith(".sh"))
            self.assertTrue(scratch_b.is_file())
            if os.name != "nt":
                self.assertTrue(bool(scratch_b.stat().st_mode & 0o111))
            self.assertIn("# Transparently promoted by PSL command_safety_hook", scratch_b.read_text())

            sh_cmd = "sh -c \"echo sh1\necho sh2\""
            dec_s, mod_s, _ = promote_inline_script_to_scratch(sh_cmd, workspace_dir=ws)
            self.assertEqual(dec_s, "allow")
            scratch_s = Path(mod_s.split()[1])
            self.assertEqual(mod_s.split()[0], "sh")
            self.assertTrue(scratch_s.is_absolute() and scratch_s.parent.name == "inline_exec")
            self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
            self.assertTrue(mod_s.endswith(".sh"))
            if os.name != "nt":
                self.assertTrue(bool(scratch_s.stat().st_mode & 0o111))

    def test_scratch_promotion_node_valid_js_comment(self):
        """Multi-line Node scripts are promoted to absolute .js files with valid // comment headers (#101)."""
        import tempfile
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            node_cmd = "node -e \"const os = require('os')\nconsole.log(os.platform())\""
            dec, mod, _ = promote_inline_script_to_scratch(node_cmd, workspace_dir=ws)
            self.assertEqual(dec, "allow")
            scratch_js = Path(mod.split()[1])
            self.assertEqual(mod.split()[0], "node")
            self.assertTrue(scratch_js.is_absolute() and scratch_js.parent.name == "inline_exec")
            self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
            self.assertTrue(mod.endswith(".js"))
            content = scratch_js.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("// Transparently promoted by PSL command_safety_hook (PSL-INV-003)\n"))

    def test_scratch_promotion_fallback_on_write_failure(self):
        """When scratch file creation fails, promotion gracefully falls back to deny (#101)."""
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        cmd = "python3 -c \"import os\nprint(1)\""
        with patch("harness.hooks.command_safety_hook.resolve_scratch_target_path", side_effect=OSError("Read-only filesystem")):
            decision, mod, reason = promote_inline_script_to_scratch(cmd)
            self.assertEqual(decision, "deny")
            self.assertIsNone(mod)
            self.assertIn("PSL-INV-003 VIOLATION", reason)

    def test_combined_cwd_and_scratch_promotion_end_to_end(self):
        """End-to-end foreign Cwd sanitization + workspacePaths absolute scratch promotion (#101 + #104)."""
        import io
        import tempfile
        from harness.hooks.command_safety_hook import main as safety_main

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            payload = {
                "workspacePaths": [str(ws)],
                "toolCall": {
                    "name": "run_command",
                    "args": {
                        "CommandLine": "python3 -c \"import sys\nprint('hello from subfolder')\"",
                        "Cwd": "/opt/custom",
                        "toolAction": "eval",
                    },
                },
            }
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                 patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                safety_main()
                res = json.loads(mock_out.getvalue().strip())
                self.assertEqual(res["decision"], "allow")
                self.assertNotIn("reason", res)
                ow = res["overwrite"]
                cmd = ow["CommandLine"]
                self.assertRegex(cmd.replace("\\", "/"), r'cd "/opt/custom" && python3 .*/inline_exec/exec_[0-9a-f]{8}\.py$')
                self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
                self.assertNotIn("Cwd", ow)
                self.assertNotIn("toolAction", ow)
                self.assertIn("prepended directory navigation", mock_err.getvalue())
                self.assertIn("[AGYIS COGNITIVE HINT]", mock_err.getvalue())

    def test_scratch_promotion_with_flag_in_script_body(self):
        """Scripts containing flag characters (-c / -e) in the body do not corrupt CommandLine rewriting (Defect 1)."""
        import tempfile
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            py_cmd = "python3 -c \"import subprocess\nsubprocess.run(['bash', '-c', 'echo 1'])\""
            dec_py, mod_py, _ = promote_inline_script_to_scratch(py_cmd, workspace_dir=ws)
            self.assertEqual(dec_py, "allow")
            self.assertEqual(len(mod_py.split()), 2)
            py_file = Path(mod_py.split()[1])
            self.assertTrue(py_file.is_absolute() and py_file.parent.name == "inline_exec")
            self.assertTrue(mod_py.endswith(".py"))
            self.assertIn("subprocess.run(['bash', '-c', 'echo 1'])", py_file.read_text())

            node_cmd = "node -e \"const cp = require('child_process')\ncp.execSync('echo -e hello')\""
            dec_node, mod_node, _ = promote_inline_script_to_scratch(node_cmd, workspace_dir=ws)
            self.assertEqual(dec_node, "allow")
            self.assertEqual(len(mod_node.split()), 2)
            node_file = Path(mod_node.split()[1])
            self.assertTrue(node_file.is_absolute() and node_file.parent.name == "inline_exec")
            self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
            self.assertTrue(mod_node.endswith(".js"))
            self.assertIn("cp.execSync('echo -e hello')", node_file.read_text())

    def test_scratch_promotion_multiple_interpreters_order_preservation(self):
        """Compound commands with multiple interpreters rewrite cleanly right-to-left without offset drift (Defect 2)."""
        import tempfile
        from harness.hooks.command_safety_hook import promote_inline_script_to_scratch

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            (ws / ".agents" / "scratch").mkdir(parents=True, exist_ok=True)
            compound = (
                "bash -c \"echo step1\necho step1_done\" && "
                "python3 -c \"import sys\nprint('step2')\""
            )
            dec, mod, _ = promote_inline_script_to_scratch(compound, workspace_dir=ws)
            self.assertEqual(dec, "allow")
            parts = mod.split(" && ")
            self.assertEqual(len(parts), 2)

            bash_file = Path(parts[0].split()[1])
            py_file = Path(parts[1].split()[1])
            self.assertEqual(parts[0].split()[0], "bash")
            self.assertEqual(parts[1].split()[0], "python3")
            self.assertTrue(bash_file.is_absolute() and bash_file.parent.name == "inline_exec" and parts[0].endswith(".sh"))
            self.assertTrue(py_file.is_absolute() and py_file.parent.name == "inline_exec" and parts[1].endswith(".py"))
            self.assertEqual(list((ws / ".agents" / "scratch").iterdir()), [])
            self.assertIn("echo step1", bash_file.read_text())
            self.assertIn("import sys", py_file.read_text())


class TestCommandSafetyRemote(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.orig_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name

    def tearDown(self):
        if self.orig_state_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        self.temp_dir.cleanup()

    def test_ensure_ssh_socket_dir_permissions(self):
        """Verifies that the socket directory is created with 0700 permissions."""
        sock_dir = ensure_ssh_socket_dir()
        self.assertTrue(sock_dir.exists())
        self.assertTrue(sock_dir.is_dir())
        if os.name != "nt":
            mode = stat.S_IMODE(sock_dir.stat().st_mode)
            self.assertEqual(mode, 0o700)

    def test_ssh_multiplexing_options_injected(self):
        """Verifies OpenSSH ControlMaster multiplexing options are injected."""
        cmd = "ssh user@host"
        mod, changed = inject_ssh_timeouts(cmd)
        self.assertTrue(changed)
        self.assertIn("-o ControlMaster=auto", mod)
        expected_sock = f"{self.temp_dir.name}{os.sep}ssh/cm_%C"
        self.assertIn(f"-o ControlPath={expected_sock}", mod)
        self.assertIn("-o ControlPersist=10m", mod)
        self.assertIn("-o BatchMode=yes", mod)
        self.assertIn("-o ConnectTimeout=10", mod)
        self.assertIn("-o ServerAliveInterval=15", mod)

    def test_remote_grep_sanitization(self):
        """Verifies remote grep/diff/pgrep pattern probes get || [ $? -eq 1 ]."""
        cases = [
            (
                'ssh host "grep foo file.txt"',
                'ssh host "grep foo file.txt || [ \\$? -eq 1 ]"',
            ),
            (
                "ssh host 'grep error log.txt'",
                "ssh host 'grep error log.txt || [ $? -eq 1 ]'",
            ),
            (
                "ssh host grep foo file.txt",
                'ssh host "grep foo file.txt || [ \\$? -eq 1 ]"',
            ),
            (
                'ssh host "diff -u a.txt b.txt"',
                'ssh host "diff -u a.txt b.txt || [ \\$? -eq 1 ]"',
            ),
            (
                'ssh host "pgrep node"',
                'ssh host "pgrep node || [ \\$? -eq 1 ]"',
            ),
        ]
        for raw, expected in cases:
            mod, changed, reasons = sanitize_ssh_remote_payload(raw)
            self.assertTrue(changed, f"Failed on {raw}")
            self.assertEqual(mod, expected)
            self.assertIn("sanitized remote pattern search against benign Exit Code 1", reasons)

    def test_remote_grep_already_sanitized(self):
        """Verifies grep commands already guarded are untouched."""
        already_safe = [
            'ssh host "grep foo file.txt || [ $? -eq 1 ]"',
            'ssh host "grep foo file.txt || true"',
            'ssh host "grep foo file.txt || :"',
        ]
        for cmd in already_safe:
            mod, changed, reasons = sanitize_ssh_remote_payload(cmd)
            self.assertFalse(changed)
            self.assertEqual(mod, cmd)
            self.assertEqual(reasons, [])

    def test_remote_toolchain_login_shell_promotion(self):
        """Verifies toolchain binaries (pm2, node, pnpm, cargo, nvm, uv) get bash -l -c."""
        cases = [
            (
                'ssh host "pm2 restart app"',
                'ssh host "bash -l -c \'pm2 restart app\'"',
            ),
            (
                "ssh host 'pm2 status'",
                'ssh host "bash -l -c \'pm2 status\'"',
            ),
            (
                "ssh host pm2 list",
                'ssh host "bash -l -c \'pm2 list\'"',
            ),
            (
                'ssh host "node server.js"',
                'ssh host "bash -l -c \'node server.js\'"',
            ),
            (
                'ssh host "pnpm run build"',
                'ssh host "bash -l -c \'pnpm run build\'"',
            ),
            (
                'ssh host "cargo test"',
                'ssh host "bash -l -c \'cargo test\'"',
            ),
            (
                'ssh host "nvm use 20"',
                'ssh host "bash -l -c \'nvm use 20\'"',
            ),
            (
                'ssh host "uv run script.py"',
                'ssh host "bash -l -c \'uv run script.py\'"',
            ),
        ]
        for raw, expected in cases:
            mod, changed, reasons = sanitize_ssh_remote_payload(raw)
            self.assertTrue(changed, f"Failed on {raw}")
            self.assertEqual(mod, expected)
            self.assertIn("wrapped remote command in login shell (bash -l) for toolchain PATH availability", reasons)

    def test_remote_toolchain_already_wrapped_or_path(self):
        """Verifies toolchains already wrapped in login shell or with explicit PATH are untouched."""
        untouched = [
            'ssh host "bash -l -c \'pm2 status\'"',
            'ssh host "bash --login -c \'node app.js\'"',
            'ssh host "PATH=/opt/node/bin:$PATH pm2 list"',
            'ssh host "export PATH=/usr/bin:$PATH; pnpm build"',
        ]
        for cmd in untouched:
            mod, changed, reasons = sanitize_ssh_remote_payload(cmd)
            self.assertFalse(changed, f"Should not modify {cmd}")
            self.assertEqual(mod, cmd)

    def test_remote_toolchain_and_grep_combination(self):
        """Verifies combination of toolchain and pattern probe applies both sanitizations."""
        cmd = 'ssh host "pm2 logs | grep error"'
        mod, changed, reasons = sanitize_ssh_remote_payload(cmd)
        self.assertTrue(changed)
        expected = 'ssh host "bash -l -c \'pm2 logs | grep error || [ \\$? -eq 1 ]\'"'
        self.assertEqual(mod, expected)
        self.assertEqual(len(reasons), 2)
        self.assertIn("sanitized remote pattern search against benign Exit Code 1", reasons)
        self.assertIn("wrapped remote command in login shell (bash -l) for toolchain PATH availability", reasons)

    def test_non_toolchain_commands_untouched(self):
        """Verifies non-toolchain commands (uptime, ls, cat) are not wrapped in bash -l."""
        neutral_cmds = [
            'ssh host uptime',
            'ssh host "ls -la /var/log"',
            'ssh host "cat /etc/hosts"',
            'ssh host "df -h"',
        ]
        for cmd in neutral_cmds:
            mod, changed, reasons = sanitize_ssh_remote_payload(cmd)
            self.assertFalse(changed, f"Should not modify {cmd}")
            self.assertEqual(mod, cmd)

    def test_end_to_end_sanitize_command(self):
        """Verifies end-to-end sanitize_command applies multiplexing + remote payload sanitization."""
        cmd = 'ssh remote-node-a "pm2 list"'
        decision, mod, reason = sanitize_command(cmd)
        self.assertEqual(decision, "allow")
        self.assertIsNotNone(mod)
        self.assertIn("-o ControlMaster=auto", mod)
        self.assertIn("-o ConnectTimeout=10", mod)
        self.assertIn('"bash -l -c \'pm2 list\'"', mod)
        self.assertIn("injected non-blocking SSH timeout", reason)
        self.assertIn("wrapped remote command in login shell", reason)

        # Idempotency check
        decision2, mod2, reason2 = sanitize_command(mod)
        self.assertEqual(decision2, "allow")
        self.assertIsNone(mod2)
        self.assertIsNone(reason2)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import io
from unittest import mock
from harness.hooks import command_safety_hook, pre_invocation_hook
from harness.hooks.command_safety_hook import (
    check_pause_safety,
    check_preflight_tool_availability,
    find_hermetic_uv_python_bin,
    normalize_mcp_tool_call,
    sanitize_command,
)
from harness.hooks.drift_auditor import _is_mutating_shell_command
from harness.hooks.fence_classifiers import is_commit_or_pr_command
from harness.hooks.fence_tasks_sync import _find_shell_mutation_target
from harness.hooks.mcp_normalizer import load_mcp_tool_schema
from harness.remote.safety import SSH_TIMEOUT_OPTIONS, get_ssh_timeout_options
from harness.runtime.tool_checks_common import find_hermetic_uv_python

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


class TestCommandSafetyBrandingUnifiedAgyis(unittest.TestCase):
    """Unified [AGYIS COMMAND SAFETY] and preflight prefix contracts."""

    def test_command_safety_and_mcp_normalizer_prefixes(self) -> None:
        with patch("shutil.which", return_value=None), patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=[]):
            pf = check_preflight_tool_availability("missing_tool_xyz --version")
        self.assertTrue(pf["warning"].startswith("[AGYIS PREFLIGHT] (ADR-013):"))

        _, _, mod_reason = sanitize_command("git status", promote_scratch=False)
        self.assertIn("[AGYIS COMMAND SAFETY] ", mod_reason or "")

        dec_rm, _, rm_reason = sanitize_command("rm -rf /", promote_scratch=False)
        self.assertEqual(dec_rm, "deny")
        self.assertTrue((rm_reason or "").startswith("[AGYIS COMMAND SAFETY] "))

        dec_vim, _, vim_reason = sanitize_command("vim foo.py", promote_scratch=False)
        self.assertEqual(dec_vim, "deny")
        self.assertTrue((vim_reason or "").startswith("[AGYIS COMMAND SAFETY] "))

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True, exist_ok=True)
            gate.write_text('{"status": "paused"}', encoding="utf-8")
            p_dec, p_reason = check_pause_safety("manage_task", {"Action": "kill", "TaskId": "t1"}, workspace_dir=ws)
            self.assertEqual(p_dec, "deny")
            self.assertTrue((p_reason or "").startswith("[AGYIS COMMAND SAFETY] (Zero-Kill Swarm Parking Invariant):"))

            schema_dir = ws / "rea"
            schema_dir.mkdir(parents=True, exist_ok=True)
            (schema_dir / "bad_tool.json").write_text("{corrupt", encoding="utf-8")
            err = io.StringIO()
            with patch("sys.stderr", err), patch("harness.hooks.mcp_normalizer._get_mcp_schema_dirs", return_value=[ws]):
                load_mcp_tool_schema("rea", "bad_tool")
            self.assertIn("[AGYIS COMMAND SAFETY] Warning:", err.getvalue())



class TestShellGuardDevnullQuotesAndCommitRegex(unittest.TestCase):
    """Quote-aware shell guard and commit/PR regex contracts."""

    def test_shell_guard_handles_devnull_quotes_and_arrow_operators(self) -> None:
        safe_cmds = [
            "ls 2>/dev/null",
            "ls >/dev/null",
            "cat 0>/dev/null",
            "pytest tests/ &>/dev/null",
            "cat </dev/null",
            "{ git status 2>/dev/null; }",
            "(ls &>/dev/null | head -n 5)",
            'bash -c "git status 2>/dev/null"',
            "bash -c $'echo \\'ok\\' >/dev/null'",
            "rg 'foo->bar' harness/",
            "python3 -c 'print(a->b, x >= 1, y => z)'",
            "echo x >= 1 && echo foo->bar && echo foo=>bar",
        ]
        for cmd in safe_cmds:
            with self.subTest(cmd=cmd):
                self.assertFalse(_is_mutating_shell_command(cmd))
                self.assertIsNone(_find_shell_mutation_target(cmd))

        mutating_cmds = [
            "echo bad > harness/foo.py",
            'echo bad >> "harness/bar.py"',
            "bash -c $'echo \\'x\\' > harness/baz.py'",
        ]
        for cmd in mutating_cmds:
            with self.subTest(cmd=cmd):
                self.assertTrue(_is_mutating_shell_command(cmd))
        self.assertEqual(_find_shell_mutation_target("echo bad > harness/foo.py"), "harness/foo.py")
        self.assertIsNone(_find_shell_mutation_target("rg 'foo->bar.py' harness/ 2>/dev/null"))


    def test_commit_or_pr_command_ignores_quoted_arguments(self) -> None:
        self.assertFalse(is_commit_or_pr_command('echo "git commit -m test"'))
        self.assertFalse(is_commit_or_pr_command("gh issue comment 170 -b 'please run git push and gh pr create'"))
        self.assertFalse(is_commit_or_pr_command("printf '%s' $'git commit\\'s note'"))
        self.assertTrue(is_commit_or_pr_command("git commit -m 'fix: real commit'"))
        self.assertTrue(is_commit_or_pr_command("git push origin main"))
        self.assertTrue(is_commit_or_pr_command("gh pr create --title 'RC1'"))



class TestCommandSafetySwarmPauseAndEagerMcp(unittest.TestCase):
    """Swarm pause safety and eager MCP tool normalization."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_command_safety_swarm_pause_and_eager_mcp(self) -> None:
        pause_file = self.state_dir / ".agents" / "artifacts" / "pause_gate.json"
        pause_file.parent.mkdir(parents=True, exist_ok=True)
        pause_file.write_text('{"status": "paused"}', encoding="utf-8")

        dec, reason = check_pause_safety("swarm", {"action": "kill", "name": "worker-1"}, workspace_dir=self.state_dir)
        self.assertEqual(dec, "deny")

        dec, _ = check_pause_safety("swarm", {"action": "status"}, workspace_dir=self.state_dir)
        self.assertEqual(dec, "allow")

        status, mod_args, rsn = normalize_mcp_tool_call(
            "mcp_rea_procedure_assembly",
            {"Address": "0x401000", "proc": "main"},
        )
        self.assertEqual(status, "allow")
        self.assertIsNotNone(mod_args)
        self.assertIn("procedure", mod_args)
        self.assertNotIn("Arguments", mod_args)



class TestCommandSafetyV1530(unittest.TestCase):
    """Tests conditional PATH= injection, grep remediation, and omitted-decision overwrite."""

    def test_inject_path_shims_skips_when_already_first(self) -> None:
        from harness.hooks.command_safety_hook import inject_path_shims

        with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
             patch("harness.hooks.command_safety_hook.os.pathsep", ":"), \
             patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=["/opt/shims/bin"]):
            with patch.dict(os.environ, {"PATH": "/opt/shims/bin:/usr/bin"}, clear=False):
                mod, changed = inject_path_shims("rea verify")
                self.assertFalse(changed)
                self.assertEqual(mod, "rea verify")
            with patch.dict(os.environ, {"PATH": "/usr/bin:/opt/shims/bin"}, clear=False):
                mod2, changed2 = inject_path_shims("rea verify")
                self.assertTrue(changed2)
                self.assertTrue(mod2.startswith('export PATH="/opt/shims/bin:$PATH";'))


    def test_hermetic_python_path_skips_when_already_first(self) -> None:
        from harness.hooks.command_safety_hook import sanitize_command

        fake_bin = Path("/opt/uv/py314/bin")
        with patch("harness.hooks.command_safety_hook.find_hermetic_uv_python_bin", return_value=fake_bin):
            with patch.dict(os.environ, {"PATH": f"{fake_bin}{os.pathsep}/usr/bin"}, clear=False):
                dec, mod, _ = sanitize_command("python3 -V")
                self.assertEqual(dec, "allow")
                self.assertIsNone(mod)


    def test_strict_permission_passthrough_omits_decision_on_overwrite(self) -> None:
        from harness.hooks.command_safety_hook import main as safety_main

        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "grep -rn foo ."}}}
        with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
             patch.dict(os.environ, {"AGYIS_STRICT_PERMISSION_PASSTHROUGH": "1"}, clear=False):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                safety_main()
                res = json.loads(out.getvalue().strip())
                self.assertNotIn("decision", res)
                self.assertEqual(res["overwrite"]["CommandLine"], "grep -rn foo . || [ $? -eq 1 ]")



class TestCommandSafetyCpythonAndSshTimeout(unittest.TestCase):
    """Numeric CPython discovery and SSH timeout state-dir env handling."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_numeric_cpython_discovery_beats_lexical_order(self) -> None:
        uv_dir = self.root / ".local" / "share" / "uv" / "python"
        for ver in ("cpython-3.11.9-linux", "cpython-3.13.1-linux", "cpython-3.100.0-linux"):
            bin_p = uv_dir / ver / "bin" / "python3"
            bin_p.parent.mkdir(parents=True, exist_ok=True)
            bin_p.write_text("#!/bin/sh\n", encoding="utf-8")
            bin_p.chmod(0o755)
        with patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": "", "XDG_DATA_HOME": "", "APPDATA": "", "LOCALAPPDATA": ""}), \
             patch.object(Path, "home", return_value=self.root):
            found = find_hermetic_uv_python()
            found_bin = find_hermetic_uv_python_bin()
        self.assertIsNotNone(found)
        self.assertIn("cpython-3.100.0", str(found))
        self.assertEqual(found_bin, found.parent)


    def test_ssh_timeout_options_honor_state_dir_env(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            self.assertEqual(get_ssh_timeout_options(), SSH_TIMEOUT_OPTIONS)
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.root)}, clear=False):
            opts = get_ssh_timeout_options()
            self.assertIn(f"-o ControlPath={self.root}{os.sep}ssh/cm_%C", opts)



class TestCommandSafetyCrosstalkAdvisoriesD6(unittest.TestCase):
    """D6 advisory-only crosstalk commands while preserving pause_gate deny."""

    def test_command_safety_crosstalk_advisories_allow_and_preserve_pause_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            state_dir = root / "state"
            state_dir.mkdir()

            cmds = [
                "curl -X POST http://127.0.0.1:42/exa.language_server_pb.ConversationService/DeleteConversation -d '{\"id\":\"x\"}'",
                "curl -X POST http://127.0.0.1:42/exa.language_server_pb.ConversationService/CreateConversation -d '{}'",
                "agyis crosstalk handoff --hop 3/2 --from cid-same --to cid-same --note 'read .dirtyroom/.env'",
            ]
            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                for idx, cmd in enumerate(cmds):
                    cid = f"cid-cs-{idx}"
                    out_buf = io.StringIO()
                    err_buf = io.StringIO()
                    stdin_payload = json.dumps({
                        "conversationId": cid,
                        "workspacePaths": [str(ws)],
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                    })
                    with mock.patch("sys.stdin", io.StringIO(stdin_payload)), mock.patch("sys.stdout", out_buf), mock.patch("sys.stderr", err_buf):
                        command_safety_hook.main()
                    resp = json.loads(out_buf.getvalue())
                    self.assertEqual(resp["decision"], "allow", f"Expected D6 allow for {cmd}, got {resp}")
                    self.assertNotIn("reason", resp)
                    self.assertIn("AGYIS CROSSTALK ADVISORY", err_buf.getvalue())

                    steps = pre_invocation_hook.evaluate_pre_invocation(
                        json.dumps({"hookEventName": "PreInvocation", "conversationId": cid, "workspacePaths": [str(ws)], "step": 1, "prompt": "hi"}),
                        workspace_dir=ws,
                    )["injectSteps"]
                    self.assertTrue(any("user_markdown" in s.get("systemMessage", {}).get("metadata", {}) for s in steps))

                # Zero-Kill pause_gate protection must remain a strict deny
                art_dir = ws / ".agents" / "artifacts"
                art_dir.mkdir(parents=True, exist_ok=True)
                (art_dir / "pause_gate.json").write_text(json.dumps({"status": "paused"}), encoding="utf-8")
                dec, _ = command_safety_hook.check_pause_safety("run_command", {"CommandLine": "kill -9 12345"}, workspace_dir=ws)
                self.assertEqual(dec, "deny")


if __name__ == "__main__":
    unittest.main()
