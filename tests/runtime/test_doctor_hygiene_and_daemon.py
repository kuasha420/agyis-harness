#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Doctor duplicate skills hygiene, telemetry daemon, and engine diagnostics."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.runtime.aff import (
    _discover_workspace_files,
    audit_architectural_fitness,
    audit_structural_smells,
)
from harness.runtime.doctor import (
    DEFAULT_MATRIX,
    check_duplicate_skills,
    check_telemetry_daemon,
    run_doctor,
    run_doctor_checks,
)
from harness.runtime.doctor_report import print_cli_report
from harness.runtime.engine_checks import check_package_engines, semver_satisfies
from harness.runtime.healing import heal_environment, provision_workspace_rea
from harness.runtime.hygiene_checks import check_node_script_hygiene
from harness.test_smells.smell_models import SmellType
from harness.test_smells.test_smells import audit_file_smells
from tests.helpers.fixtures import fast_doctor_probes

pytestmark = pytest.mark.unit


class TestDuplicateSkillsHygiene(unittest.TestCase):
    """Hermetic unit tests for check_duplicate_skills and doctor integration (Issue #52)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.temp_dir.name)
        self.cfg_dir = self.base_dir / "config"
        self.ws_dir = self.base_dir / "workspace"
        self.cfg_dir.mkdir(parents=True)
        self.ws_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_check_duplicate_skills_pass(self) -> None:
        """PASS status when no duplicate skill definitions exist across standalone, plugins, and workspace."""
        # Standalone skill
        (self.cfg_dir / "skills" / "skill-a").mkdir(parents=True)
        (self.cfg_dir / "skills" / "skill-a" / "SKILL.md").write_text("# Skill A\n", encoding="utf-8")

        # Plugin skill
        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "skill-b").mkdir(parents=True)
        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "skill-b" / "SKILL.md").write_text("# Skill B\n", encoding="utf-8")

        # Workspace skill
        (self.ws_dir / ".agents" / "skills" / "skill-c").mkdir(parents=True)
        (self.ws_dir / ".agents" / "skills" / "skill-c" / "SKILL.md").write_text("# Skill C\n", encoding="utf-8")

        res = check_duplicate_skills(workspace_root=self.ws_dir, config_dir=self.cfg_dir)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["duplicates"], [])
        self.assertEqual(res["duplicate_items"], [])
        self.assertIsNone(res["remediation"])

    def test_check_duplicate_skills_workspace_plugin_collision(self) -> None:
        """WARNING status when workspace duplicates a skill supplied by a plugin (Issue #52 root cause)."""
        # Plugin skill
        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "code-review").mkdir(parents=True)
        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "code-review" / "SKILL.md").write_text("# Plugin Code Review\n", encoding="utf-8")

        # Workspace duplicate skill
        (self.ws_dir / ".agents" / "skills" / "code-review").mkdir(parents=True)
        (self.ws_dir / ".agents" / "skills" / "code-review" / "SKILL.md").write_text("# Workspace Code Review\n", encoding="utf-8")

        res = check_duplicate_skills(workspace_root=self.ws_dir, config_dir=self.cfg_dir)
        self.assertEqual(res["status"], "WARNING")
        self.assertIn("code-review", res["duplicates"])
        self.assertIsNotNone(res["remediation"])
        self.assertEqual(len(res["duplicate_items"]), 1)
        self.assertEqual(len(res["duplicate_items"][0]["sources"]), 2)

    def test_check_duplicate_skills_standalone_plugin_collision(self) -> None:
        """WARNING status when standalone skill duplicates a plugin skill."""
        (self.cfg_dir / "skills" / "subagent-ladder").mkdir(parents=True)
        (self.cfg_dir / "skills" / "subagent-ladder" / "SKILL.md").write_text("# Standalone Ladder\n", encoding="utf-8")

        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "subagent-ladder").mkdir(parents=True)
        (self.cfg_dir / "plugins" / "my-plugin" / "skills" / "subagent-ladder" / "SKILL.md").write_text("# Plugin Ladder\n", encoding="utf-8")

        res = check_duplicate_skills(workspace_root=self.ws_dir, config_dir=self.cfg_dir)
        self.assertEqual(res["status"], "WARNING")
        self.assertIn("subagent-ladder", res["duplicates"])

    def test_check_duplicate_skills_ignores_self_plugin_repo(self) -> None:
        """PASS status when workspace is the source repository for the installed plugin."""
        # Workspace has plugin.json defining 'psl-agy-harness'
        (self.ws_dir / "plugin.json").write_text(json.dumps({"name": "psl-agy-harness"}), encoding="utf-8")
        (self.ws_dir / ".agents" / "skills" / "code-review").mkdir(parents=True)
        (self.ws_dir / ".agents" / "skills" / "code-review" / "SKILL.md").write_text("# Repo Code Review\n", encoding="utf-8")

        # Installed plugin copy
        (self.cfg_dir / "plugins" / "psl-agy-harness" / "skills" / "code-review").mkdir(parents=True)
        (self.cfg_dir / "plugins" / "psl-agy-harness" / "skills" / "code-review" / "SKILL.md").write_text("# Installed Code Review\n", encoding="utf-8")

        res = check_duplicate_skills(workspace_root=self.ws_dir, config_dir=self.cfg_dir)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(len(res["duplicates"]), 0)

    def test_doctor_report_rendering_duplicate_skills_warning(self) -> None:
        """print_cli_report renders Duplicate Skills [WARN] with remediation."""
        sample_audit = {
            "os_family": "linux",
            "duplicate_skills": {
                "status": "WARNING",
                "duplicates": ["code-review"],
                "details": "Duplicate skill definitions detected across workspace, plugin, or config: code-review",
                "remediation": "Prune redundant workspace skills with 'agyis skills --prune-duplicates'",
            },
            "tiers": {},
            "summary": {"ok": 1, "warning": 1, "outdated": 0, "missing": 0},
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            print_cli_report(sample_audit)
            output = mock_out.getvalue()
            self.assertIn("Duplicate Skills:", output)
            self.assertIn("WARN", output)
            self.assertIn("code-review", output)
            self.assertIn("--prune-duplicates", output)

    def test_doctor_report_rendering_duplicate_skills_pass(self) -> None:
        """print_cli_report renders Duplicate Skills [PASS]."""
        sample_audit = {
            "os_family": "linux",
            "duplicate_skills": {
                "status": "PASS",
                "duplicates": [],
                "details": "No duplicate skill registrations detected across workspace, plugin, or config.",
                "remediation": None,
            },
            "tiers": {},
            "summary": {"ok": 2, "warning": 0, "outdated": 0, "missing": 0},
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            print_cli_report(sample_audit)
            output = mock_out.getvalue()
            self.assertIn("Duplicate Skills:", output)
            self.assertIn("PASS", output)


class TestTelemetryDaemonDoctor(unittest.TestCase):
    """Verifies check_telemetry_daemon across active, inactive, failed, and non-systemd states (Issue #55)."""

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        root = Path(self._tmp_dir.name)
        self.state_dir = root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir = root / "antigravity"
        (self.app_dir / "brain").mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(self.app_dir / "brain"),
                "AGYIS_TELEMETRY_DB": str(root / "telemetry.db"),
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self._tmp_dir.cleanup()

    def test_check_telemetry_daemon_no_systemctl(self):
        """Returns None when systemctl binary is not available in PATH."""
        with patch("shutil.which", return_value=None):
            result = check_telemetry_daemon()
            self.assertIsNone(result)

    def test_check_telemetry_daemon_active(self):
        """Returns OK when agyis-sync.service is active with clean isolated sync status."""
        proc = MagicMock(stdout="active\n", stderr="", returncode=0)
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.read_sync_status", return_value={}), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            result = check_telemetry_daemon()
            self.assertIsNotNone(result)
            self.assertEqual(result["status"], "OK")
            self.assertEqual(result["state"], "active")
            self.assertEqual(result["message"], "Telemetry Sync Service (agyis-sync.service is active)")

    def test_check_telemetry_daemon_inactive(self):
        """Returns WARNING with remediation guidance when agyis-sync.service is inactive."""
        proc = MagicMock(stdout="inactive\n", stderr="", returncode=3)
        with tempfile.TemporaryDirectory() as td:
            unit_path = Path(td) / "agyis-sync.service"
            unit_path.write_text("[Unit]\nDescription=test\n", encoding="utf-8")
            with patch("sys.platform", "linux"), \
                 patch("shutil.which", return_value="/usr/bin/systemctl"), \
                 patch("subprocess.run", return_value=proc), \
                 patch("harness.telemetry.sync.systemd.get_service_unit_path", return_value=unit_path), \
                 patch("harness.telemetry.sync.daemon.read_sync_status", return_value={}), \
                 patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
                result = check_telemetry_daemon()
                self.assertIsNotNone(result)
                self.assertEqual(result["status"], "WARNING")
                self.assertEqual(result["state"], "inactive")
                self.assertEqual(
                    result["remediation"],
                    "agyis-sync.service is inactive. Run 'agyis sync --service start' to enable background sync.",
                )

    def test_check_telemetry_daemon_failed(self):
        """Returns WARNING with status inspection guidance when agyis-sync.service is failed."""
        proc = MagicMock(stdout="failed\n", stderr="", returncode=3)
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.read_sync_status", return_value={}), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            result = check_telemetry_daemon()
            self.assertIsNotNone(result)
            self.assertEqual(result["status"], "WARNING")
            self.assertEqual(result["state"], "failed")
            self.assertEqual(
                result["remediation"],
                "agyis-sync.service in failed state. Run 'agyis sync --service status' for logs.",
            )

    def test_check_telemetry_daemon_unknown(self):
        """Returns WARNING when state is unknown or command times out."""
        proc = MagicMock(stdout="unknown\n", stderr="", returncode=4)
        with tempfile.TemporaryDirectory() as td:
            unit_path = Path(td) / "agyis-sync.service"
            unit_path.write_text("[Unit]\nDescription=test\n", encoding="utf-8")
            with patch("sys.platform", "linux"), \
                 patch("shutil.which", return_value="/usr/bin/systemctl"), \
                 patch("subprocess.run", return_value=proc), \
                 patch("harness.telemetry.sync.systemd.get_service_unit_path", return_value=unit_path), \
                 patch("harness.telemetry.sync.daemon.read_sync_status", return_value={}), \
                 patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
                result = check_telemetry_daemon()
                self.assertIsNotNone(result)
                self.assertEqual(result["status"], "WARNING")
                self.assertEqual(result["state"], "unknown")
                self.assertIn("Run 'agyis sync --service install' / 'start'", result["remediation"])

    def test_check_telemetry_daemon_timeout_exception(self):
        """Handles subprocess TimeoutExpired safely returning WARNING."""
        with tempfile.TemporaryDirectory() as td:
            unit_path = Path(td) / "agyis-sync.service"
            unit_path.write_text("[Unit]\nDescription=test\n", encoding="utf-8")
            with patch("sys.platform", "linux"), \
                 patch("shutil.which", return_value="/usr/bin/systemctl"), \
                 patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="systemctl", timeout=0.5)), \
                 patch("harness.telemetry.sync.systemd.get_service_unit_path", return_value=unit_path), \
                 patch("harness.telemetry.sync.daemon.read_sync_status", return_value={}), \
                 patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
                result = check_telemetry_daemon()
                self.assertIsNotNone(result)
                self.assertEqual(result["status"], "WARNING")

    def test_run_doctor_checks_includes_telemetry_daemon(self):
        """Verifies run_doctor_checks registers telemetry_daemon in output."""
        mock_cli = {
            "status": "OK",
            "path": "/usr/local/bin/agyis",
            "collision": False,
            "agyis_status": "OK",
            "agyis_path": "/usr/local/bin/agyis",
            "details": "Agyis launcher OK",
            "remediation": None,
        }
        fast_ver = subprocess.CompletedProcess(args=["tool"], returncode=0, stdout="v24.22.1\n", stderr="")
        with fast_doctor_probes(), \
             patch("harness.runtime.doctor.check_cli_binary", return_value=mock_cli), \
             patch("harness.runtime.tool_checks_common.subprocess.run", return_value=fast_ver), \
             patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK", "message": "Telemetry Sync Service (agyis-sync.service is active)"}):
            audit = run_doctor_checks()
            self.assertIn("telemetry_daemon", audit)
            self.assertIn("active", audit["telemetry_daemon"]["message"])

        with fast_doctor_probes(), \
             patch("harness.runtime.doctor.check_tool", return_value={"name": "mock", "binary": "mock", "status": "OK", "path": "/bin/mock", "version": "99.0.0", "min_version": "1.0.0", "is_shim": False, "shim_details": None, "is_collision": False, "collision_details": None, "spec": {}}), \
             patch("harness.runtime.doctor.check_cli_binary", return_value=mock_cli), \
             patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "WARNING", "message": "agyis-sync.service is inactive."}):
            warn_audit = run_doctor(DEFAULT_MATRIX, rea=False)
            self.assertGreaterEqual(warn_audit["summary"]["warning"], 1)

    def test_print_cli_report_renders_telemetry_daemon(self):
        """Verifies print_cli_report renders active and warning telemetry daemon status."""
        active_audit = {
            "os_family": "linux",
            "telemetry_daemon": {
                "status": "OK",
                "message": "Telemetry Sync Service (agyis-sync.service is active)",
            },
            "tiers": {},
            "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0},
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            print_cli_report(active_audit)
            self.assertIn("Telemetry Daemon:", mock_out.getvalue())
            self.assertIn("Telemetry Sync Service (agyis-sync.service is active)", mock_out.getvalue())

        warn_audit = {
            "os_family": "linux",
            "telemetry_daemon": {
                "status": "WARNING",
                "message": "agyis-sync.service is inactive.",
                "remediation": "Run 'agyis sync --service install'",
                "sync_health": {"status": "error", "last_harvest_at": "2026-11-10T10:00:00Z"},
                "telemetry_lag": {"unsynced_local": 3, "stale_local": 1},
            },
            "tiers": {},
            "summary": {"ok": 0, "warning": 1, "outdated": 0, "missing": 0},
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            print_cli_report(warn_audit)
            out_txt = mock_out.getvalue()
            self.assertIn("Telemetry Daemon:", out_txt)
            self.assertIn("Run 'agyis sync --service install'", out_txt)
            self.assertIn("Sync Health:", out_txt)
            self.assertIn("lag=3 unsynced / 1 stale", out_txt)

    def test_check_telemetry_daemon_active_with_failing_sync_status(self):
        """Active systemd service must report WARNING when daemon sync health records failures."""
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            (state_dir / "telemetry_sync_status.json").write_text(
                json.dumps({
                    "status": "error",
                    "consecutive_failures": 4,
                    "last_error": "disk I/O error",
                    "last_harvest_at": "2026-11-08T00:00:00Z",
                }),
                encoding="utf-8",
            )
            proc = MagicMock(stdout="active\n", stderr="", returncode=0)
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": td}), \
                 patch("shutil.which", return_value="/usr/bin/systemctl"), \
                 patch("subprocess.run", return_value=proc), \
                 patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
                result = check_telemetry_daemon()
            self.assertEqual(result["status"], "WARNING")
            self.assertEqual(result["state"], "active_failing")
            self.assertIn("disk I/O error", result["remediation"])
            self.assertEqual(result["sync_health"]["consecutive_failures"], 4)

    def test_check_telemetry_daemon_active_failing_timeout_regression(self):
        """DEF-GATE2-001: Hermetic regression verifying active_failing on consecutive_failures=2 timeout error."""
        failing_payload = {
            "consecutive_failures": 2,
            "status": "error",
            "last_error": "timeout",
        }
        proc = MagicMock(stdout="active\n", stderr="", returncode=0)
        # 1. File-backed via isolated temp state_dir
        (self.state_dir / "telemetry_sync_status.json").write_text(json.dumps(failing_payload), encoding="utf-8")
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            res_disk = check_telemetry_daemon()
        self.assertEqual(res_disk["status"], "WARNING")
        self.assertEqual(res_disk["state"], "active_failing")
        self.assertIn("2 consecutive failure(s): timeout", res_disk["remediation"])
        self.assertIn("agyis sync --service status", res_disk["message"])

        # 2. Explicitly mocked read_sync_status
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.read_sync_status", return_value=failing_payload), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            res_mock = check_telemetry_daemon()
        self.assertEqual(res_mock["status"], "WARNING")
        self.assertEqual(res_mock["state"], "active_failing")
        self.assertIn("2 consecutive failure(s): timeout", res_mock["remediation"])
        self.assertIn("agyis sync --service status", res_mock["message"])

    def test_check_telemetry_daemon_version_drift_warning_and_match(self):
        """Issue #121: Active daemon with mismatched daemon_version surfaces WARNING with restart guidance."""
        import harness

        status_file = self.state_dir / "telemetry_sync_status.json"
        status_file.write_text(
            json.dumps({"status": "ok", "consecutive_failures": 0, "daemon_version": "0.0.1-stale"}),
            encoding="utf-8",
        )
        proc = MagicMock(stdout="active\n", stderr="", returncode=0)
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            drift = check_telemetry_daemon()
        self.assertEqual(drift["status"], "WARNING")
        self.assertEqual(drift["state"], "version_drift")
        self.assertEqual(drift["installed_version"], harness.__version__)
        self.assertIn("0.0.1-stale", drift["remediation"])
        self.assertIn("agyis sync --service restart", drift["remediation"])

        status_file.write_text(
            json.dumps({"status": "ok", "consecutive_failures": 0, "daemon_version": harness.__version__}),
            encoding="utf-8",
        )
        with patch("shutil.which", return_value="/usr/bin/systemctl"), \
             patch("subprocess.run", return_value=proc), \
             patch("harness.telemetry.sync.daemon.compute_telemetry_lag", return_value={}):
            ok_res = check_telemetry_daemon()
        self.assertEqual(ok_res["status"], "OK")
        self.assertEqual(ok_res["state"], "active")

    def test_doctor_summary_accounting_and_legacy_cli_hooks_check(self):
        """DRIFT-P2-04: run_doctor keeps ok <= total_tools, reports antigravity_surfaces, and flags legacy cli hooks.json."""
        from harness.runtime.doctor import run_doctor
        from harness.runtime.hygiene_checks import check_hooks_health

        matrix_path = Path(__file__).resolve().parents[2] / "harness" / "runtime" / "matrix.json"
        fast_ver = subprocess.CompletedProcess(args=["tool"], returncode=0, stdout="v24.22.1\n", stderr="")
        with fast_doctor_probes(), \
             patch("harness.runtime.tool_checks_common.subprocess.run", return_value=fast_ver):
            audit = run_doctor(matrix_path, workspace_root=Path(__file__).resolve().parents[2])
        self.assertLessEqual(audit["summary"]["ok"], audit["summary"]["total_tools"])
        self.assertIn("antigravity_surfaces", audit)
        self.assertIn("cli_bin", audit["antigravity_surfaces"])

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td)
            cli_hooks = fake_home / ".gemini" / "antigravity-cli" / "hooks.json"
            cli_hooks.parent.mkdir(parents=True)
            cli_hooks.write_text("{}", encoding="utf-8")
            with patch.object(Path, "home", return_value=fake_home):
                res = check_hooks_health()
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("Legacy non-symlinked", res["failures"][0])

    def test_print_cli_report_no_color_and_ansi_column_alignment(self):
        """Doctor report emits zero ANSI under NO_COLOR=1 and aligns columns identically when colored."""
        from harness.utils import theme

        sample_audit = {
            "os_family": "linux",
            "hermetic_python_available": "/fake/uv/python3",
            "cli_binary": {
                "status": "OK",
                "agyis_status": "OK",
                "agyis_path": "/home/user/.local/bin/agyis",
            },
            "stale_psl_shims": {
                "status": "OK",
                "details": "No stale PSL shims found in user bin directories.",
            },
            "rea_tooling": {
                "status": "ok",
                "version": "6.9.0",
                "binary": "/usr/local/bin/rea",
                "mcp_configured": True,
                "providers": {
                    "active": ["ghidra"],
                    "details": [
                        {"name": "ghidra", "available": True},
                        {"name": "rizin", "available": False, "reason": "missing"},
                    ],
                },
            },
            "tiers": {
                "tier_1_languages": {
                    "description": "Core Languages",
                    "tools": [
                        {"name": "python3", "status": "OK", "version": "3.12.5", "min_version": "3.12.0", "path": "/usr/bin/python3", "is_shim": False},
                        {"name": "node", "status": "MISSING", "version": None, "min_version": "20.0.0", "path": None, "is_shim": False},
                    ],
                }
            },
            "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 1},
        }
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            with patch("sys.stdout", new_callable=io.StringIO) as out_plain:
                print_cli_report(sample_audit)
                plain = out_plain.getvalue()
        self.assertNotIn("\033[", plain)
        self.assertIn("Stale PSL Shims:", plain)
        self.assertIn("[PASS]", plain)
        self.assertIn("[MISS]", plain)

        with patch.dict(os.environ, {"FORCE_COLOR": "1", "NO_COLOR": "", "TERM": "xterm-256color"}, clear=False):
            with patch("sys.stdout", new_callable=io.StringIO) as out_color:
                print_cli_report(sample_audit)
                colored = out_color.getvalue()
        self.assertIn("\033[", colored)
        self.assertEqual(theme.strip_ansi(colored), plain)

    def test_print_cli_report_shim_info_vs_warn_and_package_engines(self):
        """Doctor report renders [INFO] for mitigated pyenv shims and Package Engines rows."""
        sample_audit = {
            "os_family": "linux",
            "hermetic_python_available": "/home/user/.local/share/uv/python/cpython-3.14.0/bin/python3",
            "package_engines": {
                "status": "ERROR",
                "details": "pnpm 9.15.9 does not satisfy engines.pnpm '>=10.0.0'.",
                "fix_hints": ["corepack enable"],
            },
            "tiers": {
                "tier_1_languages": {
                    "description": "Core Languages",
                    "tools": [
                        {
                            "name": "python",
                            "status": "OK",
                            "version": "3.14.0",
                            "min_version": "3.12.0",
                            "path": "/home/user/.pyenv/shims/python3",
                            "is_shim": True,
                            "shim_details": "pyenv shim active in PATH (hermetic uv Python ready)",
                        },
                        {
                            "name": "node",
                            "status": "WARNING",
                            "version": "22.0.0",
                            "min_version": "20.0.0",
                            "path": "/home/user/conda/bin/node",
                            "is_shim": True,
                            "shim_details": "conda environment active in PATH",
                        },
                    ],
                }
            },
            "summary": {"ok": 1, "warning": 2, "outdated": 0, "missing": 0},
        }
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            print_cli_report(sample_audit)
            out = out_buf.getvalue()
        self.assertIn("Package Engines:", out)
        self.assertIn("corepack enable", out)
        py_line = next(ln for ln in out.splitlines() if "python" in ln and ".pyenv/shims" in ln)
        self.assertIn("[PASS]", py_line)
        self.assertIn("[INFO]", py_line)
        self.assertNotIn("[WARN]", py_line)
        node_line = next(ln for ln in out.splitlines() if "node" in ln and "conda" in ln)
        self.assertIn("[WARN]", node_line)


class TestEngineChecksAndPython314Uplift(unittest.TestCase):
    """Tests check_package_engines, semver comparators, matrix 3.14 uplift, and healing."""

    def test_semver_comparators(self) -> None:
        self.assertTrue(semver_satisfies("10.1.0", ">=10.0.0"))
        self.assertFalse(semver_satisfies("9.15.9", ">=10.0.0"))
        self.assertTrue(semver_satisfies("20.11.1", "^20.11.0"))
        self.assertFalse(semver_satisfies("21.0.0", "^20.11.0"))
        self.assertTrue(semver_satisfies("20.11.5", "~20.11.0"))
        self.assertFalse(semver_satisfies("20.12.0", "~20.11.0"))
        self.assertTrue(semver_satisfies("22.5.0", "^20.0.0 || >=22.0.0"))
        self.assertTrue(semver_satisfies("21.3.0", ">=20.0.0 <22.0.0"))
        self.assertFalse(semver_satisfies("22.0.0", ">=20.0.0 <22.0.0"))
        self.assertTrue(semver_satisfies("20.9.0", "20.0.0 - 22.0.0"))

    def test_check_package_engines_pnpm_mismatch_and_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            skipped = check_package_engines(ws)
            self.assertEqual(skipped["status"], "SKIPPED")

            (ws / "package.json").write_text(
                json.dumps({
                    "name": "purrfect-download-manager",
                    "engines": {"node": ">=20.0.0", "pnpm": ">=10.0.0"},
                    "packageManager": "pnpm@10.0.0",
                }),
                encoding="utf-8",
            )

            def mock_run(cmd, *args, **kwargs):
                tool_bin = str(cmd[0])
                if tool_bin.endswith("node"):
                    return MagicMock(returncode=0, stdout="v22.14.0\n", stderr="")
                if tool_bin.endswith("pnpm"):
                    return MagicMock(returncode=0, stdout="9.15.9\n", stderr="")
                return MagicMock(returncode=1, stdout="", stderr="")

            with patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
                 patch("subprocess.run", side_effect=mock_run):
                res = check_package_engines(ws)

            self.assertEqual(res["status"], "ERROR")
            self.assertTrue(any("9.15.9" in msg and ">=10.0.0" in msg for msg in res["issues"]))
            self.assertIn("corepack enable", res["fix_hints"])
            self.assertTrue(any("corepack prepare pnpm@10.0.0" in h for h in res["fix_hints"]))

            with patch("harness.runtime.doctor.check_cli_binary", return_value={"status": "OK", "agyis_status": "OK"}), \
                 patch("harness.runtime.doctor.check_tool", return_value={"name": "m", "binary": "m", "status": "OK", "path": "/bin/m", "version": "99.0.0", "min_version": "1.0.0", "is_shim": False, "shim_details": None, "is_collision": False, "collision_details": None, "spec": {}}), \
                 patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK", "message": "ok"}), \
                 patch("harness.runtime.doctor.check_database_port_conflicts", return_value={"status": "PASS"}), \
                 patch("harness.runtime.doctor.check_hooks_health", return_value={"status": "OK", "checked_hooks": []}), \
                 patch("harness.runtime.doctor.check_rea_tooling", return_value={"status": "optional_missing", "fast_path": True}), \
                 patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
                 patch("subprocess.run", side_effect=mock_run):
                audit = run_doctor(DEFAULT_MATRIX, workspace_root=ws)
            self.assertEqual(audit["package_engines"]["status"], "ERROR")
            self.assertGreaterEqual(audit["summary"]["warning"], 1)

    def test_matrix_and_healing_recommend_python_314(self) -> None:
        matrix = json.loads(DEFAULT_MATRIX.read_text(encoding="utf-8"))
        py_spec = matrix["tiers"]["tier_1_languages"]["tools"]["python"]
        self.assertEqual(py_spec["min_version"], "3.12.0")
        self.assertEqual(py_spec["recommended"], "3.14.0")
        self.assertEqual(py_spec["heal_strategy"]["install_command"], "uv python install 3.14")

        fake_audit = {
            "os_family": "linux",
            "tiers": {
                "tier_1_languages": {
                    "tools": [{
                        "name": "python",
                        "status": "WARNING",
                        "spec": py_spec,
                    }]
                }
            },
            "cli_binary": {"status": "OK"},
            "duplicate_agents": {"status": "OK"},
            "duplicate_skills": {"status": "PASS"},
            "node_script_hygiene": {"status": "OK"},
            "hooks_health": {"status": "OK"},
            "database_port_conflicts": {"status": "PASS"},
        }
        with patch("shutil.which", side_effect=lambda name: "/usr/bin/uv" if name == "uv" else None), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")) as mock_run:
            actions = heal_environment(fake_audit, DEFAULT_MATRIX)
        mock_run.assert_called_once()
        self.assertEqual(mock_run.call_args[0][0], ["/usr/bin/uv", "python", "install", "3.14"])
        self.assertTrue(any("3.14" in a for a in actions))


class TestReaGlobalSkipAndSmellPrecision(unittest.TestCase):
    """Tests provision_workspace_rea global skip, SM002 JS/PySide6 fixes, and AFF/Hygiene ignores."""

    def test_provision_workspace_rea_skips_when_globally_provisioned(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cfg = root / "config"
            ws = root / "ws"
            ws.mkdir()

            # 1. Not globally provisioned -> calls provision_rea_skill
            with patch("harness.runtime.healing.provision_rea_skill", return_value=ws / ".agents" / "skills" / "reverse-engineer-anything") as mock_prov:
                created, _ = provision_workspace_rea(ws, config_dir=cfg)
            self.assertTrue(created)
            mock_prov.assert_called_once()

            # 2. Standalone global skill present -> skips workspace symlink creation
            standalone_rea = cfg / "skills" / "reverse-engineer-anything"
            standalone_rea.mkdir(parents=True)
            (standalone_rea / "SKILL.md").write_text("# REA\n", encoding="utf-8")
            with patch("harness.runtime.healing.provision_rea_skill") as mock_prov:
                created2, _ = provision_workspace_rea(ws, config_dir=cfg)
            self.assertFalse(created2)
            mock_prov.assert_not_called()

            # 3. Plugin global skill present -> skips workspace symlink creation
            cfg2 = root / "config_plugin"
            plugin_rea = cfg2 / "plugins" / "agyis-harness" / "skills" / "reverse-engineer-anything"
            plugin_rea.mkdir(parents=True)
            (plugin_rea / "SKILL.md").write_text("# Plugin REA\n", encoding="utf-8")
            with patch("harness.runtime.healing.provision_rea_skill") as mock_prov:
                created3, _ = provision_workspace_rea(ws, config_dir=cfg2)
            self.assertFalse(created3)
            mock_prov.assert_not_called()

    def test_sm002_ignores_js_strings_templates_and_comments(self) -> None:
        code = """
import { render, screen } from '@testing-library/react';
describe('Strings and Comments', () => {
    it('does not trigger SM002 inside strings, template literals, or comments', () => {
        const a = "Header({ title: 'x' })";
        const b = 'Button({ onClick: true })';
        const c = `Multiline
            Modal({ open: true })
            and ${fmt('Card(1)')}
        `;
        // Sidebar({ collapsed: true })
        /* Footer({ year: 2026 }) */
        render(<Header />);
        expect(a + b + c).toContain('Header');
    });
});
"""
        smells = audit_file_smells("Strings.test.tsx", content=code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(sm002, [])

        real_call = """
describe('Real Direct Call', () => {
    it('flags actual direct component call after comments', () => {
        // comment before call
        const el = Header({ title: 'Welcome' });
        expect(el).toBeDefined();
    });
});
"""
        smells2 = audit_file_smells("Real.test.tsx", content=real_call)
        sm002_2 = [s for s in smells2 if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002_2), 1)
        self.assertEqual(sm002_2[0].line_number, 5)

    def test_sm002_excludes_qt_and_pyside_classes(self) -> None:
        qt_code = """
from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, CustomQtWidget

def test_qml_component_instantiation():
    app = QApplication([])
    engine = QQmlApplicationEngine()
    comp = QQmlComponent(engine)
    win = QMainWindow()
    w = QWidget()
    custom = CustomQtWidget()
    assert comp is not None and win is not None and w is not None and app is not None and custom is not None
"""
        smells = audit_file_smells("test_qml_view.py", content=qt_code)
        sm002 = [s for s in smells if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(sm002, [])

        react_py_code = """
def test_direct_component_call():
    out = NavHeaderComponent(props={"title": "hi"})
    assert out is not None
"""
        smells_bad = audit_file_smells("test_ui_py.py", content=react_py_code)
        sm002_bad = [s for s in smells_bad if s.rule_id == SmellType.DIRECT_COMPONENT_CALL.value]
        self.assertEqual(len(sm002_bad), 1)

    def test_aff_and_node_hygiene_ignore_static_dirs_min_js_and_gitignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            subprocess.run(["git", "init", "-b", "main"], cwd=ws, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (ws / ".gitignore").write_text("generated/\nignored_script.js\n", encoding="utf-8")
            (ws / "package.json").write_text(json.dumps({"name": "esm-app", "type": "module"}), encoding="utf-8")
            (ws / "src").mkdir()
            (ws / "src" / "app.js").write_text("export const ok = 1;\n", encoding="utf-8")

            monolith_cjs = "const x = require('fs');\n" + ("const cache = new Map();\ncache.set('k', 1);\n" * 450)
            for rel_dir in ("public", "dist-scripts", "out", ".out", "coverage", "generated"):
                d = ws / rel_dir
                d.mkdir(parents=True, exist_ok=True)
                (d / "artifact.js").write_text(monolith_cjs, encoding="utf-8")

            (ws / "src" / "vendor.min.js").write_text(monolith_cjs, encoding="utf-8")
            (ws / "ignored_script.js").write_text("const a = require('path');\n", encoding="utf-8")

            hyg = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(hyg["status"], "OK")
            self.assertEqual(hyg["violations"], [])

            py_files, js_files = _discover_workspace_files(ws)
            self.assertEqual(py_files, [])
            self.assertEqual([p.relative_to(ws).as_posix() for p in js_files], ["src/app.js"])

            smells = audit_structural_smells(ws, target_pkg="src")
            self.assertEqual(smells, [])
            rep = audit_architectural_fitness(workspace_root=ws, target_pkg="src")
            self.assertEqual(rep.status, "PASS")


if __name__ == "__main__":
    unittest.main()
