# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic macOS / Darwin compatibility & LaunchAgent verification suite."""

from __future__ import annotations

import ast
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness.delivery.bin_launcher import _build_launcher_content
from harness.discovery_py_imports import _has_shell_metacharacters, resolve_runnable_pytest_fallback_cmd
from harness.mutation.probe_safety import run_targeted_test_cmd
from harness.fleet.ops import keepawake_node
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.status import build_node_probe_command, parse_node_probe_output
from harness.hooks.command_safety_hook import sanitize_command
from harness.hooks.drift_shell_guard import _is_mutating_shell_command
from harness.hooks.resource_semaphore import (
    _parse_macos_vm_stat_available_mb,
    check_memory_guard,
    get_available_ram_mb,
)
from harness.py_bootstrap import _discover_uv_python_candidates, find_python312_executable, maybe_reexec_python312
from harness.remote.triage import RemoteTriage
from harness.runtime.surface_checks import (
    _read_macos_bundle_version,
    detect_antigravity_surface_binaries,
    probe_antigravity_surface_versions,
)
from harness.telemetry.extractor import classify_command
from harness.trajectory.workspace_cid import workspace_matches_text
from harness.utils.launchd import (
    SYNC_LAUNCHD_LABEL,
    UPGRADE_LAUNCHD_LABEL,
    WATCHTOWER_LAUNCHD_LABEL,
    build_launchd_path,
    launchd_agent_status,
    launchd_install_agent,
    launchd_restart_agent,
    launchd_start_agent,
    launchd_stop_agent,
    list_failed_launchd_agents,
    render_launchd_plist,
)
from harness.utils.launchd_services import (
    check_sync_launchd_daemon,
    manage_sync_launchd_service,
    manage_upgrade_launchd_service,
    manage_watchtower_launchd_service,
    render_sync_launchd_plist,
    try_restart_sync_launchd_service,
)
from harness.utils.systemd import is_transient_working_dir

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestMacosLaunchdAndBootstrap(unittest.TestCase):
    """Tests pure-stdlib macOS LaunchAgent plists, lifecycle controls, and Python 3.9 bootstrap."""

    def test_py_bootstrap_is_python39_syntax_safe_and_discovers_uv_python(self) -> None:
        # P1-1: Verify Python 3.9 syntax safety across all bootstrap/entrypoint files
        launcher_src = _build_launcher_content("/tmp/t", "/tmp/s")
        for label, src in (
            ("agyis", (REPO_ROOT / "agyis").read_text(encoding="utf-8")),
            ("generated_launcher", launcher_src),
            ("py_bootstrap.py", (REPO_ROOT / "harness" / "py_bootstrap.py").read_text(encoding="utf-8")),
            ("cli.py", (REPO_ROOT / "harness" / "cli.py").read_text(encoding="utf-8")),
            ("runner.py", (REPO_ROOT / "harness" / "hooks" / "runner.py").read_text(encoding="utf-8")),
            ("fleet_board/launcher.py", (REPO_ROOT / "sidecars" / "fleet_board" / "launcher.py").read_text(encoding="utf-8")),
        ):
            self.assertIsNotNone(ast.parse(src, filename=label, feature_version=(3, 9)))

        # Both ./agyis and generated launcher guard sys.version_info < (3, 12) before importing harness.cli
        agyis_src = (REPO_ROOT / "agyis").read_text(encoding="utf-8")
        self.assertLess(agyis_src.index("maybe_reexec_python312"), agyis_src.index("from harness.cli import main"))
        self.assertLess(launcher_src.index("maybe_reexec_python312"), launcher_src.index("from harness.cli import main"))

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td).resolve()
            if os.name == "nt":
                # POSIX shebang stubs aren't executable on Windows CreateProcess; test candidate discovery directly.
                uv_py = fake_home / ".local" / "share" / "uv" / "python" / "cpython-3.14.0-macos-aarch64-none" / "bin" / "python3"
                uv_py.parent.mkdir(parents=True)
                uv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                self.assertIn(uv_py, _discover_uv_python_candidates(home=fake_home))
                return
            # P1-4: Verify broken uv candidate is skipped in favor of a valid candidate
            bad_uv_py = fake_home / ".local" / "share" / "uv" / "python" / "cpython-3.15.0-macos-aarch64-none" / "bin" / "python3"
            bad_uv_py.parent.mkdir(parents=True)
            bad_uv_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            bad_uv_py.chmod(0o755)
            uv_py = fake_home / ".local" / "share" / "uv" / "python" / "cpython-3.14.0-macos-aarch64-none" / "bin" / "python3"
            uv_py.parent.mkdir(parents=True)
            uv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            uv_py.chmod(0o755)
            found = find_python312_executable(home=fake_home)
            self.assertEqual(found, str(uv_py))

            # Mutant #7 (py_bootstrap.py:36): UV_PYTHON_INSTALL_DIR is consulted only when home is None
            env_uv_dir = fake_home / "env_uv_python"
            env_uv_py = env_uv_dir / "cpython-3.16.0-linux-x86_64-gnu" / "bin" / "python3"
            env_uv_py.parent.mkdir(parents=True)
            env_uv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            env_uv_py.chmod(0o755)
            with patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": str(env_uv_dir), "HOME": str(fake_home)}, clear=False):
                self.assertNotIn(env_uv_py, _discover_uv_python_candidates(home=fake_home))
                self.assertIn(env_uv_py, _discover_uv_python_candidates())

            # P1-4: extra_candidates are verified and respected before uv discovery
            extra_py = fake_home / "bin" / "custom-py313"
            extra_py.parent.mkdir(parents=True)
            extra_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            extra_py.chmod(0o755)
            self.assertEqual(find_python312_executable(home=fake_home, extra_candidates=[extra_py]), str(extra_py))

            # P1-4: os.execv failure returns False cleanly without crashing
            with (
                patch("harness.py_bootstrap.sys.version_info", (3, 9, 6)),
                patch("harness.py_bootstrap.find_python312_executable", return_value=str(uv_py)),
                patch("harness.py_bootstrap.os.execv", side_effect=OSError("bad exec")),
                patch("harness.py_bootstrap.sys.stderr", new_callable=io.StringIO) as err_buf,
                patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("_AGYIS_PY_REEXEC", None)
                self.assertFalse(maybe_reexec_python312())
                self.assertIn("re-exec failed", err_buf.getvalue())

            # Pure-stdlib pytest fallback: venv pytest, python-bin pytest, non-exec skip, unittest fallback (-x -> -f), and pytest-import refusal
            ut_dir = fake_home / "tests"
            ut_dir.mkdir(parents=True)
            ut_test = ut_dir / "test_ut.py"
            ut_test.write_text("import unittest\n", encoding="utf-8")
            pt_test = ut_dir / "test_pt.py"
            pt_test.write_text("import pytest\n", encoding="utf-8")
            with patch("harness.discovery_py_imports.shutil.which", return_value=None):
                self.assertEqual(resolve_runnable_pytest_fallback_cmd("   ", cwd=fake_home), "   ")
                self.assertEqual(
                    resolve_runnable_pytest_fallback_cmd("pytest 'unclosed", cwd=fake_home),
                    "pytest 'unclosed",
                )
                fb_ut_no_ff = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_ut.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_ut_no_ff, "/usr/local/bin/py314 -m unittest tests/test_ut.py")
                fb_missing = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_missing.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_missing, "/usr/local/bin/py314 -m unittest tests/test_missing.py")
                fb_ut = resolve_runnable_pytest_fallback_cmd(
                    "pytest -x tests/test_ut.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_ut, "/usr/local/bin/py314 -m unittest -f tests/test_ut.py")
                fb_pt = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_pt.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_pt, "pytest tests/test_pt.py")
                sib_dir = fake_home / "alt_bin"
                sib_dir.mkdir(parents=True)
                sib_pytest = sib_dir / "pytest"
                sib_pytest.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                sib_pytest.chmod(0o755)
                fb_sib = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_pt.py",
                    cwd=fake_home,
                    python_executable=str(sib_dir / "python3"),
                )
                self.assertEqual(fb_sib, f"{sib_pytest} tests/test_pt.py")
                venv_pytest = fake_home / ".venv" / "bin" / "pytest"
                venv_pytest.parent.mkdir(parents=True)
                venv_pytest.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                venv_pytest.chmod(0o644)
                fb_nonexec = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_ut.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_nonexec, "/usr/local/bin/py314 -m unittest tests/test_ut.py")
                venv_pytest.chmod(0o755)
                fb_venv = resolve_runnable_pytest_fallback_cmd(
                    "pytest tests/test_pt.py",
                    cwd=fake_home,
                    python_executable="/usr/local/bin/py314",
                )
                self.assertEqual(fb_venv, f"{venv_pytest} tests/test_pt.py")

                # P1-2: Shell metacharacters stay untouched even with .venv/bin/pytest present
                for bad_cmd in ("pytest tests/test_ut.py; echo hi", "pytest tests/test_ut.py | cat"):
                    self.assertEqual(
                        resolve_runnable_pytest_fallback_cmd(
                            bad_cmd,
                            cwd=fake_home,
                            python_executable="/usr/local/bin/py314",
                        ),
                        bad_cmd,
                    )
                    with self.assertRaises(ValueError):
                        run_targeted_test_cmd(bad_cmd, env={}, cwd=fake_home, timeout=5.0)

            # P1-1: Directory fallback & refusal (import os, pytest and conftest.py)
            clean_proj = fake_home / "clean_proj"
            ut_only_dir = clean_proj / "ut_only_tests"
            ut_only_dir.mkdir(parents=True)
            (ut_only_dir / "test_ok.py").write_text("import unittest\n", encoding="utf-8")
            # P2-3: env={} must not leak host PATH into shutil.which
            self.assertEqual(
                resolve_runnable_pytest_fallback_cmd(
                    "pytest -x ut_only_tests",
                    cwd=clean_proj,
                    env={},
                    python_executable="/usr/local/bin/py314",
                ),
                "/usr/local/bin/py314 -m unittest discover -s ut_only_tests -f",
            )
            comma_dir = clean_proj / "comma_tests"
            comma_dir.mkdir(parents=True)
            (comma_dir / "test_pt.py").write_text("import os, pytest\n", encoding="utf-8")
            self.assertEqual(
                resolve_runnable_pytest_fallback_cmd(
                    "pytest comma_tests",
                    cwd=clean_proj,
                    env={},
                    python_executable="/usr/local/bin/py314",
                ),
                "pytest comma_tests",
            )
            conf_dir = clean_proj / "conf_tests"
            conf_dir.mkdir(parents=True)
            (conf_dir / "conftest.py").write_text("import os\n", encoding="utf-8")
            (conf_dir / "test_ok.py").write_text("import unittest\n", encoding="utf-8")
            self.assertEqual(
                resolve_runnable_pytest_fallback_cmd(
                    "pytest conf_tests",
                    cwd=clean_proj,
                    env={},
                    python_executable="/usr/local/bin/py314",
                ),
                "pytest conf_tests",
            )
            # P1-1: Nested subdir pytest test refuses; ignored .venv dir is pruned; scan cap refuses
            nested_pt_dir = clean_proj / "nested_pt" / "sub"
            nested_pt_dir.mkdir(parents=True)
            (nested_pt_dir / "test_pt.py").write_text("import pytest\n", encoding="utf-8")
            self.assertEqual(
                resolve_runnable_pytest_fallback_cmd(
                    "pytest nested_pt", cwd=clean_proj, env={}, python_executable="/usr/local/bin/py314",
                ),
                "pytest nested_pt",
            )
            with patch("harness.discovery_py_imports._PYTEST_DIR_SCAN_CAP", 0):
                self.assertEqual(
                    resolve_runnable_pytest_fallback_cmd(
                        "pytest ut_only_tests", cwd=clean_proj, env={}, python_executable="/usr/local/bin/py314",
                    ),
                    "pytest ut_only_tests",
                )
            # P1-2: Direct _has_shell_metacharacters checks + run_targeted_test_cmd rewrite execution
            self.assertTrue(_has_shell_metacharacters("pytest 'unclosed"))
            self.assertFalse(_has_shell_metacharacters('pytest "a;b"'))
            fake_py = str(clean_proj / "isolated_bin" / "python3")
            with (
                patch("harness.mutation.probe_safety.sys.executable", fake_py),
                patch("harness.mutation.probe_safety.subprocess.run") as mock_run,
            ):
                mock_run.return_value = subprocess.CompletedProcess([], 0, stdout="OK\n", stderr="")
                run_targeted_test_cmd("pytest ut_only_tests", env={}, cwd=clean_proj, timeout=5.0)
                self.assertEqual(
                    mock_run.call_args.args[0],
                    [fake_py, "-m", "unittest", "discover", "-s", "ut_only_tests"],
                )
            # P2-3: env={} blocks host PATH even if shutil.which would find pytest on host PATH
            host_bin = clean_proj / "host_bin"
            host_bin.mkdir(parents=True)
            host_pt = host_bin / "pytest"
            host_pt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            host_pt.chmod(0o755)
            with patch.dict(os.environ, {"PATH": str(host_bin)}, clear=False):
                self.assertEqual(
                    resolve_runnable_pytest_fallback_cmd(
                        "pytest ut_only_tests",
                        cwd=clean_proj,
                        env={},
                        python_executable="/usr/local/bin/py314",
                    ),
                    "/usr/local/bin/py314 -m unittest discover -s ut_only_tests",
                )

    def test_launchd_plist_rendering_and_lifecycle_services(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_root = Path(td).resolve()
            la_dir = td_root / "LaunchAgents"
            logs_dir = td_root / "Logs"
            state_dir = td_root / "state"
            state_dir.mkdir(parents=True)
            calls: list[list[str]] = []

            def _fake_launchctl(args, *, timeout=15.0):
                calls.append(list(args))
                if args[0] == "print":
                    return subprocess.CompletedProcess(
                        ["launchctl", *args], 0,
                        stdout="gui/501/com.agyis.sync = {\n\tstate = running\n\tpid = 4242\n\tlast exit code = 0\n}\n",
                        stderr="",
                    )
                if args[0] == "list":
                    return subprocess.CompletedProcess(
                        ["launchctl", *args], 0,
                        stdout="PID\tStatus\tLabel\n-\t1\tcom.agyis.sync\n123\t0\tcom.agyis.watchtower\n-\t0\tcom.apple.clean\n",
                        stderr="",
                    )
                return subprocess.CompletedProcess(["launchctl", *args], 0, stdout="", stderr="")

            with (
                patch.dict(
                    os.environ,
                    {
                        "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                        "AGYIS_LAUNCHD_LOGS_DIR": str(logs_dir),
                    },
                    clear=False,
                ),
                patch("harness.utils.launchd.is_launchd_available", return_value=True),
                patch("harness.utils.launchd_services.is_launchd_available", return_value=True),
                patch("harness.utils.launchd.run_launchctl", side_effect=_fake_launchctl),
            ):
                raw = render_launchd_plist(
                    SYNC_LAUNCHD_LABEL,
                    ["/opt/homebrew/bin/python3", "-m", "harness.cli", "sync", "--watch"],
                    working_directory=Path("/tmp"),
                    env_vars={"AGYIS_TELEMETRY_DB": "/tmp/t.db"},
                    keep_alive=True,
                    run_at_load=True,
                    log_name="agyis-sync",
                )
                parsed = plistlib.loads(raw)
                self.assertEqual(parsed["Label"], SYNC_LAUNCHD_LABEL)
                self.assertEqual(parsed["ProgramArguments"][0], "/opt/homebrew/bin/python3")
                self.assertEqual(parsed["EnvironmentVariables"]["AGYIS_TELEMETRY_DB"], "/tmp/t.db")
                self.assertIn("/opt/homebrew/bin", parsed["EnvironmentVariables"]["PATH"])
                self.assertEqual(parsed["KeepAlive"], {"SuccessfulExit": False})
                self.assertTrue(parsed["RunAtLoad"])
                self.assertEqual(parsed["StandardOutPath"], str(logs_dir / "agyis-sync.out.log"))
                self.assertIn("/opt/homebrew/bin", build_launchd_path())

                sync_raw = render_sync_launchd_plist(interval_sec=10.0, pull_self=True, pull_interval_sec=45.0)
                sync_pl = plistlib.loads(sync_raw)
                self.assertIn("--interval", sync_pl["ProgramArguments"])
                self.assertIn("10.0", sync_pl["ProgramArguments"])
                self.assertIn("--pull-self", sync_pl["ProgramArguments"])
                self.assertEqual(sync_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/etc/ssl/cert.pem")

                with patch.dict(os.environ, {"SSL_CERT_FILE": "/custom/ca-bundle.pem"}, clear=False):
                    custom_sync_pl = plistlib.loads(render_sync_launchd_plist())
                    self.assertEqual(custom_sync_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/custom/ca-bundle.pem")
                    manage_watchtower_launchd_service("install", port=40625, launchagents_dir=la_dir)
                    custom_wt_pl = plistlib.loads((la_dir / f"{WATCHTOWER_LAUNCHD_LABEL}.plist").read_bytes())
                    self.assertEqual(custom_wt_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/custom/ca-bundle.pem")
                    with patch("sys.stdout", new_callable=io.StringIO):
                        manage_upgrade_launchd_service("install", json_output=True, launchagents_dir=la_dir)
                    custom_up_pl = plistlib.loads((la_dir / f"{UPGRADE_LAUNCHD_LABEL}.plist").read_bytes())
                    self.assertEqual(custom_up_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/custom/ca-bundle.pem")

                with patch.dict(os.environ, {"SSL_CERT_FILE": "   "}, clear=False):
                    blank_sync_pl = plistlib.loads(render_sync_launchd_plist())
                    self.assertEqual(blank_sync_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/etc/ssl/cert.pem")

                # Sync LaunchAgent full cycle
                with patch("sys.stdout", new_callable=io.StringIO) as out_buf:
                    rc = manage_sync_launchd_service("install", json_output=True, launchagents_dir=la_dir)
                    self.assertEqual(rc, 0)
                    inst = json.loads(out_buf.getvalue())
                    self.assertEqual(inst["backend"], "launchd")
                    self.assertTrue((la_dir / f"{SYNC_LAUNCHD_LABEL}.plist").is_file())

                with patch("sys.stdout", new_callable=io.StringIO) as out_buf:
                    rc_st = manage_sync_launchd_service("status", json_output=True, launchagents_dir=la_dir)
                    self.assertEqual(rc_st, 0)
                    st = json.loads(out_buf.getvalue())
                    self.assertTrue(st["active"])
                    self.assertEqual(st["pid"], 4242)

                doc = check_sync_launchd_daemon(launchagents_dir=la_dir)
                self.assertIsNotNone(doc)
                self.assertEqual(doc["status"], "OK")
                self.assertEqual(doc["backend"], "launchd")

                # P2-1: active_failing and version_drift branches with isolated sync_status
                with patch(
                    "harness.telemetry.sync.daemon.read_sync_status",
                    return_value={"status": "error", "consecutive_failures": 3, "last_error": "ssh timeout"},
                ):
                    doc_fail = check_sync_launchd_daemon(launchagents_dir=la_dir)
                    self.assertIsNotNone(doc_fail)
                    self.assertEqual(doc_fail["state"], "active_failing")
                    self.assertEqual(doc_fail["status"], "WARNING")

                with patch(
                    "harness.telemetry.sync.daemon.read_sync_status",
                    return_value={"status": "ok", "consecutive_failures": 0, "daemon_version": "0.0.1"},
                ):
                    doc_drift = check_sync_launchd_daemon(launchagents_dir=la_dir)
                    self.assertIsNotNone(doc_drift)
                    self.assertEqual(doc_drift["state"], "version_drift")
                    self.assertEqual(doc_drift["status"], "WARNING")

                rr = try_restart_sync_launchd_service(launchagents_dir=la_dir)
                self.assertTrue(rr["restarted"])

                # Watchtower LaunchAgent (reinstall with load_now=True runs bootout before bootstrap)
                wt_inst = manage_watchtower_launchd_service("install", port=40625, launchagents_dir=la_dir)
                self.assertTrue(wt_inst["success"])
                wt_pl = plistlib.loads((la_dir / f"{WATCHTOWER_LAUNCHD_LABEL}.plist").read_bytes())
                self.assertIn("40625", wt_pl["ProgramArguments"])
                self.assertEqual(wt_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/etc/ssl/cert.pem")
                calls.clear()
                ok_re, _ = launchd_install_agent(
                    WATCHTOWER_LAUNCHD_LABEL,
                    la_dir / f"{WATCHTOWER_LAUNCHD_LABEL}.plist",
                    wt_pl and plistlib.dumps(wt_pl),
                    load_now=True,
                )
                self.assertTrue(ok_re)
                self.assertEqual([c[0] for c in calls[:3]], ["bootout", "bootout", "bootstrap"])
                wt_rm = manage_watchtower_launchd_service("remove", launchagents_dir=la_dir)
                self.assertTrue(wt_rm["success"])
                self.assertFalse((la_dir / f"{WATCHTOWER_LAUNCHD_LABEL}.plist").exists())

                # Upgrade daily LaunchAgent: start/restart arm timer without kickstart
                with patch("sys.stdout", new_callable=io.StringIO):
                    rc_up = manage_upgrade_launchd_service("install", json_output=True, launchagents_dir=la_dir)
                    self.assertEqual(rc_up, 0)
                up_pl = plistlib.loads((la_dir / f"{UPGRADE_LAUNCHD_LABEL}.plist").read_bytes())
                self.assertEqual(up_pl["StartCalendarInterval"], {"Hour": 3, "Minute": 17})
                self.assertEqual(up_pl["EnvironmentVariables"]["SSL_CERT_FILE"], "/etc/ssl/cert.pem")
                calls.clear()
                with patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(manage_upgrade_launchd_service("start", json_output=True, launchagents_dir=la_dir), 0)
                self.assertEqual([c[0] for c in calls], ["bootstrap"])
                calls.clear()
                with patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(manage_upgrade_launchd_service("restart", json_output=True, launchagents_dir=la_dir), 0)
                self.assertNotIn("kickstart", [c[0] for c in calls])
                self.assertIn("bootout", [c[0] for c in calls])
                self.assertIn("bootstrap", [c[0] for c in calls])

                # Failed LaunchAgent list parser
                failed = list_failed_launchd_agents()
                self.assertEqual(failed, [("com.agyis.sync", 1)])

                # Uninstall sync
                with patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(manage_sync_launchd_service("uninstall", json_output=True, launchagents_dir=la_dir), 0)
                self.assertFalse((la_dir / f"{SYNC_LAUNCHD_LABEL}.plist").exists())
                self.assertEqual(launchd_agent_status(SYNC_LAUNCHD_LABEL, la_dir / f"{SYNC_LAUNCHD_LABEL}.plist")["state"], "not_installed")

                # P1-3: launchctl subprocess exceptions are caught and returned cleanly
                dummy_plist = la_dir / "com.agyis.missing_ctl.plist"
                dummy_plist.write_bytes(raw)
                with patch("harness.utils.launchd.run_launchctl", side_effect=FileNotFoundError("no launchctl")):
                    self.assertEqual(launchd_start_agent("com.agyis.missing_ctl", dummy_plist), (False, "no launchctl"))
                    self.assertEqual(launchd_stop_agent("com.agyis.missing_ctl", dummy_plist), (False, "no launchctl"))

                # P1-5: headless user/<uid> domain fallback for status, restart, and stop/uninstall
                uid = os.getuid() if hasattr(os, "getuid") else 0
                headless_calls: list[list[str]] = []

                def _headless_launchctl(args, *, timeout=15.0):
                    headless_calls.append(list(args))
                    if args == ["print", f"gui/{uid}/com.agyis.headless"]:
                        return subprocess.CompletedProcess(["launchctl", *args], 113, stdout="", stderr="Could not find service")
                    if args == ["print", f"user/{uid}/com.agyis.headless"]:
                        return subprocess.CompletedProcess(
                            ["launchctl", *args], 0,
                            stdout=f"user/{uid}/com.agyis.headless = {{\n\tstate = running\n\tpid = 7777\n\tlast exit code = 0\n}}\n",
                            stderr="",
                        )
                    if args == ["bootout", f"gui/{uid}/com.agyis.headless"]:
                        return subprocess.CompletedProcess(["launchctl", *args], 113, stdout="", stderr="Could not find service")
                    return subprocess.CompletedProcess(["launchctl", *args], 0, stdout="", stderr="")

                headless_plist = la_dir / "com.agyis.headless.plist"
                headless_plist.write_bytes(raw)
                with patch("harness.utils.launchd.run_launchctl", side_effect=_headless_launchctl):
                    st_hl = launchd_agent_status("com.agyis.headless", headless_plist)
                    self.assertTrue(st_hl["loaded"])
                    self.assertTrue(st_hl["active"])
                    self.assertEqual(st_hl["domain"], f"user/{uid}")
                    self.assertEqual(st_hl["pid"], 7777)

                    headless_calls.clear()
                    ok_rs, _ = launchd_restart_agent("com.agyis.headless", headless_plist)
                    self.assertTrue(ok_rs)
                    self.assertIn(["kickstart", "-k", f"user/{uid}/com.agyis.headless"], headless_calls)

                    headless_calls.clear()
                    ok_st, _ = launchd_stop_agent("com.agyis.headless", headless_plist)
                    self.assertTrue(ok_st)
                    self.assertIn(["bootout", f"gui/{uid}/com.agyis.headless"], headless_calls)
                    self.assertIn(["bootout", f"user/{uid}/com.agyis.headless"], headless_calls)

                # P1-6 & P2-13: watchtower/upgrade inject PYTHONPATH when not using agyis bin,
                # and upgrade install defaults to load_now=True
                with patch("harness.utils.launchd_services.shutil.which", return_value=None):
                    wt_py = manage_watchtower_launchd_service("install", port=40626, launchagents_dir=la_dir)
                    self.assertTrue(wt_py["success"])
                    wt_py_pl = plistlib.loads((la_dir / f"{WATCHTOWER_LAUNCHD_LABEL}.plist").read_bytes())
                    self.assertEqual(wt_py_pl["EnvironmentVariables"].get("PYTHONPATH"), str(REPO_ROOT))

                    calls.clear()
                    with patch("sys.stdout", new_callable=io.StringIO):
                        rc_up_py = manage_upgrade_launchd_service("install", json_output=True, launchagents_dir=la_dir)
                    self.assertEqual(rc_up_py, 0)
                    up_py_pl = plistlib.loads((la_dir / f"{UPGRADE_LAUNCHD_LABEL}.plist").read_bytes())
                    self.assertEqual(up_py_pl["EnvironmentVariables"].get("PYTHONPATH"), str(REPO_ROOT))
                    self.assertIn("bootstrap", [c[0] for c in calls])
                    self.assertNotIn("kickstart", [c[0] for c in calls])


class TestMacosProbesSecurityAndPaths(unittest.TestCase):
    """Tests macOS hardware probes, vm_stat memory guard, drift /private alias defense, and surface detection."""

    def test_macos_vm_stat_ram_parser_and_memory_guard(self) -> None:
        sample = (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free:                               10000.\n"
            "Pages active:                            400000.\n"
            "Pages inactive:                           20000.\n"
            "Pages speculative:                         5000.\n"
            "Pages wired down:                        100000.\n"
            "Pages purgeable:                           5000.\n"
        )
        # (10000 + 20000 + 5000) * 16384 / 1048576 = 546 MB (Pages free already includes speculative)
        self.assertEqual(_parse_macos_vm_stat_available_mb(sample), 546)
        self.assertIsNone(_parse_macos_vm_stat_available_mb("garbage output"))

        fake_vm = subprocess.CompletedProcess(args=["vm_stat"], returncode=0, stdout=sample, stderr="")
        with (
            patch("harness.hooks.resource_semaphore.sys.platform", "darwin"),
            patch("harness.hooks.resource_semaphore.shutil.which", return_value="/usr/bin/vm_stat"),
            patch("harness.hooks.resource_semaphore.subprocess.run", return_value=fake_vm),
        ):
            deny = check_memory_guard("npx playwright test", min_free_ram_mb=1536)
            self.assertIsNotNone(deny)
            self.assertEqual(deny["decision"], "deny")
            self.assertIn("546 MB", deny["reason"])
            allow = check_memory_guard("npx playwright test", min_free_ram_mb=256)
            self.assertIsNone(allow)

        if sys.platform == "darwin":
            live_mb = get_available_ram_mb()
            self.assertIsNotNone(live_mb)
            self.assertGreater(live_mb, 0)

    def test_macos_fleet_probe_keepawake_triage_and_command_classifier(self) -> None:
        probe = build_node_probe_command()
        self.assertIn("vm.loadavg", probe)
        self.assertIn("AGXAccelerator", probe)
        self.assertIn("hw.memsize", probe)
        self.assertIn("pgrep -af '[l]anguage_server'", probe)
        self.assertIn("$1 ~ /^[0-9]+$/", probe)

        if sys.platform == "darwin":
            proc = subprocess.run(["sh", "-c", probe], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            parsed = parse_node_probe_output(proc.stdout)
            self.assertGreater(parsed["cpu_cores"], 0)
            self.assertTrue(parsed["cpu_load"])
            self.assertIsNotNone(parsed["ram_total_mb"])
            self.assertGreater(parsed["ram_total_mb"], 0)

        manifest = FleetManifest(
            anchor="mac-mini",
            nodes=[
                FleetNode(
                    alias="mac-mini",
                    ssh_host="localhost",
                    role="anchor",
                    hardware_tags=("macos", "arm64"),
                    is_local=True,
                )
            ],
        )
        ka = keepawake_node("mac-mini", minutes=15, manifest=manifest, dry_run=True)
        self.assertTrue(ka["ok"])
        self.assertIn("caffeinate -di -t 900", ka["command"])

        triage_cmd = RemoteTriage.build_triage_probe(profile="all", service="com.agyis.sync")
        self.assertIn("vm_stat", triage_cmd)
        self.assertIn("launchctl list", triage_cmd)
        self.assertIn("log show", triage_cmd)

        self.assertEqual(classify_command("brew install ripgrep"), "package_manager")
        self.assertEqual(classify_command("launchctl list"), "system_probe")
        self.assertEqual(classify_command("sysctl -n hw.memsize"), "system_probe")

    def test_macos_private_tmp_var_alias_security_and_workspace_matching(self) -> None:
        # /private/tmp <-> /tmp and /private/var <-> /var workspace matching
        self.assertTrue(
            workspace_matches_text(
                '["file:///var/folders/ab/cd/T/ws"]',
                "/private/var/folders/ab/cd/T/ws",
                "file:///private/var/folders/ab/cd/T/ws",
            )
        )
        self.assertTrue(
            workspace_matches_text(
                '["file:///private/tmp/my_repo"]',
                "/tmp/my_repo",
                "file:///tmp/my_repo",
            )
        )

        # Transient working dir recognizes macOS temp roots
        self.assertTrue(is_transient_working_dir(Path("/private/tmp/agyis-build")))
        self.assertTrue(is_transient_working_dir(Path("/var/folders/7y/abc/T/tmp123")))
        self.assertTrue(is_transient_working_dir(Path("/private/var/folders/7y/abc/T/tmp123")))

        # Anti-drift shell guard blocks /tmp <-> /private/tmp bypasses against denied workspace roots
        self.assertTrue(_is_mutating_shell_command("rm -rf /private/tmp", allow_scratch=True))
        self.assertTrue(
            _is_mutating_shell_command(
                "echo pwn > /tmp/ws_secret/cli.py",
                allow_scratch=True,
                scratch_roots=["/tmp", "/private/tmp"],
                denied_roots=["/private/tmp/ws_secret"],
            )
        )
        self.assertTrue(
            _is_mutating_shell_command(
                "rm -f /private/tmp/ws_secret/cli.py",
                allow_scratch=True,
                scratch_roots=["/tmp", "/private/tmp"],
                denied_roots=["/tmp/ws_secret"],
            )
        )
        self.assertFalse(
            _is_mutating_shell_command(
                "echo ok > /private/tmp/agyis_legit.txt",
                allow_scratch=True,
                scratch_roots=["/tmp", "/private/tmp"],
                denied_roots=["/private/tmp/ws_secret"],
            )
        )

        # Command safety blocks dd targeting macOS /dev/diskN and /dev/rdiskN
        dec_disk, _, _ = sanitize_command("dd if=/dev/zero of=/dev/disk2 bs=1m")
        self.assertEqual(dec_disk, "deny")
        dec_rdisk, _, _ = sanitize_command("dd if=img.bin of=/dev/rdisk3")
        self.assertEqual(dec_rdisk, "deny")

        # drift_auditor retains raw denied path even when Path.resolve raises OSError
        if os.name == "nt":
            return
        from harness.hooks.drift_auditor import _evaluate_shell_tool_block

        payload_err = {
            "role": "investigator",
            "workspacePaths": ["/tmp/ws_unresolvable"],
            "scratchDir": "/tmp",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -f /tmp/ws_unresolvable/app.py"}},
        }
        with patch.object(Path, "resolve", side_effect=OSError("loop")):
            denied_res = _evaluate_shell_tool_block(
                payload_err,
                payload_err["toolCall"],
                role="investigator",
                exact_agent="",
                explicit_raw="",
                conv_id="conv-test",
                flags={
                    "custodian": False,
                    "investigator": True,
                    "coordinator": False,
                    "reviewer": False,
                    "planner": False,
                    "auditor": False,
                    "explicit_write_false": False,
                },
            )
        self.assertIsNotNone(denied_res)
        self.assertEqual(denied_res["decision"], "deny")

    def test_macos_antigravity_app_bundle_plist_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app_contents = Path(td).resolve() / "Antigravity.app" / "Contents"
            macos_dir = app_contents / "MacOS"
            macos_dir.mkdir(parents=True)
            bin_p = macos_dir / "Antigravity"
            bin_p.write_text("#!/bin/sh\n", encoding="utf-8")
            bin_p.chmod(0o755)
            plist_p = app_contents / "Info.plist"
            plist_p.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.43.1"}))

            self.assertEqual(_read_macos_bundle_version([plist_p]), "2.43.1")
            vers = probe_antigravity_surface_versions(str(bin_p), None, None)
            self.assertEqual(vers["desktop_version"], "2.43.1")

        if sys.platform == "darwin" and Path("/Applications/Antigravity.app/Contents/MacOS/Antigravity").is_file():
            desk, _, _ = detect_antigravity_surface_binaries()
            self.assertIsNotNone(desk)

        from harness.fleet.board_server import FleetBoardServer
        from harness.gui.server import TrajectoryServer

        with tempfile.TemporaryDirectory() as td, patch("socket.getfqdn", side_effect=AssertionError("must not call getfqdn")):
            td_path = Path(td)
            fb_srv = FleetBoardServer(
                port=0,
                mode="ephemeral",
                db_path=td_path / "board.db",
                brain_root=td_path / "brain",
                broker_file=td_path / "broker.json",
                token_file=td_path / "tokens.json",
                nodes_file=td_path / "nodes.json",
            )
            try:
                self.assertGreater(fb_srv.port, 0)
            finally:
                fb_srv.stop()
            tr_srv = TrajectoryServer(("127.0.0.1", 0))
            try:
                self.assertGreater(tr_srv.server_port, 0)
            finally:
                tr_srv.server_close()


    def test_macos_darwin_ssl_context_and_telemetry_urlopen_wiring(self) -> None:
        import ssl
        import urllib.error
        from harness.telemetry import migrate_db
        from harness.telemetry.sync import client as sync_client, pull_helpers, push

        # Outside darwin -> None
        with patch.object(sync_client.sys, "platform", "linux"):
            self.assertIsNone(sync_client.get_darwin_ssl_context())

        # Darwin with explicit SSL_CERT_FILE -> None
        with (
            patch.object(sync_client.sys, "platform", "darwin"),
            patch.dict(os.environ, {"SSL_CERT_FILE": "/custom/cert.pem"}, clear=False),
        ):
            self.assertIsNone(sync_client.get_darwin_ssl_context())

        # Darwin with existing default cafile -> None
        with tempfile.TemporaryDirectory() as td:
            existing_ca = Path(td) / "ca.pem"
            existing_ca.write_text("dummy", encoding="utf-8")
            paths_present = ssl.DefaultVerifyPaths(
                str(existing_ca), None, "SSL_CERT_FILE", str(existing_ca), "SSL_CERT_DIR", None
            )
            with (
                patch.object(sync_client.sys, "platform", "darwin"),
                patch.dict(os.environ, {"SSL_CERT_FILE": ""}, clear=False),
                patch("harness.telemetry.sync.client.ssl.get_default_verify_paths", return_value=paths_present),
            ):
                self.assertIsNone(sync_client.get_darwin_ssl_context())

            missing_paths = ssl.DefaultVerifyPaths(
                str(Path(td) / "missing.pem"), None, "SSL_CERT_FILE", None, "SSL_CERT_DIR", None
            )
            # Darwin with missing default cafile and missing /etc/ssl/cert.pem -> None
            with (
                patch.object(sync_client.sys, "platform", "darwin"),
                patch.dict(os.environ, {"SSL_CERT_FILE": ""}, clear=False),
                patch("harness.telemetry.sync.client.ssl.get_default_verify_paths", return_value=missing_paths),
                patch("harness.telemetry.sync.client.Path.is_file", return_value=False),
            ):
                self.assertIsNone(sync_client.get_darwin_ssl_context())

            # Darwin with missing default cafile and present /etc/ssl/cert.pem -> SSLContext
            sentinel_ctx = object()
            with (
                patch.object(sync_client.sys, "platform", "darwin"),
                patch.dict(os.environ, {"SSL_CERT_FILE": "   "}, clear=False),
                patch("harness.telemetry.sync.client.ssl.get_default_verify_paths", return_value=missing_paths),
                patch(
                    "harness.telemetry.sync.client.Path.is_file",
                    autospec=True,
                    side_effect=lambda p: p.as_posix() == "/etc/ssl/cert.pem",
                ),
                patch("harness.telemetry.sync.client.ssl.create_default_context", return_value=sentinel_ctx) as mock_ssl,
            ):
                self.assertIs(sync_client.get_darwin_ssl_context(), sentinel_ctx)
                mock_ssl.assert_called_once_with(cafile="/etc/ssl/cert.pem")

        class _FakeResp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *args: object) -> bool:
                return False

        # Verify all telemetry HTTP call sites pass context=<ctx> on darwin (including 404 fallbacks)
        def _run_with_ctx(ctx_value: object) -> list[dict]:
            recorded: list[dict] = []

            def _fake_urlopen(req, **kwargs):
                recorded.append(dict(kwargs))
                url = req.full_url
                if url.endswith("/api/v1/sync/pull?limit=1") or url.endswith("/api/v1/sync/push"):
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
                return _FakeResp(b'{"schema_version": 2, "capabilities": ["server_seq_cursor"], "sessions": []}')

            with (
                patch("harness.telemetry.sync.client.get_darwin_ssl_context", return_value=ctx_value),
                patch("harness.telemetry.sync.pull_helpers.get_darwin_ssl_context", return_value=ctx_value),
                patch("harness.telemetry.sync.push.get_darwin_ssl_context", return_value=ctx_value),
                patch("urllib.request.urlopen", side_effect=_fake_urlopen),
            ):
                sync_client.verify_auth_token(endpoint="https://hub.example", token="tok")
                sync_client.probe_hub_capabilities(endpoint="https://hub.example", timeout=3.0)
                pull_helpers.fetch_pull_page("https://hub.example", "limit=1", {}, 0.0)
                push._post_batch_with_retry("https://hub.example", b"{}", {}, 0.0)
                migrate_db.check_telemetry_hub_capabilities(endpoint="https://hub.example", timeout=2.0)
            return recorded

        darwin_calls = _run_with_ctx(sentinel_ctx)
        self.assertEqual(len(darwin_calls), 7)
        for kw in darwin_calls:
            self.assertIs(kw.get("context"), sentinel_ctx)

        other_calls = _run_with_ctx(None)
        self.assertEqual(len(other_calls), 7)
        for kw in other_calls:
            self.assertNotIn("context", kw)


if __name__ == "__main__":
    unittest.main()
