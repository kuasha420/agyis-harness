# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Windows Task Scheduler (`schtasks.exe`) lifecycle helpers."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import unittest
from unittest.mock import patch

from harness.delivery import upgrade_systemd
from harness.gui import systemd as gui_systemd
from harness.telemetry.sync import systemd as sync_systemd
from harness.utils import schtasks


def _cp(args: list[str] | None = None, returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=args or ["schtasks"], returncode=returncode, stdout=stdout, stderr=stderr)


_SAMPLE_READY = (
    "Folder: \\Agyis\n"
    "HostName:                             DESKTOP-TEST\n"
    "TaskName:                             \\Agyis\\TelemetrySync\n"
    "Next Run Time:                        N/A\n"
    "Status:                               Ready\n"
    "Last Result:                          0\n"
)

_SAMPLE_RUNNING = _SAMPLE_READY.replace("Ready", "Running")
_SAMPLE_DISABLED = _SAMPLE_READY.replace("Ready", "Disabled")
_SAMPLE_MISSING = "ERROR: The system cannot find the file specified."


class TestSchtasksCommandBuilders(unittest.TestCase):
    """Verify task name constants, safe quoting, and command line builders."""

    def test_task_names_under_agyis_folder(self) -> None:
        self.assertEqual(schtasks.SYNC_TASK_NAME, r"\Agyis\TelemetrySync")
        self.assertEqual(schtasks.UPGRADE_TASK_NAME, r"\Agyis\AutoUpgrade")
        self.assertEqual(schtasks.WATCHTOWER_TASK_NAME, r"\Agyis\Watchtower")

    def test_quote_and_format_paths_with_spaces(self) -> None:
        self.assertEqual(schtasks.quote_schtasks_token(""), '""')
        self.assertEqual(schtasks.quote_schtasks_token("simple"), "simple")
        exe = r"C:\Program Files\Python 3.14\python.exe"
        action = schtasks.format_task_action(exe, ["-m", "harness.cli", "sync", "--watch"])
        self.assertEqual(action, r'"C:\Program Files\Python 3.14\python.exe" -m harness.cli sync --watch')
        arg_with_space = schtasks.quote_schtasks_token(r"C:\Users\Jane Doe\agyis.db")
        self.assertEqual(arg_with_space, r'"C:\Users\Jane Doe\agyis.db"')

    def test_build_create_delete_query_run_end_cmds(self) -> None:
        c_logon = schtasks.build_create_cmd(schtasks.SYNC_TASK_NAME, "agyis sync --watch", schedule="ONLOGON")
        self.assertEqual(
            c_logon,
            ["schtasks", "/Create", "/TN", r"\Agyis\TelemetrySync", "/TR", "agyis sync --watch", "/SC", "ONLOGON", "/F"],
        )
        c_min = schtasks.build_create_cmd(schtasks.SYNC_TASK_NAME, "agyis sync", schedule="MINUTE", modifier=15)
        self.assertIn("/MO", c_min)
        self.assertIn("15", c_min)
        c_daily = schtasks.build_create_cmd(schtasks.UPGRADE_TASK_NAME, "agyis upgrade", schedule="DAILY", start_time="03:17")
        self.assertIn("/ST", c_daily)
        self.assertIn("03:17", c_daily)
        with self.assertRaises(ValueError):
            schtasks.build_create_cmd(schtasks.SYNC_TASK_NAME, "agyis", schedule="INVALID")
        self.assertEqual(schtasks.build_delete_cmd(schtasks.SYNC_TASK_NAME), ["schtasks", "/Delete", "/TN", r"\Agyis\TelemetrySync", "/F"])
        self.assertEqual(schtasks.build_query_cmd(schtasks.SYNC_TASK_NAME), ["schtasks", "/Query", "/TN", r"\Agyis\TelemetrySync", "/FO", "LIST", "/V"])
        self.assertEqual(schtasks.build_run_cmd(schtasks.SYNC_TASK_NAME), ["schtasks", "/Run", "/TN", r"\Agyis\TelemetrySync"])
        self.assertEqual(schtasks.build_end_cmd(schtasks.SYNC_TASK_NAME), ["schtasks", "/End", "/TN", r"\Agyis\TelemetrySync"])


class TestSchtasksLifecycle(unittest.TestCase):
    """Verify dry-run, stdin=DEVNULL, timeout, status parsing, and lifecycle helpers."""

    def test_dry_run_never_invokes_subprocess(self) -> None:
        with patch("harness.utils.schtasks.subprocess.run") as mock_run:
            ok_i, msg_i = schtasks.schtasks_install_task(
                schtasks.SYNC_TASK_NAME, '"C:\\Program Files\\agyis.exe" sync', start_now=True, dry_run=True
            )
            ok_s, _ = schtasks.schtasks_run_task(schtasks.SYNC_TASK_NAME, dry_run=True)
            ok_e, _ = schtasks.schtasks_end_task(schtasks.SYNC_TASK_NAME, dry_run=True)
            ok_r, _ = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, dry_run=True)
            ok_u, _ = schtasks.schtasks_uninstall_task(schtasks.SYNC_TASK_NAME, dry_run=True)
        self.assertTrue(all((ok_i, ok_s, ok_e, ok_r, ok_u)))
        self.assertIn("start", msg_i.lower())
        mock_run.assert_not_called()

    def test_run_schtasks_passes_devnull_and_timeout(self) -> None:
        with patch("harness.utils.schtasks.shutil.which", return_value=r"C:\Windows\System32\schtasks.exe"), \
             patch("harness.utils.schtasks.subprocess.run", return_value=_cp()) as mock_run:
            schtasks.run_schtasks(["/Query", "/TN", schtasks.SYNC_TASK_NAME], timeout=7.5)
        mock_run.assert_called_once()
        _, kwargs = mock_run.call_args
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 7.5)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])

    def test_status_parsing_active_ready_disabled_missing_error(self) -> None:
        cases = [
            (_cp(stdout=_SAMPLE_RUNNING), True, True, "active", 0),
            (_cp(stdout=_SAMPLE_READY), True, False, "ready", 0),
            (_cp(stdout=_SAMPLE_DISABLED), True, False, "disabled", 0),
            (_cp(returncode=1, stderr=_SAMPLE_MISSING), False, False, "not_installed", None),
            (_cp(returncode=1, stderr="ERROR: Access is denied."), False, False, "unknown", None),
        ]
        for proc, exp_installed, exp_active, exp_state, exp_exit in cases:
            with self.subTest(state=exp_state), patch("harness.utils.schtasks.run_schtasks", return_value=proc):
                st = schtasks.schtasks_task_status(schtasks.SYNC_TASK_NAME)
                self.assertEqual(st["installed"], exp_installed)
                self.assertEqual(st["active"], exp_active)
                self.assertEqual(st["state"], exp_state)
                self.assertEqual(st["last_exit_code"], exp_exit)

    def test_status_timeout_returns_unknown(self) -> None:
        with patch("harness.utils.schtasks.run_schtasks", side_effect=subprocess.TimeoutExpired(["schtasks"], 5.0)):
            st = schtasks.schtasks_task_status(schtasks.SYNC_TASK_NAME)
        self.assertFalse(st["installed"])
        self.assertEqual(st["state"], "unknown")

    def test_uninstall_treats_missing_task_as_success_and_error_as_failure(self) -> None:
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(returncode=1, stderr=_SAMPLE_MISSING)):
            ok, _ = schtasks.schtasks_uninstall_task(schtasks.SYNC_TASK_NAME)
        self.assertTrue(ok)
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(returncode=1, stderr="ERROR: Access is denied.")):
            ok, msg = schtasks.schtasks_uninstall_task(schtasks.SYNC_TASK_NAME)
        self.assertFalse(ok)
        self.assertIn("Access is denied", msg)

    def test_restart_only_if_running_guards(self) -> None:
        with patch("harness.utils.schtasks.schtasks_task_status", return_value={"installed": False, "active": False}):
            ok, msg = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertFalse(ok)
        self.assertEqual(msg, "not_installed")

        with patch("harness.utils.schtasks.schtasks_task_status", return_value={"installed": True, "active": False}):
            ok, msg = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertFalse(ok)
        self.assertEqual(msg, "not_running")

        with patch("harness.utils.schtasks.schtasks_task_status", return_value={"installed": True, "active": True}), \
             patch("harness.utils.schtasks.run_schtasks", return_value=_cp()) as mock_run:
            ok, _ = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertTrue(ok)
        self.assertEqual([c.args[0][1] for c in mock_run.call_args_list], ["/End", "/Run"])


class TestCrossPlatformSchtasksDispatch(unittest.TestCase):
    """Verify win32 dispatch from sync, upgrade, and watchtower systemd modules."""

    def _which_win(self, name: str) -> str | None:
        if name == "systemctl":
            return None
        if name == "schtasks":
            return r"C:\Windows\System32\schtasks.exe"
        if name == "agyis":
            return r"C:\Program Files\Agyis\agyis.exe"
        return None

    def test_sync_dispatch_install_status_uninstall_and_try_restart(self) -> None:
        captured: list[list[str]] = []

        def fake_run(args, *, timeout=15.0, dry_run=False):
            captured.append(list(args))
            if "/Query" in args:
                return _cp(stdout=_SAMPLE_RUNNING)
            return _cp()

        with patch("harness.telemetry.sync.systemd.sys.platform", "win32"), \
             patch("harness.utils.schtasks.sys.platform", "win32"), \
             patch("harness.utils.schtasks.shutil.which", side_effect=self._which_win), \
             patch("harness.telemetry.sync.systemd.shutil.which", side_effect=self._which_win), \
             patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_inst = sync_systemd.manage_service("install", json_output=True)
            self.assertEqual(rc_inst, 0)
            payload_inst = json.loads(buf.getvalue())
            self.assertEqual(payload_inst["backend"], "schtasks")
            self.assertEqual(payload_inst["service"], schtasks.SYNC_TASK_NAME)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_st = sync_systemd.manage_service("status", json_output=True)
            self.assertEqual(rc_st, 0)
            self.assertEqual(json.loads(buf.getvalue())["state"], "active")

            res_try = sync_systemd.try_restart_service()
            self.assertTrue(res_try["attempted"])
            self.assertTrue(res_try["restarted"])
            self.assertEqual(res_try["backend"], "schtasks")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_un = sync_systemd.manage_service("uninstall", json_output=True)
            self.assertEqual(rc_un, 0)

        self.assertIn("/Create", captured[0])
        self.assertIn(r'"C:\Program Files\Agyis\agyis.exe"', captured[0][captured[0].index("/TR") + 1])

    def test_upgrade_dispatch_install_daily_status_uninstall(self) -> None:
        captured: list[list[str]] = []

        def fake_run(args, *, timeout=15.0, dry_run=False):
            captured.append(list(args))
            if "/Query" in args:
                return _cp(stdout=_SAMPLE_READY.replace("TelemetrySync", "AutoUpgrade"))
            return _cp()

        with patch("harness.delivery.upgrade_systemd.sys.platform", "win32"), \
             patch("harness.utils.schtasks.sys.platform", "win32"), \
             patch("harness.utils.schtasks.shutil.which", side_effect=self._which_win), \
             patch("harness.delivery.upgrade_systemd.shutil.which", side_effect=self._which_win), \
             patch("harness.delivery.upgrade_systemd.resolve_preferred_agyis_binary", return_value=r"C:\Program Files\Agyis\agyis.exe"), \
             patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_inst = upgrade_systemd.manage_upgrade_service("install", json_output=True)
            self.assertEqual(rc_inst, 0)
            self.assertEqual(json.loads(buf.getvalue())["backend"], "schtasks")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_st = upgrade_systemd.manage_upgrade_service("status", json_output=True)
            self.assertEqual(rc_st, 0)
            self.assertEqual(json.loads(buf.getvalue())["state"], "ready")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_un = upgrade_systemd.manage_upgrade_service("uninstall", json_output=True)
            self.assertEqual(rc_un, 0)

        self.assertIn("DAILY", captured[0])
        self.assertIn("03:17", captured[0])

    def test_watchtower_dispatch_lifecycle_and_unknown_action(self) -> None:
        def fake_run(args, *, timeout=15.0, dry_run=False):
            if "/Query" in args:
                return _cp(stdout=_SAMPLE_RUNNING.replace("TelemetrySync", "Watchtower"))
            return _cp()

        with patch("harness.gui.systemd.sys.platform", "win32"), \
             patch("harness.utils.schtasks.sys.platform", "win32"), \
             patch("harness.utils.schtasks.shutil.which", side_effect=self._which_win), \
             patch("harness.gui.systemd.shutil.which", side_effect=self._which_win), \
             patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            inst = gui_systemd.manage_watchtower_service("install", port=40624, start_now=True)
            self.assertTrue(inst["success"])
            self.assertEqual(inst["backend"], "schtasks")
            self.assertEqual(inst["service"], schtasks.WATCHTOWER_TASK_NAME)

            st = gui_systemd.manage_watchtower_service("status")
            self.assertTrue(st["success"])
            self.assertTrue(st["installed"])
            self.assertTrue(st["active"])

            for act in ("start", "stop", "restart"):
                ctrl = gui_systemd.manage_watchtower_service(act)
                self.assertTrue(ctrl["success"], msg=f"{act} failed: {ctrl}")

            rem = gui_systemd.manage_watchtower_service("remove")
            self.assertTrue(rem["success"])
            self.assertTrue(rem["removed"])

            bad = gui_systemd.manage_watchtower_service("bogus")
            self.assertFalse(bad["success"])
            self.assertEqual(bad["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()
