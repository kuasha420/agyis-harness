# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Phase C cold-start subsystem polish."""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.cockpit.rings import CONCENTRIC_RINGS
from harness.commands import audit as audit_cmd
from harness.commands import auth as auth_cmd
from harness.commands import sync as sync_cmd
from harness.runtime import doctor as doctor_mod
from harness.runtime import healing as healing_mod
from harness.runtime import tool_checks as tc_mod
from harness.runtime import tool_checks_common as tcc_mod
from harness.telemetry import config as telem_config
from harness.telemetry.sync import systemd as sync_systemd
from harness.utils import launchd as launchd_mod
from harness.utils import launchd_services as launchd_svc
from harness.watchtower import scanners as wt_scanners

import pytest

pytestmark = pytest.mark.unit


REPO_ROOT = Path(__file__).resolve().parents[2]


class TestPhaseCMartixAndBootstrap(unittest.TestCase):
    def test_matrix_optional_tools_keep_core_required(self) -> None:
        matrix = json.loads((REPO_ROOT / "harness" / "runtime" / "matrix.json").read_text(encoding="utf-8"))
        tools = {}
        for tier in matrix["tiers"].values():
            tools.update(tier["tools"])
        for req in ("python", "uv", "git"):
            self.assertFalse(tools[req].get("optional", False), f"{req} must remain required")
        for opt in ("node", "pnpm", "gh", "ripgrep", "fd", "ssh"):
            self.assertTrue(tools[opt].get("optional", False), f"{opt} should be optional")

    def test_py_bootstrap_is_python_39_syntax_compatible(self) -> None:
        src = (REPO_ROOT / "harness" / "py_bootstrap.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="harness/py_bootstrap.py", feature_version=(3, 9))
        self.assertIsInstance(tree, ast.Module)

    def test_find_hermetic_uv_python_respects_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            uv_dir = Path(tmp) / "custom_uv"
            py_bin = uv_dir / "cpython-3.13.2-linux-x86_64-gnu" / "bin" / "python3"
            py_bin.parent.mkdir(parents=True)
            py_bin.write_text("#!/bin/sh\necho Python 3.13.2\n", encoding="utf-8")
            os.chmod(py_bin, 0o755)

            with patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": str(uv_dir), "XDG_DATA_HOME": ""}, clear=False):
                found = tcc_mod.find_hermetic_uv_python()
            self.assertEqual(found, py_bin)

            xdg_root = Path(tmp) / "xdg_data"
            xdg_py = xdg_root / "uv" / "python" / "cpython-3.12.8-linux-x86_64-gnu" / "bin" / "python3"
            xdg_py.parent.mkdir(parents=True)
            xdg_py.write_text("#!/bin/sh\necho Python 3.12.8\n", encoding="utf-8")
            os.chmod(xdg_py, 0o755)

            with patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": "", "XDG_DATA_HOME": str(xdg_root)}, clear=False):
                found_xdg = tcc_mod.find_hermetic_uv_python()
            self.assertEqual(found_xdg, xdg_py)

    def test_check_tool_python_ok_when_hermetic_uv_python_meets_min_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sys_py = Path(tmp) / "sys_python3"
            uv_py = Path(tmp) / "uv_python3"
            for p in (sys_py, uv_py):
                p.write_text("#!/bin/sh\n", encoding="utf-8")
                os.chmod(p, 0o755)

            spec = {
                "binary": "python3",
                "min_version": "3.12.0",
                "version_command": "python3 --version",
                "version_regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)",
            }

            def fake_probe(_bin: str, path: str, _spec: dict) -> str:
                return "3.9.6" if path == str(sys_py) else "3.14.2"

            with patch.object(tc_mod.shutil, "which", return_value=str(sys_py)), \
                 patch.object(tc_mod, "_probe_tool_version", side_effect=fake_probe):
                res = tc_mod.check_tool("python", spec, hermetic_python_path=uv_py)

            self.assertEqual(res["status"], "OK")
            self.assertEqual(res["version"], "3.14.2")
            self.assertEqual(res["path"], str(uv_py))
            self.assertIn("hermetic uv Python 3.14.2 active", res.get("note", ""))
            self.assertIn("3.9.6", res.get("note", ""))

    def test_check_tool_python_promotes_hermetic_uv_when_system_unknown_or_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if os.name == "nt":
                stub_sys_py = Path(tmp) / "stub_python3.cmd"
                uv_py = Path(tmp) / "uv_python3.cmd"
                stub_sys_py.write_text("@echo off\nexit /b 1\n", encoding="utf-8")
                uv_py.write_text("@echo off\necho Python 3.14.2\n", encoding="utf-8")
            else:
                stub_sys_py = Path(tmp) / "stub_python3"
                uv_py = Path(tmp) / "uv_python3"
                # Case 1 stub prints no version (simulates macOS CLT stub -> UNKNOWN_VERSION)
                stub_sys_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                os.chmod(stub_sys_py, 0o755)
                # Hermetic uv Python reports a valid CPython >=3.12 version for real subprocess probing
                uv_py.write_text("#!/bin/sh\necho 'Python 3.14.2'\n", encoding="utf-8")
                os.chmod(uv_py, 0o755)

            spec = {
                "binary": "python3",
                "min_version": "3.12.0",
                "version_command": "python3 --version",
                "version_regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)",
            }

            with patch.object(tc_mod.shutil, "which", return_value=str(stub_sys_py)):
                res_stub = tc_mod.check_tool("python", spec, hermetic_python_path=uv_py)
            self.assertEqual(res_stub["status"], "OK")
            self.assertEqual(res_stub["version"], "3.14.2")
            self.assertEqual(res_stub["path"], str(uv_py))
            self.assertIn("hermetic uv Python 3.14.2 active", res_stub.get("note", ""))

            # Case 2: minimal container with no system python3 on PATH
            with patch.object(tc_mod.shutil, "which", return_value=None):
                res_missing = tc_mod.check_tool("python", spec, hermetic_python_path=uv_py)
            self.assertEqual(res_missing["status"], "OK")
            self.assertEqual(res_missing["version"], "3.14.2")
            self.assertEqual(res_missing["path"], str(uv_py))

            # Mutant #3 (onboard_steps.py:41): non-git error suggests 'git init', dirty/other error does not
            from types import SimpleNamespace
            from harness.commands.onboard_steps import prepare_onboard_git_context

            emitted: list[str] = []
            fake_onboard = SimpleNamespace(
                GitTopologyProbe=SimpleNamespace(
                    probe=MagicMock(side_effect=RuntimeError("fatal: not a git repository"))
                ),
                _emit_onboard_error=lambda msg, _ws, _j: (emitted.append(msg), 1)[1],
            )
            opts = {
                "json_output": False,
                "dry_run": True,
                "upstream_remote": None,
                "base_branch": None,
                "allow_dirty": False,
                "subproject": False,
                "create_branch": False,
            }
            prepare_onboard_git_context(Path(tmp), opts, fake_onboard)
            self.assertIn("git init", emitted[-1])

            fake_onboard.GitTopologyProbe.probe.side_effect = RuntimeError("working tree has uncommitted changes")
            prepare_onboard_git_context(Path(tmp), opts, fake_onboard)
            self.assertNotIn("git init", emitted[-1])

    def test_doctor_uninstalled_linux_sync_service_is_info_not_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_unit = Path(tmp) / "agyis-sync.service"
            fake_proc = MagicMock(returncode=3, stdout="inactive\n", stderr="")
            with patch.object(doctor_mod.shutil, "which", return_value="/usr/bin/systemctl"), \
                 patch.object(doctor_mod.subprocess, "run", return_value=fake_proc), \
                 patch.object(sync_systemd, "get_service_unit_path", return_value=missing_unit):
                res = doctor_mod.check_telemetry_daemon()

            assert res is not None
            self.assertEqual(res["status"], "INFO")
            self.assertEqual(res["state"], "not_installed")
            self.assertIn("agyis sync --service install", res["message"])

    def test_heal_does_not_silently_install_missing_sync_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_unit = Path(tmp) / "agyis-sync.service"
            audit = {
                "telemetry_daemon": {
                    "status": "WARNING",
                    "state": "inactive",
                    "remediation": "Run 'agyis sync --service install'",
                }
            }
            with patch.object(healing_mod.shutil, "which", return_value="/usr/bin/systemctl"), \
                 patch.object(sync_systemd, "get_service_unit_path", return_value=missing_unit), \
                 patch.object(sync_systemd, "install_service") as mock_install:
                actions = healing_mod._heal_telemetry_daemon(audit)

            mock_install.assert_not_called()
            self.assertTrue(any("not installed" in a.lower() for a in actions))


class TestPhaseCTelemetrySyncAndLaunchd(unittest.TestCase):
    def test_config_dir_override_and_empty_default_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            telem_dir = Path(tmp) / "telem_cfg"
            gen_dir = Path(tmp) / "gen_cfg"
            with patch.dict(
                os.environ,
                {
                    "AGYIS_TELEMETRY_CONFIG_DIR": str(telem_dir),
                    "AGYIS_CONFIG_DIR": str(gen_dir),
                    "AGYIS_SYNC_ENDPOINT": "",
                },
                clear=False,
            ):
                self.assertEqual(telem_config.get_config_dir(), telem_dir.resolve())
                self.assertEqual(telem_config.get_sync_endpoint(workspace_root=Path(tmp)), "")

    def test_sync_without_endpoint_runs_local_only_mode_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "telemetry.db"
            args = argparse.Namespace(
                db=str(db_path),
                systemd=False,
                service=None,
                watch=False,
                session_id=None,
                push=False,
                pull=False,
                remote=None,
                interactive=False,
                review=False,
                limit=None,
                dry_run=True,
                json=True,
            )
            buf = io.StringIO()
            with patch.object(telem_config, "get_sync_endpoint", return_value=""), \
                 patch("sys.stdout", buf):
                rc = sync_cmd.cmd_sync(args)

            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["mode"], "local_only")
            self.assertIn("agyis auth login --endpoint", payload["hint"])

    def test_auth_login_without_endpoint_returns_actionable_error(self) -> None:
        args = argparse.Namespace(auth_cmd="login", token="ghp_test", endpoint=None, gh=False, json=False)
        err = io.StringIO()
        with patch.object(telem_config, "get_sync_endpoint", return_value=""), \
             patch("sys.stderr", err):
            rc = auth_cmd.cmd_auth(args)

        self.assertEqual(rc, 1)
        self.assertIn("No Telemetry Hub endpoint configured", err.getvalue())
        self.assertIn("--endpoint https://<hub-url>", err.getvalue())

    def test_systemd_unit_injects_pythonpath_and_install_uses_now(self) -> None:
        unit = sync_systemd.generate_systemd_service(python_bin="/usr/bin/python3")
        self.assertIn("PYTHONPATH=", unit)
        expected_repo = str(REPO_ROOT).replace("\\", "\\\\") if os.name == "nt" else str(REPO_ROOT)
        self.assertIn(expected_repo, unit)

        with tempfile.TemporaryDirectory() as tmp:
            unit_path = Path(tmp) / "agyis-sync.service"
            calls: list[list[str]] = []

            def fake_systemctl(cmd_args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
                calls.append(list(cmd_args))
                return subprocess.CompletedProcess(["systemctl", *cmd_args], 0, stdout="", stderr="")

            with patch.object(sync_systemd.shutil, "which", return_value="/usr/bin/systemctl"), \
                 patch.object(sync_systemd, "_run_systemctl", side_effect=fake_systemctl), \
                 patch("sys.stdout", io.StringIO()):
                rc = sync_systemd.install_service(unit_path=unit_path, json_output=True)

            self.assertEqual(rc, 0)
            self.assertIn(["enable", "--now", sync_systemd.SERVICE_NAME], calls)

    def test_launchd_plist_injects_pythonpath_and_fallback_domain(self) -> None:
        plist_bytes = launchd_svc.render_sync_launchd_plist(python_bin="/usr/bin/python3")
        data = plistlib.loads(plist_bytes)
        env = data["EnvironmentVariables"]
        self.assertIn("PYTHONPATH", env)
        self.assertEqual(env["PYTHONPATH"], str(REPO_ROOT))

        with tempfile.TemporaryDirectory() as tmp:
            plist_path = Path(tmp) / "com.agyis.sync.plist"
            plist_path.write_bytes(plist_bytes)
            calls: list[list[str]] = []

            uid = os.getuid() if hasattr(os, "getuid") else 0

            def fake_launchctl(args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
                calls.append(list(args))
                if args[:2] == ["bootstrap", f"gui/{uid}"]:
                    return subprocess.CompletedProcess(["launchctl", *args], 125, stdout="", stderr="Bootstrap failed: 125: Domain does not support specified action")
                return subprocess.CompletedProcess(["launchctl", *args], 0, stdout="", stderr="")

            with patch.object(launchd_mod, "run_launchctl", side_effect=fake_launchctl):
                ok, msg = launchd_mod.launchd_start_agent("com.agyis.sync", plist_path)

            self.assertTrue(ok, msg)
            self.assertEqual(calls[0][1], f"gui/{uid}")
            self.assertEqual(calls[1][1], f"user/{uid}")
            self.assertEqual(calls[2], ["kickstart", f"user/{uid}/com.agyis.sync"])

    def test_audit_missing_db_prints_actionable_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_db = Path(tmp) / "missing.db"
            for stage in ("prune", "db-integrity", "deduplicate"):
                args = argparse.Namespace(stage=stage, db=str(missing_db), days=90, dry_run=True, repair=False, json=False)
                err = io.StringIO()
                with patch("sys.stderr", err):
                    rc = audit_cmd.cmd_audit(args)
                self.assertEqual(rc, 1)
                self.assertIn("agyis audit extract", err.getvalue())


class TestPhaseCWatchtowerAndCockpit(unittest.TestCase):
    def test_watchtower_default_target_project_is_not_hardcoded_repo(self) -> None:
        items, _ = wt_scanners.scan_health(
            now_ts=1000.0,
            newest_tx_ts=1000.0,
            telemetry_db=None,
            errors=[],
            enable_systemd_probe=False,
            enable_disk_probe=False,
        )
        self.assertEqual(items, [])
        import inspect
        sig = inspect.signature(wt_scanners.scan_health)
        self.assertEqual(sig.parameters["default_target_project"].default, "")

    def test_cockpit_ring3_scope_is_generic(self) -> None:
        ring3 = next(r for r in CONCENTRIC_RINGS if r.ring == 3)
        self.assertNotIn("3 paired", ring3.scope)
        self.assertIn("Linux & macOS", ring3.scope)


if __name__ == "__main__":
    unittest.main()
