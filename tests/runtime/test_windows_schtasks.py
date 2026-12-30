# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Windows Task Scheduler (`schtasks.exe`) lifecycle helpers."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from harness.delivery import upgrade_systemd
from harness.gui import systemd as gui_systemd
from harness.telemetry.sync import systemd as sync_systemd
from harness.utils import schtasks, schtasks_services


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
        trailing_bs = schtasks.quote_schtasks_token(r"C:\My Dir" + "\\")
        self.assertEqual(trailing_bs, '"' + r"C:\My Dir" + '\\\\"')
        embedded_quote = schtasks.quote_schtasks_token(r'a\"b c')
        self.assertEqual(embedded_quote, r'"a\\\"b c"')

    def test_build_onlogon_task_xml_least_privilege_and_escaping(self) -> None:
        xml_text = schtasks.build_onlogon_task_xml(
            schtasks.SYNC_TASK_NAME,
            r'"C:\Program Files\Agyis\agyis.exe" sync --watch --label "a&b"',
            user_id=r"DESKTOP\Jane Doe",
            working_dir=r"C:\Work & Data",
        )
        root = ET.fromstring(xml_text.encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.findtext("t:RegistrationInfo/t:URI", namespaces=ns), schtasks.SYNC_TASK_NAME)
        self.assertEqual(root.findtext("t:Triggers/t:LogonTrigger/t:UserId", namespaces=ns), r"DESKTOP\Jane Doe")
        self.assertEqual(root.findtext("t:Triggers/t:LogonTrigger/t:Enabled", namespaces=ns), "true")
        self.assertEqual(root.findtext("t:Principals/t:Principal/t:RunLevel", namespaces=ns), "LeastPrivilege")
        self.assertEqual(root.findtext("t:Actions/t:Exec/t:Command", namespaces=ns), r"C:\Program Files\Agyis\agyis.exe")
        self.assertEqual(root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=ns), 'sync --watch --label "a&b"')
        self.assertEqual(root.findtext("t:Actions/t:Exec/t:WorkingDirectory", namespaces=ns), r"C:\Work & Data")
        self.assertEqual(root.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=ns), "PT0S")
        self.assertEqual(root.findtext("t:Settings/t:RestartOnFailure/t:Interval", namespaces=ns), "PT1M")
        self.assertEqual(root.findtext("t:Settings/t:RestartOnFailure/t:Count", namespaces=ns), "999")
        self.assertEqual(root.findtext("t:Settings/t:Enabled", namespaces=ns), "true")

    def test_build_onlogon_task_xml_disabled_and_validation(self) -> None:
        xml_text = schtasks.build_onlogon_task_xml(
            schtasks.WATCHTOWER_TASK_NAME,
            r'"C:\My Dir\\" gui --server',
            user_id=r"DESKTOP\Jane",
            enabled=False,
        )
        root = ET.fromstring(xml_text.encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.findtext("t:Triggers/t:LogonTrigger/t:Enabled", namespaces=ns), "false")
        self.assertEqual(root.findtext("t:Settings/t:Enabled", namespaces=ns), "false")
        self.assertEqual(root.findtext("t:Actions/t:Exec/t:Command", namespaces=ns), r"C:\My Dir\\")
        self.assertEqual(root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=ns), "gui --server")

        # Fail-closed when user_id is empty or unresolvable
        with self.assertRaises(ValueError):
            schtasks.build_onlogon_task_xml(schtasks.SYNC_TASK_NAME, "agyis sync", user_id="")
        with patch.dict("os.environ", {"USERNAME": "", "USER": "", "USERDOMAIN": ""}, clear=False), \
             patch("harness.utils.schtasks.getpass.getuser", return_value=""):
            with self.assertRaises(ValueError):
                schtasks.build_onlogon_task_xml(schtasks.SYNC_TASK_NAME, "agyis sync")

        # Reject XML 1.0 illegal control characters
        for bad_ctrl in ("\x00", "\x07", "\x0b", "\x0c", "\x1f"):
            with self.subTest(ctrl=repr(bad_ctrl)):
                with self.assertRaises(ValueError):
                    schtasks.build_onlogon_task_xml(
                        schtasks.SYNC_TASK_NAME,
                        f"agyis sync{bad_ctrl}",
                        user_id=r"DESKTOP\Jane",
                    )

    def test_resolve_current_user_id_workgroup_uses_computername(self) -> None:
        cases = [
            ({"USERNAME": "dev", "USERDOMAIN": "WORKGROUP", "COMPUTERNAME": "WIN-BOX01"}, r"WIN-BOX01\dev"),
            ({"USERNAME": "dev", "USERDOMAIN": " workgroup ", "COMPUTERNAME": " WIN-BOX02 "}, r"WIN-BOX02\dev"),
            ({"USERNAME": "dev", "USERDOMAIN": "WORKGROUP", "COMPUTERNAME": ""}, "dev"),
            ({"USERNAME": "dev", "USERDOMAIN": "WORKGROUP", "COMPUTERNAME": "   "}, "dev"),
            ({"USERNAME": "dev", "USERDOMAIN": "CORP", "COMPUTERNAME": "WIN-BOX01"}, r"CORP\dev"),
            ({"USERNAME": "dev", "USERDOMAIN": "", "COMPUTERNAME": "WIN-BOX01"}, "dev"),
        ]
        for env_vals, expected in cases:
            with self.subTest(env=env_vals), patch.dict("os.environ", env_vals, clear=False):
                self.assertEqual(schtasks._resolve_current_user_id(), expected)

        with patch.dict(
            "os.environ",
            {"USERNAME": "dev", "USERDOMAIN": "WORKGROUP", "COMPUTERNAME": "WIN-OPENSSH"},
            clear=False,
        ):
            xml_text = schtasks.build_onlogon_task_xml(
                schtasks.SYNC_TASK_NAME,
                r'"C:\Program Files\Agyis\agyis.exe" sync --watch',
            )
        root = ET.fromstring(xml_text.encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.findtext("t:Triggers/t:LogonTrigger/t:UserId", namespaces=ns), r"WIN-OPENSSH\dev")
        self.assertEqual(root.findtext("t:Principals/t:Principal/t:UserId", namespaces=ns), r"WIN-OPENSSH\dev")

    def test_split_leading_executable_backslash_parity(self) -> None:
        self.assertEqual(
            schtasks._split_leading_executable(r'"C:\My Dir\\" sync --watch'),
            (r"C:\My Dir\\", "sync --watch"),
        )
        self.assertEqual(
            schtasks._split_leading_executable(r'"a\"b c" arg1 arg2'),
            (r'a\"b c', "arg1 arg2"),
        )
        self.assertEqual(
            schtasks._split_leading_executable(r'"a\\\"b c" arg1'),
            (r'a\\\"b c', "arg1"),
        )
        self.assertEqual(
            schtasks._split_leading_executable(r'"C:\dir\\\\" --flag'),
            (r"C:\dir\\\\", "--flag"),
        )

    def test_build_create_delete_query_run_end_cmds(self) -> None:
        c_logon = schtasks.build_create_cmd(schtasks.SYNC_TASK_NAME, "agyis sync --watch", schedule="ONLOGON")
        self.assertEqual(
            c_logon,
            ["schtasks", "/Create", "/TN", r"\Agyis\TelemetrySync", "/TR", "agyis sync --watch", "/SC", "ONLOGON", "/F"],
        )
        c_xml = schtasks.build_create_cmd(schtasks.SYNC_TASK_NAME, "unused", xml_path=r"C:\tmp\task.xml")
        self.assertEqual(
            c_xml,
            ["schtasks", "/Create", "/TN", r"\Agyis\TelemetrySync", "/XML", r"C:\tmp\task.xml", "/F"],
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

    def test_install_onlogon_uses_xml_and_cleans_up_temp_file(self) -> None:
        seen_paths: list[Path] = []
        captured_xml: list[str] = []

        def fake_run(args, *, timeout=15.0, dry_run=False):
            xml_idx = args.index("/XML")
            xml_path = Path(args[xml_idx + 1])
            seen_paths.append(xml_path)
            captured_xml.append(xml_path.read_text(encoding="utf-16"))
            return _cp()

        with patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            ok, msg = schtasks.schtasks_install_task(
                schtasks.SYNC_TASK_NAME, r'"C:\Program Files\Agyis\agyis.exe" sync --watch', schedule="ONLOGON"
            )
        self.assertTrue(ok, msg)
        self.assertEqual(len(seen_paths), 1)
        self.assertFalse(seen_paths[0].exists(), "Temporary XML file must be deleted in finally block")
        self.assertIn("<LogonTrigger>", captured_xml[0])
        self.assertIn("<RunLevel>LeastPrivilege</RunLevel>", captured_xml[0])
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", captured_xml[0])
        self.assertIn("<RestartOnFailure>", captured_xml[0])

    def test_restart_only_if_running_skips_not_installed(self) -> None:
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(returncode=1, stderr=_SAMPLE_MISSING)) as mock_run:
            ok, msg = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertFalse(ok)
        self.assertEqual(msg, "not_installed")
        self.assertEqual([c.args[0][1] for c in mock_run.call_args_list], ["/Query"])

    def test_restart_only_if_running_skips_ready_task(self) -> None:
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(stdout=_SAMPLE_READY)) as mock_run:
            ok, msg = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertFalse(ok)
        self.assertEqual(msg, "not_running")
        self.assertEqual([c.args[0][1] for c in mock_run.call_args_list], ["/Query"])

    def test_restart_only_if_running_cycles_active_task(self) -> None:
        def fake_run(args, *, timeout=15.0, dry_run=False):
            return _cp(stdout=_SAMPLE_RUNNING) if "/Query" in args else _cp()

        with patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run) as mock_run:
            ok, _ = schtasks.schtasks_restart_task(schtasks.SYNC_TASK_NAME, only_if_running=True)
        self.assertTrue(ok)
        self.assertEqual([c.args[0][1] for c in mock_run.call_args_list], ["/Query", "/End", "/Run"])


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
        captured_xml: list[str] = []

        def fake_run(args, *, timeout=15.0, dry_run=False):
            captured.append(list(args))
            if "/XML" in args:
                captured_xml.append(Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16"))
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
        self.assertIn("/XML", captured[0])
        self.assertEqual(len(captured_xml), 1)
        self.assertIn(r"<Command>C:\Program Files\Agyis\agyis.exe</Command>", captured_xml[0])
        self.assertIn("<RunLevel>LeastPrivilege</RunLevel>", captured_xml[0])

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

    def test_upgrade_status_distinguishes_unknown_from_not_installed(self) -> None:
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(returncode=1, stderr="ERROR: Access is denied.")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = schtasks_services.manage_upgrade_schtasks_service("status", json_output=True)
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["state"], "unknown")

            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_txt = schtasks_services.manage_upgrade_schtasks_service("status", json_output=False)
            self.assertEqual(rc_txt, 1)
            self.assertIn("Access is denied", err_buf.getvalue())
            self.assertNotIn("is not installed", err_buf.getvalue())

        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(returncode=1, stderr=_SAMPLE_MISSING)):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_miss = schtasks_services.manage_upgrade_schtasks_service("status", json_output=False)
            self.assertEqual(rc_miss, 1)
            self.assertIn("is not installed", err_buf.getvalue())

    def test_watchtower_install_plumbs_enable_false_to_onlogon_xml(self) -> None:
        captured_xml: list[str] = []

        def fake_run(args, *, timeout=15.0, dry_run=False):
            if "/XML" in args:
                captured_xml.append(Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16"))
            return _cp()

        with patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            res = schtasks_services.manage_watchtower_schtasks_service("install", port=40624, enable=False, start_now=True)
        self.assertTrue(res["success"])
        self.assertFalse(res["enabled"])
        self.assertFalse(res["started"])
        self.assertEqual(len(captured_xml), 1)
        root = ET.fromstring(captured_xml[0].encode("utf-16"))
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.findtext("t:Triggers/t:LogonTrigger/t:Enabled", namespaces=ns), "false")
        self.assertEqual(root.findtext("t:Settings/t:Enabled", namespaces=ns), "false")

    def test_resolve_agyis_command_prefers_python_for_cmd_wrapper(self) -> None:
        with patch("harness.utils.schtasks.shutil.which", return_value=r"C:\Users\dev\AppData\Local\agyis.cmd"), \
             patch("harness.utils.schtasks.sys.executable", r"C:\Python314\python.exe"):
            action, exe = schtasks.resolve_agyis_command(
                ["sync", "--watch"], prefer_python_for_wrappers=True
            )
            action_default, exe_default = schtasks.resolve_agyis_command(
                ["sync", "--watch"], prefer_python_for_wrappers=False
            )
        self.assertEqual(exe, r"C:\Python314\python.exe")
        self.assertEqual(action, r"C:\Python314\python.exe -m harness.cli sync --watch")
        self.assertEqual(exe_default, r"C:\Users\dev\AppData\Local\agyis.cmd")
        self.assertEqual(action_default, r"C:\Users\dev\AppData\Local\agyis.cmd sync --watch")

    def test_sync_status_surfaces_last_exit_code_in_human_output(self) -> None:
        sample = _SAMPLE_READY.replace("Last Result:                          0", "Last Result:                          267014")
        with patch("harness.utils.schtasks.run_schtasks", return_value=_cp(stdout=sample)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = schtasks_services.manage_sync_schtasks_service("status", json_output=False)
        self.assertEqual(rc, 0)
        self.assertIn("last_exit_code=267014", buf.getvalue())

    def test_sync_install_verifies_running_state_after_start_now(self) -> None:
        def fake_run(args, *, timeout=15.0, dry_run=False):
            if "/Query" in args:
                return _cp(stdout=_SAMPLE_READY.replace("Last Result:                          0", "Last Result:                          1"))
            return _cp()

        with patch("harness.utils.schtasks.run_schtasks", side_effect=fake_run):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = schtasks_services.manage_sync_schtasks_service("install", start_now=True, json_output=True)
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["started"])
        self.assertEqual(payload["state"], "ready")
        self.assertEqual(payload["last_exit_code"], 1)


if __name__ == "__main__":
    unittest.main()
