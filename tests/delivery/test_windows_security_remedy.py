# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for Windows security & correctness remediation."""

from __future__ import annotations

import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import typing
import unittest
from unittest.mock import patch

import pytest
from harness.code.lsp_bridge import _WinPipeReader

pytestmark = pytest.mark.unit
from harness.delivery.bin_launcher import install_launchers
from harness.harmonize.workspace_steps import archive_legacy_agent_dir
from harness.hooks.command_safety_hook import sanitize_command, sanitize_run_command_args
from harness.mutation.probe_safety import run_targeted_test_cmd
from harness.re import daemon as re_daemon
from harness.re.daemon_worker import kill_process_group_safe
from harness.release.plugin_validate import run_agy_plugin_validate
from harness.runtime.tool_checks import _is_windows_agyis_binary
from harness.utils import fs_links
from harness.utils.file_lock import is_lock_file_held


class TestWindowsSecurityRemedy(unittest.TestCase):
    """Regression suite covering security, quoting, CRLF, typing, and locking fixes."""

    def test_resolve_git_symlink_stub_rejects_absolute_and_traversal_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp)
            secret = outer / "outside.txt"
            secret.write_text("sensitive", encoding="utf-8")

            root = outer / "repo"
            (root / "harness" / "hooks").mkdir(parents=True)
            valid_target = root / "harness" / "hooks" / "hooks.json"
            valid_target.write_text('{"ok": true}\n', encoding="utf-8")

            valid_stub = root / "hooks.json"
            valid_stub.write_text("harness/hooks/hooks.json", encoding="utf-8")
            self.assertEqual(
                fs_links.resolve_git_symlink_stub(valid_stub, base_dir=root),
                valid_target,
            )

            rejected_payloads = [
                "../outside.txt",
                "..\\outside.txt",
                "harness/../../outside.txt",
                "harness/hooks/hooks.json\x00extra",
                str(secret.resolve()),
                "/etc/passwd",
                r"C:\Windows\win.ini",
                "C:outside.txt",
                r"\\server\share\secret.txt",
            ]
            for idx, payload in enumerate(rejected_payloads):
                stub_file = root / f"bad_stub_{idx}"
                stub_file.write_text(payload, encoding="utf-8")
                with self.subTest(payload=payload):
                    self.assertEqual(
                        fs_links.resolve_git_symlink_stub(stub_file, base_dir=root),
                        stub_file,
                    )

            # Nested stub (.agents/skills/X -> ../../harness/skills/X) resolves relative to path.parent
            nested_target = root / "harness" / "skills" / "demo_skill"
            nested_target.mkdir(parents=True)
            nested_stub = root / ".agents" / "skills" / "demo_skill"
            nested_stub.parent.mkdir(parents=True)
            nested_stub.write_text("../../harness/skills/demo_skill", encoding="utf-8")
            self.assertEqual(
                fs_links.resolve_git_symlink_stub(nested_stub, base_dir=root),
                nested_target,
            )

            # Nested stub escaping repo root is rejected even when base_dir=root
            escape_stub = root / ".agents" / "skills" / "escape"
            escape_stub.write_text("../../../outside.txt", encoding="utf-8")
            self.assertEqual(
                fs_links.resolve_git_symlink_stub(escape_stub, base_dir=root),
                escape_stub,
            )

    def test_git_resolve_head_oid_rejects_absolute_and_non_refs(self) -> None:
        from harness.utils.git import resolve_head_oid

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            git_dir = repo / ".git"
            git_dir.mkdir(parents=True)
            fake_oid = "a" * 40
            outside = Path(tmp) / "outside_ref"
            outside.write_text(fake_oid + "\n", encoding="utf-8")

            for bad_ref in (str(outside.resolve()), "/etc/passwd", "refs/../HEAD", "HEAD"):
                (git_dir / "HEAD").write_text(f"ref: {bad_ref}\n", encoding="utf-8")
                with self.subTest(bad_ref=bad_ref):
                    self.assertIsNone(resolve_head_oid(repo))

            good_ref = git_dir / "refs" / "heads" / "main"
            good_ref.parent.mkdir(parents=True)
            good_ref.write_text(fake_oid + "\n", encoding="utf-8")
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            self.assertEqual(resolve_head_oid(repo), fake_oid.encode("ascii"))

    def test_fs_links_type_hints_resolve_without_name_error(self) -> None:
        for fn in (
            fs_links.is_junction,
            fs_links.is_link_or_junction,
            fs_links.unlink_link_or_junction,
            fs_links.same_link_target,
            fs_links.create_platform_link,
            fs_links.resolve_git_symlink_stub,
            fs_links.resolve_distributable_item,
        ):
            with self.subTest(func=fn.__name__):
                hints = typing.get_type_hints(fn)
                self.assertIn("return", hints)

    def test_bin_launcher_windows_cmd_shim_uses_single_crlf_without_double_cr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            src_dir = root / "src"
            tgt_dir = root / "plugin"
            src_dir.mkdir()
            tgt_dir.mkdir()

            with patch("harness.delivery.bin_launcher.sys.platform", "win32"):
                install_launchers(bin_dir, [], src_dir, tgt_dir)

            cmd_bytes = (bin_dir / "agyis.cmd").read_bytes()
            self.assertIn(b"\r\n", cmd_bytes)
            self.assertNotIn(b"\r\r\n", cmd_bytes)
            self.assertIn(b"%~dp0agyis", cmd_bytes)

            py_bytes = (bin_dir / "agyis").read_bytes()
            self.assertNotIn(b"\r\r\n", py_bytes)

    def test_command_safety_set_location_literal_path_and_gh_pager_on_windows(self) -> None:
        with patch("harness.hooks.command_safety_hook.sys.platform", "win32"):
            cleaned, modified, _ = sanitize_run_command_args(
                {"Cwd": "C:\\Users\\o'connor\\repo$(whoami)", "CommandLine": "pytest -q"}
            )
            self.assertTrue(modified)
            self.assertEqual(
                cleaned["CommandLine"],
                "Set-Location -LiteralPath 'C:\\Users\\o''connor\\repo$(whoami)' -ErrorAction Stop; pytest -q",
            )

            cleaned_only, mod_only, _ = sanitize_run_command_args({"cwd": "D:\\work\\a'b"})
            self.assertTrue(mod_only)
            self.assertEqual(
                cleaned_only["CommandLine"],
                "Set-Location -LiteralPath 'D:\\work\\a''b' -ErrorAction Stop",
            )

            dec_gh, mod_gh, _ = sanitize_command("gh pr list --limit 5")
            self.assertEqual(dec_gh, "allow")
            self.assertEqual(mod_gh, "$env:GH_PAGER=''; gh pr list --limit 5")

            dec_git, mod_git, _ = sanitize_command("git log -n 1")
            self.assertEqual(dec_git, "allow")
            self.assertEqual(mod_git, "$env:PAGER='cat'; $env:GIT_PAGER='cat'; git log -n 1")

            dec_both, mod_both, _ = sanitize_command("git status; gh pr view")
            self.assertEqual(dec_both, "allow")
            self.assertEqual(
                mod_both,
                "$env:PAGER='cat'; $env:GIT_PAGER='cat'; $env:GH_PAGER=''; git status; gh pr view",
            )

    def test_file_lock_is_lock_file_held_returns_false_for_directory_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            subdir = base / "not_a_file.lock"
            subdir.mkdir()
            self.assertFalse(is_lock_file_held(subdir))
            self.assertFalse(is_lock_file_held(base / "nonexistent.lock"))

    def test_re_daemon_kill_process_group_safe_noop_on_self_and_invalid_pgid(self) -> None:
        kill_process_group_safe(0, signal.SIGTERM)
        kill_process_group_safe(-1, signal.SIGTERM)
        kill_process_group_safe(None, signal.SIGTERM)
        kill_process_group_safe(os.getpid(), signal.SIGTERM)

        killed_groups: list[tuple[int, int]] = []
        with patch.object(os, "getpgrp", lambda: 1000, create=True), \
             patch.object(os, "killpg", lambda pgid, sig: killed_groups.append((pgid, sig)), create=True):
            kill_process_group_safe(1000, signal.SIGTERM)
            kill_process_group_safe(2000, signal.SIGTERM)
        self.assertEqual(killed_groups, [(2000, signal.SIGTERM)])

        # Partial POSIX surface (getpgrp present, killpg absent) falls back to os.kill safely
        killed_pids: list[tuple[int, int]] = []
        orig_killpg = getattr(os, "killpg", None)
        with patch.object(os, "getpgrp", lambda: 1000, create=True), \
             patch("os.kill", side_effect=lambda pid, sig: killed_pids.append((pid, sig))):
            if orig_killpg is None:
                kill_process_group_safe(2000, signal.SIGTERM)
                self.assertEqual(killed_pids, [(2000, signal.SIGTERM)])

    def test_re_daemon_stop_sends_hard_signal_to_child_pgid_when_unterminated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = root / "logs"
            logs.mkdir()
            (logs / "rea_daemon.pid").write_text("42424\n", encoding="utf-8")
            (logs / "rea_daemon_status.json").write_text('{"child_pgid": 42425}\n', encoding="utf-8")
            sent_groups: list[tuple[object, int]] = []
            with patch.object(re_daemon, "_is_pid_alive", return_value=True), \
                 patch.object(re_daemon, "_kill_process_group_safe", side_effect=lambda p, s: sent_groups.append((p, s))), \
                 patch("os.kill"):
                res = re_daemon.stop_daemon(root=root, timeout=0.0)
            self.assertTrue(res["stopped"])
            hard_sig = getattr(signal, "SIGKILL", signal.SIGTERM)
            self.assertEqual(sent_groups, [(42425, signal.SIGTERM), (42425, hard_sig)])

    def test_windows_agyis_binary_probe_caps_read_at_two_mib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            small_exe = Path(tmp) / "small" / "agyis.exe"
            small_exe.parent.mkdir()
            small_exe.write_bytes(b"MZ" + b"\x00" * 64 + b"harness.cli")
            self.assertTrue(_is_windows_agyis_binary(str(small_exe)))

            exact_exe = Path(tmp) / "exact" / "agyis.exe"
            exact_exe.parent.mkdir()
            marker = b"harness.cli"
            exact_exe.write_bytes(b"MZ" + b"\x00" * (2 * 1024 * 1024 - 2 - len(marker)) + marker)
            self.assertTrue(_is_windows_agyis_binary(str(exact_exe)))

            oversized_exe = Path(tmp) / "big" / "agyis.exe"
            oversized_exe.parent.mkdir()
            oversized_exe.write_bytes(b"MZ" + b"\x00" * (2 * 1024 * 1024 + 32) + b"harness.cli")
            self.assertFalse(_is_windows_agyis_binary(str(oversized_exe)))

    def test_harmonize_archive_manifest_and_tar_use_posix_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            legacy_dir = ws / ".agent"
            rule = legacy_dir / "rules" / "security.md"
            rule.parent.mkdir(parents=True)
            rule.write_text("# Security\n", encoding="utf-8")

            tarball, manifest, _, modified = archive_legacy_agent_dir(
                ws, legacy_dir, archive_dir=None, dry_run=False
            )
            self.assertTrue(modified)
            self.assertTrue(tarball.is_file())
            self.assertIn("rules/security.md", manifest["digests"])
            self.assertNotIn("rules\\security.md", manifest["digests"])
            with tarfile.open(tarball, "r:gz") as tf:
                names = tf.getnames()
            self.assertIn(".agent/rules/security.md", names)

    def test_lsp_win_pipe_reader_queue_is_bounded_and_emits_eof(self) -> None:
        reader = _WinPipeReader.__new__(_WinPipeReader)
        reader._closed = threading.Event()
        reader._q = queue.Queue(maxsize=2)
        self.assertEqual(_WinPipeReader._MAX_QUEUE_ITEMS, 2048)

        # Backpressure: filling past maxsize blocks instead of dropping JSON-RPC bytes.
        reader._enqueue(b"first")
        reader._enqueue(b"second")
        self.assertEqual(reader._q.qsize(), 2)
        done = threading.Event()

        def _push_third() -> None:
            reader._enqueue(b"third")
            done.set()

        producer = threading.Thread(target=_push_third, daemon=True)
        producer.start()
        self.assertFalse(done.wait(timeout=0.15))
        self.assertEqual(reader._q.get_nowait(), b"first")
        self.assertTrue(done.wait(timeout=1.0))
        self.assertEqual(reader._q.get_nowait(), b"second")
        self.assertEqual(reader._q.get_nowait(), b"third")

        # close() unblocks a producer waiting on a full queue without leaking threads.
        reader._enqueue(b"a")
        reader._enqueue(b"b")
        unblocked = threading.Event()
        blocker = threading.Thread(target=lambda: (reader._enqueue(b"c"), unblocked.set()), daemon=True)
        blocker.start()
        self.assertFalse(unblocked.wait(timeout=0.15))
        reader.close()
        self.assertTrue(unblocked.wait(timeout=1.0))

        r_fd, w_fd = os.pipe()
        try:
            pipe_reader = _WinPipeReader(r_fd)
            os.write(w_fd, b"ping")
            os.close(w_fd)
            w_fd = -1
            deadline = time.monotonic() + 2.0
            chunks: list[bytes] = []
            saw_eof = False
            while time.monotonic() < deadline:
                chunk = pipe_reader.read(deadline)
                if chunk is None:
                    saw_eof = True
                    break
                if chunk:
                    chunks.append(chunk)
            self.assertEqual(b"".join(chunks), b"ping")
            self.assertTrue(saw_eof)
        finally:
            if w_fd >= 0:
                os.close(w_fd)
            os.close(r_fd)

    def test_fleet_supervisor_timeout_terminates_before_closing_stdout(self) -> None:
        from harness.commands import fleet_board

        events: list[str] = []
        stop_read = threading.Event()

        class _FakeStdin:
            def write(self, _data: str) -> int:
                return len(_data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                events.append("stdin.close")

        class _FakeStdout:
            def fileno(self) -> int:
                return 0

            def readline(self) -> str:
                stop_read.wait(timeout=2.0)
                return ""

            def close(self) -> None:
                events.append("stdout.close")

        class _FakeProc:
            pid = 424242
            returncode: int | None = None

            def __init__(self) -> None:
                self.stdin = _FakeStdin()
                self.stdout = _FakeStdout()

            def poll(self) -> int | None:
                return self.returncode

            def terminate(self) -> None:
                events.append("proc.terminate")
                self.returncode = -15
                stop_read.set()

            def wait(self, timeout: float | None = None) -> int:
                events.append("proc.wait")
                return self.returncode if self.returncode is not None else -15

        fake_proc = _FakeProc()
        with patch.object(fleet_board, "_SUPERVISOR_READY_TIMEOUT_SEC", 0.05), \
             patch("subprocess.Popen", return_value=fake_proc), \
             patch("harness.commands.fleet_board.sys.platform", "win32"):
            res = fleet_board._spawn_detached_stream_supervisor({"fleet_id": "test"})
        self.assertFalse(res["ok"])
        self.assertIn("proc.terminate", events)
        self.assertIn("stdout.close", events)
        self.assertLess(events.index("proc.terminate"), events.index("stdout.close"))

    def test_create_platform_link_junction_fallback_uses_powershell(self) -> None:
        if sys.platform != "win32":
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target_dir"
            target.mkdir()
            (target / "marker.txt").write_text("ok", encoding="utf-8")
            link = root / "link_dir"
            with patch.object(Path, "symlink_to", side_effect=OSError("no symlink privilege")):
                kind = fs_links.create_platform_link(link, target)
            self.assertEqual(kind, "junction")
            self.assertTrue(fs_links.is_junction(link))
            self.assertEqual((link / "marker.txt").read_text(encoding="utf-8"), "ok")
            fs_links.unlink_link_or_junction(link)
            self.assertTrue((target / "marker.txt").is_file())

    def test_probe_safety_preserves_non_python_binaries_on_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_targeted_test_cmd("git --version", dict(os.environ), Path(tmp), timeout=10.0)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("git version", proc.stdout.lower())

    def test_plugin_validate_stages_only_on_win32_with_stubs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "harness" / "hooks").mkdir(parents=True)
            (root / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
            (root / "harness" / "hooks" / "hooks.json").write_text('{"a":{}}\n', encoding="utf-8")
            (root / "hooks.json").write_text("harness/hooks/hooks.json", encoding="utf-8")

            seen_roots: list[Path] = []

            def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
                seen_roots.append(Path(cmd[3]))
                return subprocess.CompletedProcess(cmd, 0, stdout='{"findings":[]}', stderr="")

            with patch("harness.release.plugin_validate.shutil.which", return_value="agy"), \
                 patch("harness.release.plugin_validate.subprocess.run", side_effect=_fake_run):
                with patch("harness.release.plugin_validate.sys.platform", "win32"):
                    res_win_stub = run_agy_plugin_validate(root)
                with patch("harness.release.plugin_validate.sys.platform", "linux"):
                    res_linux_stub = run_agy_plugin_validate(root)

                # Replace stub with real JSON file so no stubs remain
                (root / "hooks.json").write_text('{"a":{}}\n', encoding="utf-8")
                with patch("harness.release.plugin_validate.sys.platform", "win32"):
                    res_win_no_stub = run_agy_plugin_validate(root)

            self.assertEqual(res_win_stub["status"], "PASS")
            self.assertEqual(res_linux_stub["status"], "PASS")
            self.assertEqual(res_win_no_stub["status"], "PASS")
            self.assertNotEqual(seen_roots[0].resolve(), root.resolve())
            self.assertFalse(seen_roots[0].exists())
            self.assertEqual(seen_roots[1].resolve(), root.resolve())
            self.assertEqual(seen_roots[2].resolve(), root.resolve())

    def test_windows_pytest_fallback_and_unittest_cmd_avoid_single_quotes(self) -> None:
        from harness.discovery_py_imports import (
            _quote_shell_arg,
            build_unittest_cmd,
            resolve_runnable_pytest_fallback_cmd,
        )
        from harness.mutation.probe_safety import _parse_targeted_test_segments

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tests_dir = root / "tests"
            tests_dir.mkdir()
            sample = tests_dir / "test_sample.py"
            sample.write_text("import unittest\n", encoding="utf-8")

            py_exe = r"C:\Program Files\Python314\python.exe"
            with patch("harness.discovery_py_imports.sys.platform", "win32"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None):
                fallback_cmd = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable=py_exe,
                )
            self.assertNotIn("'", fallback_cmd)
            self.assertIn(f'"{py_exe}" -m unittest', fallback_cmd)
            self.assertIn("tests/test_sample.py", fallback_cmd)

            # Space-free Windows executable is double-quoted and round-trips through probe_safety parser
            py_exe_nospace = r"C:\Users\dev\python.exe"
            with patch("harness.discovery_py_imports.sys.platform", "win32"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None):
                nospace_cmd = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable=py_exe_nospace,
                )
            self.assertIn(f'"{py_exe_nospace}" -m unittest', nospace_cmd)
            self.assertEqual(
                _parse_targeted_test_segments(nospace_cmd),
                [[py_exe_nospace, "-m", "unittest", "tests/test_sample.py"]],
            )

            # cmd.exe metacharacters are double-quoted on win32
            with patch("harness.discovery_py_imports.sys.platform", "win32"):
                self.assertEqual(_quote_shell_arg("tests/R&D/test_a.py"), '"tests/R&D/test_a.py"')
                self.assertEqual(_quote_shell_arg("tests/a(1)/test_a.py"), '"tests/a(1)/test_a.py"')
                for bad in ("tests/%VAR%/test_a.py", 'tests/a"b/test_a.py', "tests/a\nb/test_a.py"):
                    with self.assertRaises(ValueError):
                        _quote_shell_arg(bad)

            # Fail-closed: unsafe cmd.exe chars in python_executable return segment untouched
            with patch("harness.discovery_py_imports.sys.platform", "win32"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None):
                for bad_py in (r"C:\bad%VAR%\python.exe", 'C:\\bad"q\\python.exe', "C:\\bad\nline\\python.exe"):
                    self.assertEqual(
                        resolve_runnable_pytest_fallback_cmd(
                            "pytest tests/test_sample.py",
                            cwd=root,
                            env={"PATH": ""},
                            python_executable=bad_py,
                        ),
                        "pytest tests/test_sample.py",
                    )

            # .venv/bin/pytest alone is ignored on win32 (falls back to unittest)
            posix_venv_pytest = root / ".venv" / "bin" / "pytest"
            posix_venv_pytest.parent.mkdir(parents=True)
            posix_venv_pytest.write_bytes(b"#!/bin/sh\n")
            with patch("harness.discovery_py_imports.sys.platform", "win32"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None):
                win_ignores_bin = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable=py_exe,
                )
            self.assertIn("-m unittest", win_ignores_bin)
            self.assertNotIn("bin/pytest", win_ignores_bin.replace("\\", "/"))

            # POSIX non-regression: single-quote + os.X_OK enforcement
            with patch("harness.discovery_py_imports.sys.platform", "linux"):
                self.assertEqual(_quote_shell_arg("tests/my dir/test_a.py"), "'tests/my dir/test_a.py'")
            with patch("harness.discovery_py_imports.sys.platform", "linux"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None), \
                 patch("harness.discovery_py_imports.os.access", return_value=False):
                posix_no_exec = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable="/usr/bin/python3",
                )
            self.assertIn("/usr/bin/python3 -m unittest", posix_no_exec)
            with patch("harness.discovery_py_imports.sys.platform", "linux"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None), \
                 patch("harness.discovery_py_imports.os.access", return_value=True):
                posix_exec = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable="/usr/bin/python3",
                )
            self.assertIn(str(posix_venv_pytest), posix_exec)

            venv_pytest = root / ".venv" / "Scripts" / "pytest.exe"
            venv_pytest.parent.mkdir(parents=True)
            venv_pytest.write_bytes(b"")
            with patch("harness.discovery_py_imports.sys.platform", "win32"), \
                 patch("harness.discovery_py_imports.shutil.which", return_value=None):
                venv_cmd = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_sample.py",
                    cwd=root,
                    env={"PATH": ""},
                    python_executable=py_exe,
                )
            self.assertNotIn("'", venv_cmd)
            self.assertIn("pytest.exe", venv_cmd)

            with patch("harness.discovery_py_imports.sys.platform", "win32"):
                ut_spaced = build_unittest_cmd("'tests/my dir/test_sample.py'")
            self.assertNotIn("'", ut_spaced)
            self.assertIn('"tests/my dir"', ut_spaced)


if __name__ == "__main__":
    unittest.main()
