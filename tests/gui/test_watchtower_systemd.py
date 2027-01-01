# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for opt-in Watchtower systemd service and `agyis gui` CLI routing."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from harness.cli_parsers_ops import register_ops_parsers
from harness.commands.gui import _run_watchtower_service_mode, cmd_gui
from harness.gui.systemd import (
    DEFAULT_WATCHTOWER_PORT,
    WATCHTOWER_SERVICE_NAME,
    install_watchtower_service,
    manage_watchtower_service,
    remove_watchtower_service,
    render_watchtower_unit,
    watchtower_service_status,
)

pytestmark = pytest.mark.unit


def _ok_proc(stdout: str = "", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["systemctl", "--user"], returncode=returncode, stdout=stdout, stderr=stderr)


class TestWatchtowerSystemdAndGuiCli(unittest.TestCase):
    """Validates Watchtower systemd unit generation, lifecycle actions, and GUI CLI routing."""

    def test_render_watchtower_unit_resource_caps_and_port(self) -> None:
        unit = render_watchtower_unit(
            port=DEFAULT_WATCHTOWER_PORT,
            python_bin="/usr/bin/python3",
            working_dir="/tmp/wt-work",
            state_dir="/tmp/wt-state",
        )
        self.assertIn("Nice=10", unit)
        self.assertIn("MemoryHigh=128M", unit)
        self.assertIn("MemoryMax=256M", unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("RestartSec=5", unit)
        self.assertIn("--server-port 40624", unit)
        self.assertIn("-m harness.cli gui --server --server-port 40624", unit)
        self.assertIn("WATCHTOWER_STATE_DIR=", unit)

    def test_install_status_control_and_remove_with_mocked_systemctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            systemd_dir = Path(tmp) / "systemd" / "user"
            calls: list[list[str]] = []

            def fake_systemctl(args, *, timeout: float = 15.0):
                arg_list = list(args)
                calls.append(arg_list)
                if arg_list and arg_list[0] == "status":
                    return _ok_proc(stdout="● agyis-watchtower.service - active (running)\n", returncode=0)
                return _ok_proc(returncode=0)

            with patch("harness.gui.systemd.run_user_systemctl", side_effect=fake_systemctl):
                # Status before install does not invoke systemctl
                st0 = watchtower_service_status(systemd_dir=systemd_dir)
                self.assertTrue(st0["success"])
                self.assertFalse(st0["installed"])
                self.assertEqual(st0["status"], "not_installed")
                self.assertEqual(calls, [])

                # Install writes unit file, reloads daemon, enables unit
                inst = install_watchtower_service(systemd_dir=systemd_dir, port=40624, enable=True)
                self.assertTrue(inst["success"])
                self.assertTrue(inst["installed"])
                unit_path = systemd_dir / WATCHTOWER_SERVICE_NAME
                self.assertTrue(unit_path.is_file())
                unit_text = unit_path.read_text(encoding="utf-8")
                self.assertIn("Nice=10", unit_text)
                self.assertIn("MemoryMax=256M", unit_text)
                self.assertEqual(calls, [["daemon-reload"], ["enable", WATCHTOWER_SERVICE_NAME]])

                # Status after install queries systemctl
                st1 = watchtower_service_status(systemd_dir=systemd_dir)
                self.assertTrue(st1["success"])
                self.assertTrue(st1["installed"])
                self.assertTrue(st1["active"])
                self.assertEqual(st1["status"], "active")

                # Start/restart/stop dispatch cleanly
                for act in ("start", "restart", "stop"):
                    ctrl = manage_watchtower_service(act, systemd_dir=systemd_dir)
                    self.assertTrue(ctrl["success"], msg=f"{act} failed: {ctrl}")

                # Remove stops, disables, deletes unit file, and reloads
                rem = remove_watchtower_service(systemd_dir=systemd_dir)
                self.assertTrue(rem["success"])
                self.assertTrue(rem["removed"])
                self.assertFalse(unit_path.exists())
                self.assertIn(["stop", WATCHTOWER_SERVICE_NAME], calls)
                self.assertIn(["disable", WATCHTOWER_SERVICE_NAME], calls)

    def test_gui_cli_routes_watchtower_service_and_watchtower_json(self) -> None:
        parser = argparse.ArgumentParser(prog="agyis")
        sub = parser.add_subparsers(dest="subcommand")
        register_ops_parsers(sub)

        # 1. `agyis gui --watchtower-service status --json` exercises real unit lookup in temp systemd_dir
        args_svc = parser.parse_args(["gui", "--watchtower-service", "status", "--json"])
        with tempfile.TemporaryDirectory() as tmp:
            systemd_dir = Path(tmp) / "systemd" / "user"
            buf = io.StringIO()
            with (
                patch("harness.gui.systemd.shutil.which", return_value="/usr/bin/systemctl"),
                patch("harness.gui.systemd.get_user_systemd_dir", return_value=systemd_dir),
                patch("harness.gui.systemd.run_user_systemctl", return_value=_ok_proc(returncode=0)),
            ):
                with contextlib.redirect_stdout(buf):
                    rc = cmd_gui(args_svc)
                self.assertEqual(rc, 0)
                parsed_svc = json.loads(buf.getvalue())
                self.assertEqual(parsed_svc["service"], WATCHTOWER_SERVICE_NAME)
                self.assertFalse(parsed_svc["installed"])
                self.assertEqual(parsed_svc["status"], "not_installed")
                self.assertEqual(Path(parsed_svc["path"]), systemd_dir / WATCHTOWER_SERVICE_NAME)

                with self.subTest("watchtower_service_mode_defaults_and_text_output"):
                    buf_default = io.StringIO()
                    with contextlib.redirect_stdout(buf_default):
                        rc_def = _run_watchtower_service_mode(
                            SimpleNamespace(watchtower_service="install", server_port=None),
                            "install",
                        )
                    self.assertEqual(rc_def, 0)
                    out_def = buf_default.getvalue()
                    self.assertIn(WATCHTOWER_SERVICE_NAME, out_def)
                    self.assertIn(f"on port {DEFAULT_WATCHTOWER_PORT}", out_def)
                    self.assertFalse(out_def.lstrip().startswith("{"))
                    unit_file = systemd_dir / WATCHTOWER_SERVICE_NAME
                    self.assertIn(
                        f"--server-port {DEFAULT_WATCHTOWER_PORT}",
                        unit_file.read_text(encoding="utf-8"),
                    )

                    buf_custom = io.StringIO()
                    with contextlib.redirect_stdout(buf_custom):
                        rc_custom = _run_watchtower_service_mode(
                            SimpleNamespace(watchtower_service="install", server_port=40999),
                            "install",
                        )
                    self.assertEqual(rc_custom, 0)
                    self.assertIn("on port 40999", buf_custom.getvalue())
                    self.assertIn("--server-port 40999", unit_file.read_text(encoding="utf-8"))

        # 2. `agyis gui --watchtower --json` emits live watchtower.v2 state without blocking
        args_wt = parser.parse_args(["gui", "--watchtower", "--json"])

        class _FakeEngine:
            def get_state(self, force_slow: bool = False) -> dict:
                return {
                    "schema_version": "watchtower.v2",
                    "counts": {"p0": 0, "p1": 1, "p2": 0, "retired": 0, "priority": 1},
                    "items": [],
                }

        buf2 = io.StringIO()
        with (
            patch("harness.watchtower.engine.get_default_engine", return_value=_FakeEngine()),
            contextlib.redirect_stdout(buf2),
        ):
            rc2 = cmd_gui(args_wt)
        self.assertEqual(rc2, 0)
        parsed_wt = json.loads(buf2.getvalue())
        self.assertEqual(parsed_wt["schema_version"], "watchtower.v2")
        self.assertEqual(parsed_wt["counts"]["p1"], 1)


if __name__ == "__main__":
    unittest.main()
