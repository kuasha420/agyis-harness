#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for Agyis Workstation Doctor and CLI behavior:
- harness.runtime.doctor (run_doctor, print_cli_report, subtle backronym)
- harness.runtime.tool_checks (check_cli_binary, check_stale_psl_shims)
- harness.commands.doctor (cmd_doctor, --json, --heal, exit codes)
- CLI invocation comparison (agyis doctor vs psl doctor)
"""

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from tests.helpers import REPO_ROOT
from harness.cli import main
from harness.commands.doctor import DEFAULT_MATRIX, cmd_doctor
from harness.runtime.doctor import (
    _probe_antigravity_surface_versions,
    _read_json_version,
    check_duplicate_agents,
    check_duplicate_skills,
    check_feature_flags,
    check_hooks_health,
    check_node_script_hygiene,
    check_telemetry_daemon,
    check_tool,
    detect_os_family,
    find_hermetic_uv_python,
    heal_environment,
    parse_version,
    run_doctor,
    run_doctor_checks,
)
from harness.runtime.doctor_report import _render_antigravity_surfaces, print_cli_report
from harness.runtime.tool_checks import (
    _parse_rea_providers,
    check_cli_binary,
    check_rea_tooling,
    check_stale_psl_shims,
    find_rea_binary,
    is_rea_mcp_configured,
    version_less_than,
)


def _fast_doctor_probes():
    """Isolate whole-repo/host sub-probes in CLI structure and parity unit tests."""
    return patch.multiple(
        "harness.runtime.doctor",
        _probe_antigravity_surface_versions=lambda *_a, **_kw: {
            "desktop_version": None,
            "cli_version": None,
            "ide_version": None,
        },
        check_architectural_fitness=MagicMock(return_value={"status": "OK", "score": 100.0}),
        check_database_port_conflicts=MagicMock(return_value={"status": "PASS"}),
        check_duplicate_agents=MagicMock(return_value={"status": "OK"}),
        check_duplicate_skills=MagicMock(return_value={"status": "OK"}),
        check_feature_flags=MagicMock(
            return_value={
                "status": "OK",
                "channel": "stable",
                "enabled_count": 0,
                "total_flags": 5,
                "unknown_flags": [],
                "invalid_values": [],
                "details": "channel=stable | 0/5 enabled",
                "remediation": None,
            }
        ),
        check_hooks_health=MagicMock(return_value={"status": "OK"}),
        check_node_script_hygiene=MagicMock(return_value={"status": "OK"}),
        check_package_engines=MagicMock(return_value={"status": "SKIPPED", "checks": [], "issues": [], "fix_hints": []}),
        check_rea_tooling=MagicMock(return_value={"status": "optional_missing", "fast_path": True}),
        check_telemetry_daemon=MagicMock(return_value={"status": "OK", "message": "ok"}),
        check_telemetry_db_split_brain=MagicMock(return_value={"status": "OK", "divergent_dbs": [], "details": "ok"}),
        check_telemetry_hub_capabilities=MagicMock(return_value={"status": "SKIPPED", "details": "hermetic"}),
    )


class TestDoctorDiagnostics(unittest.TestCase):
    """Tests core doctor diagnostics and subtle backronym presentation."""

    def test_subtle_backronym_in_report(self):
        """Verifies print_cli_report includes the subtle backronym 'Antigravity Immune System'."""
        sample_audit = {
            "os_family": "linux",
            "hermetic_python_available": "/fake/uv/python3",
            "path_environment": "/usr/bin:/bin",
            "cli_binary": {
                "status": "OK",
                "agyis_status": "OK",
                "agyis_path": "/home/user/.local/bin/agyis",
                "details": "ok",
            },
            "duplicate_agents": {"status": "OK", "details": "none"},
            "node_script_hygiene": {"status": "OK", "details": "clean"},
            "hooks_health": {"status": "OK", "checked_hooks": ["anti-drift"], "hooks_path": "hooks.json"},
            "tiers": {
                "tier_1_languages": {
                    "description": "Core Languages",
                    "tools": [
                        {
                            "name": "python",
                            "status": "OK",
                            "version": "3.14.2",
                            "min_version": "3.12.0",
                            "path": "/fake/uv/python3",
                            "is_shim": False,
                            "note": "hermetic uv Python active",
                        }
                    ],
                }
            },
            "summary": {"ok": 5, "warning": 0, "outdated": 0, "missing": 0, "total_tools": 5},
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            print_cli_report(sample_audit)
            output = mock_out.getvalue()

        # Assert subtle backronym, bracketed [INFO] note badge (Mutant #8: doctor_report.py:341), and header presence
        self.assertIn("Antigravity Immune System", output)
        self.assertIn("AGYIS WORKSTATION DOCTOR", output)
        self.assertIn("Agyis Launcher", output)
        self.assertIn("Summary: 5 OK", output)
        self.assertIn("[INFO]", output)
        self.assertIn("hermetic uv Python active", output)

    def test_run_doctor_audit_structure(self):
        """Verifies run_doctor returns all expected keys including cli_binary and stale_psl_shims."""
        self.assertTrue(DEFAULT_MATRIX.exists())

        def mock_run(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "99.0.0"
            return proc

        with patch("subprocess.run", side_effect=mock_run), _fast_doctor_probes():
            audit = run_doctor(DEFAULT_MATRIX)

        self.assertIn("os_family", audit)
        self.assertIn("hermetic_python_available", audit)
        self.assertIn("cli_binary", audit)
        self.assertIn("stale_psl_shims", audit)
        self.assertIn("rea_tooling", audit)
        self.assertIn("tiers", audit)
        self.assertIn("summary", audit)
        self.assertIn("tier_1_languages", audit["tiers"])
        self.assertIn("tier_2_swe_cli", audit["tiers"])
        self.assertIn("tier_3_mesh_host", audit["tiers"])

        with patch("subprocess.run", side_effect=mock_run), \
             _fast_doctor_probes(), \
             patch("harness.runtime.doctor.check_rea_tooling", return_value={"status": "ok"}) as m_rea:
            rea_audit = run_doctor(DEFAULT_MATRIX, rea=True)
            self.assertTrue(rea_audit["rea"])
            self.assertTrue(m_rea.call_args.kwargs.get("rea"))

        # Clean workspace with non-REA config.json keeps rea=False and summary warning=0
        with tempfile.TemporaryDirectory() as clean_ws:
            ws_p = Path(clean_ws)
            (ws_p / ".agyis").mkdir()
            (ws_p / ".agyis" / "config.json").write_text(json.dumps({"rea": False}), encoding="utf-8")
            with _fast_doctor_probes(), \
                 patch("harness.runtime.doctor.check_tool", return_value={"name": "m", "binary": "m", "status": "OK", "path": "/bin/m", "version": "99.0.0", "min_version": "1.0.0", "is_shim": False, "shim_details": None, "is_collision": False, "collision_details": None, "spec": {}}), \
                 patch("harness.runtime.doctor.check_cli_binary", return_value={"status": "OK", "collision": False}), \
                 patch("harness.runtime.doctor.check_stale_psl_shims", return_value={"status": "OK", "stale_shims": [], "count": 0}):
                clean_audit = run_doctor(DEFAULT_MATRIX, workspace_root=ws_p, rea=False)
                self.assertFalse(clean_audit["rea"])
                self.assertEqual(clean_audit["summary"]["warning"], 0)

    def test_run_doctor_missing_matrix_raises_error(self):
        """Verifies run_doctor raises FileNotFoundError for non-existent matrix path."""
        nonexistent = Path("/nonexistent/matrix_xyz_123.json")
        with self.assertRaises(FileNotFoundError):
            run_doctor(nonexistent)


class TestCliBinaryProbes(unittest.TestCase):
    """Tests check_cli_binary() probing agyis primary binary."""

    def test_check_cli_binary_agyis_only_clean(self):
        """Passes with status OK when agyis resolves to a valid harness script."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            agyis_bin = Path(tmp_dir) / "agyis"
            agyis_bin.write_text("#!/usr/bin/env python3\n# agyis launcher\n")

            def mock_which(cmd):
                if cmd == "agyis":
                    return str(agyis_bin)
                return None

            with patch("shutil.which", side_effect=mock_which):
                res = check_cli_binary()
                self.assertEqual(res["status"], "OK")
                self.assertEqual(res["agyis_status"], "OK")
                self.assertEqual(res["agyis_path"], str(agyis_bin))

    def test_check_cli_binary_agyis_missing(self):
        """Yields WARNING when agyis is missing from PATH."""
        def mock_which(cmd):
            return None

        with patch("shutil.which", side_effect=mock_which):
            res = check_cli_binary()
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["agyis_status"], "WARNING")
            self.assertIsNone(res["agyis_path"])
            self.assertIsNotNone(res["remediation"])
            self.assertIn("harness.cli install", res["remediation"])

    def test_check_cli_binary_agyis_foreign(self):
        """Yields WARNING when agyis resolves to a foreign non-harness binary."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            foreign_bin = Path(tmp_dir) / "agyis"
            foreign_bin.write_text("#!/bin/sh\necho 'some unrelated tool'\n")

            with patch("shutil.which", return_value=str(foreign_bin)):
                res = check_cli_binary()
                self.assertEqual(res["status"], "WARNING")
                self.assertEqual(res["agyis_status"], "WARNING")
                self.assertIn("non-harness binary", res["agyis_details"])


class TestDoctorCliCommand(unittest.TestCase):
    """Tests harness.commands.doctor.cmd_doctor execution and flags."""

    def setUp(self):
        self._fast_patch = _fast_doctor_probes()
        self._fast_patch.start()

    def tearDown(self):
        self._fast_patch.stop()

    def test_cmd_doctor_json_mode(self):
        """Verifies cmd_doctor with --json outputs parseable JSON and exits 0."""
        with tempfile.TemporaryDirectory() as tmp_ws:
            args = argparse.Namespace(matrix=DEFAULT_MATRIX, workspace=tmp_ws, json=True, heal=False)

            def mock_run(cmd, *args, **kwargs):
                proc = MagicMock()
                proc.returncode = 0
                proc.stderr = ""
                proc.stdout = "99.0.0"
                return proc

            with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
                 patch("subprocess.run", side_effect=mock_run), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_doctor(args)
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue().strip())
                self.assertIn("os_family", data)
                self.assertIn("cli_binary", data)
                self.assertIn("summary", data)
                self.assertFalse(data["rea"])

    def test_cmd_doctor_human_mode(self):
        """Verifies cmd_doctor without --json outputs human-readable report."""
        args = argparse.Namespace(matrix=DEFAULT_MATRIX, json=False, heal=False)

        def mock_run(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "99.0.0"
            return proc

        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
             patch("subprocess.run", side_effect=mock_run), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_doctor(args)
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("AGYIS WORKSTATION DOCTOR", out)
            self.assertIn("Antigravity Immune System", out)

    def test_cmd_doctor_heal_flag(self):
        """Verifies cmd_doctor with --heal invokes heal_environment."""
        args = argparse.Namespace(matrix=DEFAULT_MATRIX, json=False, heal=True)

        def mock_run(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "99.0.0"
            return proc

        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
             patch("subprocess.run", side_effect=mock_run), \
             patch("harness.runtime.doctor.heal_environment", return_value=["Fixed mock permission"]) as mock_heal, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_doctor(args)
            self.assertEqual(code, 0)
            self.assertTrue(mock_heal.called)
            out = mock_out.getvalue()
            self.assertIn("Executing Auto-Healing...", out)
            self.assertIn("Fixed mock permission", out)

    def test_cmd_doctor_exit_codes_missing_tool(self):
        """Verifies cmd_doctor exits 1 when a required tool is missing."""
        args = argparse.Namespace(matrix=DEFAULT_MATRIX, json=False, heal=False)

        mock_audit = {
            "os_family": "linux",
            "cli_binary": {"status": "OK"},
            "stale_psl_shims": {"status": "OK"},
            "duplicate_agents": {"status": "OK"},
            "node_script_hygiene": {"status": "OK"},
            "hooks_health": {"status": "OK"},
            "tiers": {},
            "summary": {"ok": 5, "warning": 0, "outdated": 0, "missing": 1, "total_tools": 6},
        }

        out_buf = io.StringIO()
        with patch("harness.runtime.doctor.run_doctor", return_value=mock_audit) as mock_run, \
             contextlib.redirect_stdout(out_buf):
            code = cmd_doctor(args)
        self.assertEqual(code, 1)
        self.assertEqual(mock_run.call_count, 1)
        self.assertGreater(len(out_buf.getvalue()), 0)

    def test_agyis_doctor_help_subtle_backronym(self):
        """Verifies 'agyis doctor --help' outputs 'Antigravity Immune System' in its description."""
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            with self.assertRaises(SystemExit) as cm:
                main(["doctor", "--help"], prog="agyis")
            self.assertEqual(cm.exception.code, 0)
            output = mock_out.getvalue()
            self.assertIn("Antigravity Immune System", output)
            self.assertIn("Agyis Workstation Diagnostic & Runtime Guarantee", output)


class TestAgyisVsPslDoctorComparison(unittest.TestCase):
    """Verifies dual behavior and deprecation lifecycle between agyis doctor and psl doctor."""

    def setUp(self):
        self._fast_patch = _fast_doctor_probes()
        self._fast_patch.start()

    def tearDown(self):
        self._fast_patch.stop()

    def test_agyis_doctor_clean_stderr(self):
        """Verifies 'agyis doctor' runs without emitting deprecation warning on stderr."""
        def mock_run(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "99.0.0"
            return proc

        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
             patch("subprocess.run", side_effect=mock_run), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            code = main(["doctor"], prog="agyis")
            self.assertEqual(code, 0)
            self.assertEqual(mock_err.getvalue(), "")
            self.assertIn("AGYIS WORKSTATION DOCTOR", mock_out.getvalue())

    def test_agyis_doctor_json_clean_stdout(self):
        """Verifies 'agyis doctor --json' emits clean JSON on stdout."""
        def mock_run(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "99.0.0"
            return proc

        with patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), \
             patch("subprocess.run", side_effect=mock_run), \
             patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["doctor", "--json"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            data_agyis = json.loads(agyis_out.getvalue().strip())
        self.assertIn("os_family", data_agyis)
        self.assertIn("summary", data_agyis)
        self.assertIn("rea_tooling", data_agyis)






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
        with _fast_doctor_probes(), \
             patch("harness.runtime.doctor.check_cli_binary", return_value=mock_cli), \
             patch("harness.runtime.tool_checks_common.subprocess.run", return_value=fast_ver), \
             patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK", "message": "Telemetry Sync Service (agyis-sync.service is active)"}):
            audit = run_doctor_checks()
            self.assertIn("telemetry_daemon", audit)
            self.assertIn("active", audit["telemetry_daemon"]["message"])

        with _fast_doctor_probes(), \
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
        with _fast_doctor_probes(), \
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


class TestPslDoctor(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("3.12.8"), (3, 12, 8))
        self.assertEqual(parse_version("10.5"), (10, 5))
        self.assertEqual(parse_version("v20.11.0"), (20, 11, 0))
        self.assertEqual(parse_version("git version 2.55.0"), (2, 55, 0))
        self.assertEqual(parse_version("unknown"), (0,))

    def test_version_comparisons(self):
        self.assertEqual(parse_version("v3.12.0"), parse_version("3.12.0"))
        self.assertGreater(parse_version("3.12.8"), parse_version("3.12.0"))
        self.assertLess(parse_version("3.10.13"), parse_version("3.12.0"))
        self.assertGreater(parse_version("10.5.0"), parse_version("8.7.0"))
        self.assertEqual(parse_version("OpenSSH_9.5p1"), (9, 5, 1))

    def test_detect_os_family(self):
        os_fam = detect_os_family()
        self.assertIn(os_fam, ("arch", "debian", "fedora", "darwin", "linux", "windows"))

    def test_check_tool_missing(self):
        spec = {
            "binary": "nonexistent_binary_xyz_12345",
            "min_version": "1.0.0",
        }
        res = check_tool("nonexistent", spec)
        self.assertEqual(res["status"], "MISSING")
        self.assertIsNone(res["path"])

    def test_check_tool_optional_missing(self):
        spec = {
            "binary": "nonexistent_binary_xyz_12345",
            "optional": True,
        }
        res = check_tool("optional_nonexistent", spec)
        self.assertEqual(res["status"], "OPTIONAL_MISSING")

    def test_check_tool_existing(self):
        spec = {
            "binary": "git",
            "min_version": "2.0.0",
            "version_command": "git --version",
            "version_regex": r"git version\s+([0-9]+\.[0-9]+\.[0-9]+)",
        }
        res = check_tool("git", spec)
        self.assertEqual(res["status"], "OK")
        self.assertIsNotNone(res["path"])
        self.assertIsNotNone(res["version"])

    def test_find_hermetic_uv_python(self):
        # Verify function executes without crash and returns Path or None
        herm = find_hermetic_uv_python()
        if herm is not None:
            self.assertTrue(herm.exists())
            self.assertTrue(herm.name.lower().startswith("python"))

    def test_run_doctor_with_canonical_matrix(self):
        matrix_path = REPO_ROOT / "harness/runtime/matrix.json"
        self.assertTrue(matrix_path.exists())

        def mock_run(cmd, *args, **kwargs):
            proc = unittest.mock.MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            cmd_str = str(cmd)
            if "python" in cmd_str:
                proc.stdout = "Python 3.12.8"
            elif "uv" in cmd_str:
                proc.stdout = "uv 0.5.2"
            elif "node" in cmd_str:
                proc.stdout = "v22.0.0"
            elif "pnpm" in cmd_str:
                proc.stdout = "9.15.0"
            elif "git" in cmd_str:
                proc.stdout = "git version 2.45.0"
            elif "gh" in cmd_str:
                proc.stdout = "gh version 2.50.0"
            elif "rg" in cmd_str:
                proc.stdout = "ripgrep 14.1.0"
            elif "fd" in cmd_str:
                proc.stdout = "fd 9.0.0"
            elif "ssh" in cmd_str:
                proc.stdout = "OpenSSH_9.5"
            else:
                proc.stdout = "99.0.0"
            return proc

        with patch("subprocess.run", side_effect=mock_run), _fast_doctor_probes():
            audit = run_doctor(matrix_path)

        self.assertIn("os_family", audit)
        self.assertIn("tiers", audit)
        self.assertIn("summary", audit)
        self.assertIn("tier_1_languages", audit["tiers"])
        self.assertIn("tier_2_swe_cli", audit["tiers"])
        self.assertIn("tier_3_mesh_host", audit["tiers"])
        self.assertGreater(audit["summary"]["total_tools"], 5)

    def test_check_tool_uv_candidate_paths(self):
        """Candidate user paths ~/.local/bin/uv and ~/.cargo/bin/uv are probed when uv is not in PATH."""
        spec = {
            "binary": "uv",
            "min_version": "0.4.0",
            "version_command": "uv --version",
            "version_regex": r"uv\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)",
        }
        with tempfile.TemporaryDirectory() as tmp_home:
            fake_home = Path(tmp_home)
            fake_uv = fake_home / ".local/bin/uv"
            fake_uv.parent.mkdir(parents=True)
            fake_uv.write_text("#!/bin/sh\n")
            fake_uv.chmod(0o755)

            mock_proc = unittest.mock.MagicMock()
            mock_proc.stdout = "uv 0.5.2"
            mock_proc.stderr = ""
            with patch("shutil.which", return_value=None), \
                 patch("pathlib.Path.home", return_value=fake_home), \
                 patch("subprocess.run", return_value=mock_proc):
                res = check_tool("uv", spec)
                self.assertEqual(res["status"], "OK")
                self.assertEqual(res["path"], str(fake_uv))
                self.assertEqual(res["version"], "0.5.2")

    def test_check_stale_psl_shims_detects_and_heals_only_agyis_shims(self):
        """Detects and unlinks Agyis/PSL shims while leaving non-Agyis scripts and binaries untouched."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            user_bin = Path(tmp_dir) / "user_bin"
            other_bin = Path(tmp_dir) / "other_bin"
            user_bin.mkdir(parents=True)
            other_bin.mkdir(parents=True)

            agyis_psl = user_bin / "psl"
            agyis_psl.write_text("#!/usr/bin/env python3\nfrom harness.cli import deprecated_psl_main\n", encoding="utf-8")
            agyis_doc = user_bin / "psl-doctor"
            agyis_doc.write_text("#!/usr/bin/env python3\nfrom harness.runtime.doctor import deprecated_psl_doctor_main\n", encoding="utf-8")

            foreign_script = other_bin / "psl"
            foreign_script.write_text("#!/bin/sh\necho 'custom non-agyis script'\n", encoding="utf-8")
            foreign_elf = other_bin / "psl-audit"
            foreign_elf.write_bytes(b"\x7fELF\x02\x01\x01\x01harness.cli")

            res = check_stale_psl_shims(bin_dirs=[user_bin, other_bin])
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(sorted(res["stale_shims"]), sorted([str(agyis_psl), str(agyis_doc)]))

            matrix_path = REPO_ROOT / "harness/runtime/matrix.json"
            audit = {
                "os_family": "linux",
                "cli_binary": {"status": "OK", "collision": False},
                "stale_psl_shims": res,
                "tiers": {},
            }
            with patch("shutil.which", return_value="/usr/bin/uv"):
                actions = heal_environment(audit, matrix_path)

            self.assertFalse(agyis_psl.exists())
            self.assertFalse(agyis_doc.exists())
            self.assertTrue(foreign_script.exists())
            self.assertTrue(foreign_elf.exists())
            self.assertTrue(any("stale PSL shim" in a for a in actions))

            res_after = check_stale_psl_shims(bin_dirs=[user_bin, other_bin])
            self.assertEqual(res_after["status"], "OK")
            self.assertEqual(res_after["stale_shims"], [])

    def test_check_stale_psl_shims_handles_symlinks(self):
        """Detects Agyis-targeted symlinks while ignoring unrelated symlinks."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            user_bin = Path(tmp_dir) / "bin"
            user_bin.mkdir(parents=True)
            agyis_link = user_bin / "psl"
            agyis_link.symlink_to("/opt/agyis-harness/bin/agyis")
            other_link = user_bin / "psl-audit"
            other_link.symlink_to("/usr/bin/unrelated-tool")

            res = check_stale_psl_shims(bin_dirs=[user_bin])
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["stale_shims"], [str(agyis_link)])

    def test_check_stale_psl_shims_uses_env_bin_dirs(self):
        """Inspects AGYIS_BIN_DIR and AGYIS_AUX_BIN_DIRS when bin_dirs is omitted."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_bin = Path(tmp_dir) / "env_bin"
            aux_bin = Path(tmp_dir) / "aux_bin"
            env_bin.mkdir(parents=True)
            aux_bin.mkdir(parents=True)
            s1 = env_bin / "psl"
            s1.write_text("#!/usr/bin/env python3\nfrom harness.cli import main\n", encoding="utf-8")
            s2 = aux_bin / "psl-inventory"
            s2.write_text("#!/usr/bin/env python3\n# agyis-harness\n", encoding="utf-8")

            with patch.dict(os.environ, {"AGYIS_BIN_DIR": str(env_bin), "AGYIS_AUX_BIN_DIRS": os.pathsep.join([str(aux_bin), str(env_bin), "/usr/bin"])}):
                from harness.runtime.tool_checks import _default_user_bin_dirs
                dirs = _default_user_bin_dirs()
                if os.name == "nt":
                    self.assertEqual(dirs[:2], [env_bin, aux_bin])
                else:
                    self.assertEqual(dirs, [env_bin, aux_bin])
                res = check_stale_psl_shims()
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(sorted(res["stale_shims"]), sorted([str(s1), str(s2)]))

    def test_check_stale_psl_shims_ignores_system_dirs(self):
        """Never flags shims inside system bin directories such as /usr/bin or /bin."""
        res = check_stale_psl_shims(bin_dirs=[Path("/usr/bin"), Path("/bin")])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["stale_shims"], [])

    def test_check_cli_binary_reexported(self):
        """Verifies check_cli_binary is re-exported from harness.runtime.doctor and returns required keys."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_agyis = Path(tmp_dir) / "agyis"
            fake_agyis.write_text("#!/bin/sh\n# harness agyis\n")

            with patch("shutil.which", return_value=str(fake_agyis)):
                res = check_cli_binary()
                self.assertIn("status", res)
                self.assertIn("primary_binary", res)
                self.assertIn("agyis_path", res)
                self.assertEqual(res["primary_binary"], "agyis")

    def test_check_duplicate_agents_none(self):
        """Passes when no duplicate agent definitions exist between standalone config and plugins."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg = Path(tmp_dir)
            (cfg / "agents").mkdir(parents=True)
            (cfg / "plugins" / "my-plugin" / "agents").mkdir(parents=True)

            (cfg / "agents" / "agent-a.md").write_text("# Agent A\n")
            (cfg / "plugins" / "my-plugin" / "agents" / "agent-b.md").write_text("# Agent B\n")

            res = check_duplicate_agents(config_dir=cfg)
            self.assertEqual(res["status"], "OK")
            self.assertEqual(res["duplicates"], [])
            self.assertIsNone(res["remediation"])

    def test_check_duplicate_agents_found(self):
        """Detects duplicate agent definitions between standalone config and plugins."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg = Path(tmp_dir)
            (cfg / "agents").mkdir(parents=True)
            (cfg / "plugins" / "my-plugin" / "agents").mkdir(parents=True)

            (cfg / "agents" / "shared-agent.md").write_text("# Standalone Agent\n")
            (cfg / "plugins" / "my-plugin" / "agents" / "shared-agent.md").write_text("# Plugin Agent\n")

            res = check_duplicate_agents(config_dir=cfg)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("shared-agent.md", res["duplicates"])
            self.assertIsNotNone(res["remediation"])
            self.assertEqual(len(res["duplicate_items"]), 1)

    def test_check_node_script_hygiene_non_esm(self):
        """Non-ESM package (no 'type': 'module') passes node script hygiene with status OK."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "cjs-pkg"}), encoding="utf-8")
            (ws / "index.js").write_text("const x = require('x');\nmodule.exports = x;\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertFalse(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_node_script_hygiene_esm_clean(self):
        """ESM package ('type': 'module') with pure ESM scripts and .cjs files passes with status OK."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "esm-pkg", "type": "module"}), encoding="utf-8")
            (ws / "index.js").write_text("import x from 'x';\nexport default x;\n", encoding="utf-8")
            (ws / "helper.cjs").write_text("const x = require('x');\nmodule.exports = x;\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertTrue(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_node_script_hygiene_esm_violations(self):
        """ESM package ('type': 'module') flags .js files containing CommonJS syntax with status WARNING."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "esm-pkg", "type": "module"}), encoding="utf-8")
            (ws / "broken.js").write_text("const path = require('path');\nmodule.exports = {};\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "WARNING")
            self.assertTrue(res["is_esm"])
            self.assertEqual(len(res["violations"]), 1)
            self.assertIn("broken.js", res["violations"][0]["file"])
            self.assertIsNotNone(res["remediation"])

    def test_check_node_script_hygiene_guarded_umd_ok_and_unguarded_cjs_warn(self):
        """ESM package allows typeof-guarded UMD browser scripts while catching unguarded CommonJS lines."""
        board_dir = REPO_ROOT / "harness" / "fleet" / "assets" / "board"
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "esm-umd-pkg", "type": "module"}), encoding="utf-8")
            # Copy actual guarded UMD Fleet Board assets + synthetic exports-guarded UMD file
            for fname in ("app.js", "bridge.js", "graph.js"):
                (ws / fname).write_text((board_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
            (ws / "umd_exports.js").write_text(
                "(function (root, factory) {\n"
                "  const url = 'https://example.com';\n"
                "  const dep = typeof require === 'function' ? require('./dep.js') : null;\n"
                "  const api = factory(dep);\n"
                "  if (typeof exports === 'object') exports.api = api;\n"
                "  if (typeof module === 'object' && module.exports) module.exports = api;\n"
                "  if (typeof module === 'object' && module.exports) module.exports.api = api;\n"
                "})(globalThis, function () { return {}; });\n",
                encoding="utf-8",
            )
            (ws / "url_before_guard.js").write_text(
                "const u = 'https://example.com'; if (typeof require === 'function') require('./dep.js');\n",
                encoding="utf-8",
            )

            ok_res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(ok_res["status"], "OK")
            self.assertTrue(ok_res["is_esm"])
            self.assertEqual(ok_res["violations"], [])

            # Unguarded require(, module.exports, exports., mixed line, comment/string bypasses, and mismatched guards must trigger WARNING
            (ws / "unguarded_req.js").write_text("const fs = require('fs');\n", encoding="utf-8")
            (ws / "unguarded_mod.js").write_text(
                "if (typeof module === 'object' && module.exports) module.exports = {};\n"
                "module.exports = { leaked: true };\n",
                encoding="utf-8",
            )
            (ws / "unguarded_exp.js").write_text("exports.helper = () => 1;\n", encoding="utf-8")
            (ws / "mixed_line.js").write_text(
                "if (typeof module === 'object' && module.exports) module.exports = require('./x.js');\n",
                encoding="utf-8",
            )
            (ws / "comment_bypass.js").write_text(
                "/* typeof require */ const fs = require('fs');\n",
                encoding="utf-8",
            )
            (ws / "line_comment_bypass.js").write_text(
                "// typeof require && require('fs');\n",
                encoding="utf-8",
            )
            (ws / "string_bypass.js").write_text(
                "const s = 'typeof require'; require('fs');\n",
                encoding="utf-8",
            )
            (ws / "mismatched_mod_guard.js").write_text(
                "if (typeof exports === 'object') module.exports = {};\n",
                encoding="utf-8",
            )
            (ws / "mismatched_exp_guard.js").write_text(
                "if (typeof module === 'object') exports.foo = 1;\n",
                encoding="utf-8",
            )

            warn_res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(warn_res["status"], "WARNING")
            self.assertTrue(warn_res["is_esm"])
            by_file = {v["file"]: v["patterns"] for v in warn_res["violations"]}
            self.assertEqual(
                by_file,
                {
                    "unguarded_req.js": ["require("],
                    "unguarded_mod.js": ["module.exports"],
                    "unguarded_exp.js": ["exports."],
                    "mixed_line.js": ["require("],
                    "comment_bypass.js": ["require("],
                    "line_comment_bypass.js": ["require("],
                    "string_bypass.js": ["require("],
                    "mismatched_mod_guard.js": ["module.exports"],
                    "mismatched_exp_guard.js": ["exports."],
                },
            )

    def test_check_node_script_hygiene_ignores_rust_target_and_build_artifacts(self):
        """ESM package ignores CJS scripts generated in target/doc, .turbo, out, etc."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "polyglot-esm", "type": "module"}), encoding="utf-8")
            (ws / "src").mkdir()
            (ws / "src" / "index.js").write_text("export const x = 1;\n", encoding="utf-8")

            # Cargo doc output
            target_doc = ws / "target" / "doc" / "static.files"
            target_doc.mkdir(parents=True)
            (target_doc / "search.js").write_text("var search = require('search');\nmodule.exports = search;\n", encoding="utf-8")

            # Turbo cache output
            turbo_dir = ws / ".turbo" / "cache"
            turbo_dir.mkdir(parents=True)
            (turbo_dir / "cache.js").write_text("module.exports = {};\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertTrue(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_tool_pyenv_shim_downgrades_with_hermetic_uv(self):
        """pyenv shim downgrades WARNING -> OK when hermetic uv python exists and version >= min_version."""
        spec = {
            "binary": "python3",
            "min_version": "3.12.0",
            "version_command": "python3 --version",
            "version_regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            shim_py = root / ".pyenv" / "shims" / "python3"
            shim_py.parent.mkdir(parents=True)
            shim_py.write_text("#!/bin/sh\n", encoding="utf-8")
            shim_py.chmod(0o755)

            uv_py = root / "uv_python" / "bin" / "python3"
            uv_py.parent.mkdir(parents=True)
            uv_py.write_text("#!/bin/sh\n", encoding="utf-8")
            uv_py.chmod(0o755)

            ok_proc = MagicMock(returncode=0, stdout="Python 3.14.0\n", stderr="")
            with patch("shutil.which", return_value=str(shim_py)), \
                 patch("subprocess.run", return_value=ok_proc):
                res_ok = check_tool("python", spec, hermetic_python_path=uv_py)
                self.assertEqual(res_ok["status"], "OK")
                self.assertTrue(res_ok["is_shim"])
                self.assertTrue(res_ok["shim_mitigated"])
                self.assertIn("hermetic uv Python ready", res_ok["shim_details"])

                res_no_herm = check_tool("python", spec, hermetic_python_path=None)
                self.assertEqual(res_no_herm["status"], "WARNING")
                self.assertTrue(res_no_herm["is_shim"])

            old_proc = MagicMock(returncode=0, stdout="Python 3.10.12\n", stderr="")
            with patch("shutil.which", return_value=str(shim_py)), \
                 patch("subprocess.run", return_value=old_proc):
                res_old = check_tool("python", spec, hermetic_python_path=uv_py)
                self.assertEqual(res_old["status"], "OUTDATED")

    def test_check_rea_tooling_timeout_floor_retry_and_providers_fallback(self):
        """check_rea_tooling enforces >=5.0s version timeout, retries once, and falls back to server_identity.version."""
        seen_timeouts = []
        version_calls = {"count": 0}

        def mock_retry_then_ok(cmd, *args, **kwargs):
            if "--version" in cmd:
                seen_timeouts.append(kwargs.get("timeout"))
                version_calls["count"] += 1
                if version_calls["count"] == 1:
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=5.0)
                return MagicMock(returncode=0, stdout="rea 6.9.0\n", stderr="")
            if "-v" in cmd or "node" in str(cmd[0]):
                return MagicMock(returncode=0, stdout="v24.22.1\n", stderr="")
            return MagicMock(returncode=0, stdout=json.dumps({"analysis_provider_candidates": []}), stderr="")

        with patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_retry_then_ok):
            res = check_rea_tooling(timeout=1.0, rea=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["version"], "6.9.0")
        self.assertEqual(version_calls["count"], 2)
        self.assertTrue(all(t >= 5.0 for t in seen_timeouts))

        def mock_empty_ver_fallback(cmd, *args, **kwargs):
            if "--version" in cmd:
                return MagicMock(returncode=0, stdout="", stderr="")
            if "-v" in cmd or "node" in str(cmd[0]):
                return MagicMock(returncode=0, stdout="v24.22.1\n", stderr="")
            return MagicMock(
                returncode=0,
                stdout=json.dumps({"server_identity": {"version": "6.9.0"}, "analysis_provider_candidates": []}),
                stderr="",
            )

        with patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_empty_ver_fallback):
            res_fb = check_rea_tooling(timeout=2.0, rea=True)
        self.assertEqual(res_fb["status"], "ok")
        self.assertEqual(res_fb["version"], "6.9.0")

    def test_check_hooks_health_canonical(self):
        """Canonical repo hooks.json passes health audit with status OK and all 5 hooks verified."""
        res = check_hooks_health()
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["failures"], [])
        self.assertIsNone(res["remediation"])
        expected_hooks = {"anti-drift", "anti-loop", "command-safety", "compactor", "verification-fence"}
        self.assertTrue(expected_hooks.issubset(set(res["checked_hooks"])))

    def test_check_hooks_health_missing_file(self):
        """Missing hooks.json yields WARNING with diagnostic failures and remediation."""
        missing = Path("/nonexistent/hooks/path/hooks.json")
        res = check_hooks_health(hooks_path=missing)
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["checked_hooks"], [])
        self.assertGreater(len(res["failures"]), 0)
        self.assertIsNotNone(res["remediation"])
        self.assertIn("not found", res["failures"][0])

    def test_check_hooks_health_malformed_json(self):
        """Malformed JSON in hooks.json yields WARNING with parsing failure."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write("{bad json content:")
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["checked_hooks"], [])
            self.assertGreater(len(res["failures"]), 0)
            self.assertIn("Malformed hooks.json", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_check_hooks_health_empty_hooks(self):
        """hooks.json with no hook commands yields WARNING, except empty standalone user config when active hooks exist."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write("{}")
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["checked_hooks"], [])
            self.assertIn("No hook commands found", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td)
            user_cfg_hooks = fake_home / ".gemini" / "config" / "hooks.json"
            plugin_hooks = fake_home / ".gemini" / "config" / "plugins" / "agyis-harness" / "hooks.json"
            user_cfg_hooks.parent.mkdir(parents=True, exist_ok=True)
            plugin_hooks.parent.mkdir(parents=True, exist_ok=True)

            valid_plugin_payload = json.dumps({
                "anti-drift": {
                    "PreToolUse": [{
                        "hooks": [{"command": "python3 -m harness.hooks.runner anti-drift"}]
                    }]
                }
            })

            # Case 2: empty standalone ~/.gemini/config/hooks.json + valid plugin hooks -> OK
            user_cfg_hooks.write_text('{"hooks": {}}', encoding="utf-8")
            plugin_hooks.write_text(valid_plugin_payload, encoding="utf-8")
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, plugin_hooks]):
                ok_res = check_hooks_health(hooks_path=None)
            self.assertEqual(ok_res["status"], "OK")
            self.assertEqual(ok_res["failures"], [])
            self.assertIsNone(ok_res["remediation"])
            self.assertIn("anti-drift", ok_res["checked_hooks"])

            # Case 3: malformed standalone ~/.gemini/config/hooks.json + valid plugin hooks -> WARNING
            user_cfg_hooks.write_text("{broken json", encoding="utf-8")
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, plugin_hooks]):
                bad_json_res = check_hooks_health(hooks_path=None)
            self.assertEqual(bad_json_res["status"], "WARNING")
            self.assertTrue(any("Malformed hooks.json" in f for f in bad_json_res["failures"]))

            # Case 4: empty standalone ~/.gemini/config/hooks.json and NO other hooks -> WARNING
            user_cfg_hooks.write_text('{"hooks": {}}', encoding="utf-8")
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks]):
                only_empty_res = check_hooks_health(hooks_path=None)
            self.assertEqual(only_empty_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f for f in only_empty_res["failures"]))

            # Case 5: empty plugin hooks.json (even when another target has valid hooks) -> WARNING
            plugin_hooks.write_text('{"hooks": {}}', encoding="utf-8")
            alt_hooks = fake_home / "workspace_hooks.json"
            alt_hooks.write_text(valid_plugin_payload, encoding="utf-8")
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[plugin_hooks, alt_hooks]):
                empty_plugin_res = check_hooks_health(hooks_path=None)
            self.assertEqual(empty_plugin_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f and str(plugin_hooks) in f for f in empty_plugin_res["failures"]))

            # Case 6: symlinked ~/.gemini/config/hooks.json -> empty plugin hooks.json (with valid alt hooks) -> WARNING
            user_cfg_hooks.unlink()
            user_cfg_hooks.symlink_to(plugin_hooks)
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, alt_hooks]):
                symlink_empty_res = check_hooks_health(hooks_path=None)
            self.assertEqual(symlink_empty_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f for f in symlink_empty_res["failures"]))
            user_cfg_hooks.unlink()

            # Case 7: explicit check_hooks_health(hooks_path=user_cfg_hooks) on empty user config -> WARNING
            user_cfg_hooks.write_text('{"hooks": {}}', encoding="utf-8")
            explicit_user_res = check_hooks_health(hooks_path=user_cfg_hooks)
            self.assertEqual(explicit_user_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f for f in explicit_user_res["failures"]))

            # Case 8: empty user_cfg_hooks + broken -m module in plugin hooks -> WARNING with BOTH errors
            plugin_hooks.write_text(
                json.dumps({
                    "broken": {
                        "PreToolUse": [{
                            "hooks": [{"command": "python3 -m totally_missing_mod_xyz"}]
                        }]
                    }
                }),
                encoding="utf-8",
            )
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, plugin_hooks]):
                broken_mod_res = check_hooks_health(hooks_path=None)
            self.assertEqual(broken_mod_res["status"], "WARNING")
            self.assertTrue(any("Failed to load hook module" in f for f in broken_mod_res["failures"]))
            self.assertTrue(any("No hook commands found" in f for f in broken_mod_res["failures"]))

            # Case 9: cwd/hooks.json symlinks to real non-symlink empty user_cfg_hooks -> WARNING (non_user_resolved check)
            fake_cwd = fake_home / "ws_cwd"
            fake_cwd.mkdir(parents=True, exist_ok=True)
            cwd_hooks_link = fake_cwd / "hooks.json"
            cwd_hooks_link.symlink_to(user_cfg_hooks)
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks.Path.cwd", return_value=fake_cwd), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, alt_hooks]):
                cwd_alias_res = check_hooks_health(hooks_path=None)
            self.assertEqual(cwd_alias_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f for f in cwd_alias_res["failures"]))

            # Case 10: user_cfg_hooks symlinks to unrelated empty file (outside non_user_resolved) -> WARNING
            other_empty = fake_home / "other_empty.json"
            other_empty.write_text('{"hooks": {}}', encoding="utf-8")
            user_cfg_hooks.unlink()
            user_cfg_hooks.symlink_to(other_empty)
            with patch("harness.runtime.hygiene_checks.Path.home", return_value=fake_home), \
                 patch("harness.runtime.hygiene_checks._collect_hooks_targets", return_value=[user_cfg_hooks, alt_hooks]):
                sym_other_res = check_hooks_health(hooks_path=None)
            self.assertEqual(sym_other_res["status"], "WARNING")
            self.assertTrue(any("No hook commands found" in f for f in sym_other_res["failures"]))

    def test_check_hooks_health_unknown_hook(self):
        """hooks.json referencing unknown hook runner argument yields WARNING."""
        content = json.dumps({
            "test-guard": {
                "PreToolUse": [{
                    "hooks": [{"command": "python3 -m harness.hooks.runner totally-unknown-hook-name"}]
                }]
            }
        })
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write(content)
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("totally-unknown-hook-name", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_check_hooks_health_import_failure(self):
        """hooks.json referencing unimportable module yields WARNING."""
        content = json.dumps({
            "test-guard": {
                "PreToolUse": [{
                    "hooks": [{"command": "python3 -m completely_nonexistent_hook_module_xyz"}]
                }]
            }
        })
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write(content)
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("Failed to load hook module", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_run_doctor_with_hooks_health(self):
        """run_doctor includes hooks_health and reflects warnings in summary."""
        matrix_path = REPO_ROOT / "harness/runtime/matrix.json"

        def mock_run(cmd, *args, **kwargs):
            proc = unittest.mock.MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "1.0.0"
            return proc

        with patch("subprocess.run", side_effect=mock_run), \
             _fast_doctor_probes(), \
             patch("harness.runtime.doctor.check_hooks_health", check_hooks_health):
            audit = run_doctor(matrix_path)
            self.assertIn("hooks_health", audit)
            self.assertIn(audit["hooks_health"]["status"], ("OK", "WARNING"))

    def test_check_feature_flags_ok_on_unrelated_keys_and_warning_on_unknown_feature(self):
        """check_feature_flags returns OK on {'rea': False} and WARNING on unknown 'features' keys."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            (ws_dir / ".agyis").mkdir(parents=True)
            ws_cfg = ws_dir / ".agyis" / "config.json"
            ws_cfg.write_text(json.dumps({"rea": False}), encoding="utf-8")

            clean_env = {
                k: v for k, v in os.environ.items() if not k.startswith("AGYIS_FEATURE_")
            }
            clean_env.update({
                "AGYIS_CONFIG_DIR": str(cfg_dir),
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURES": "",
            })
            with patch.dict(os.environ, clean_env, clear=True):
                ok_res = check_feature_flags(workspace_root=ws_dir)
                self.assertEqual(ok_res["status"], "OK")
                self.assertEqual(ok_res["unknown_flags"], [])
                self.assertEqual(ok_res["invalid_values"], [])

                ws_cfg.write_text(
                    json.dumps({"rea": False, "features": {"unknown_beta_flag": True}}),
                    encoding="utf-8",
                )
                warn_res = check_feature_flags(workspace_root=ws_dir)
                self.assertEqual(warn_res["status"], "WARNING")
                self.assertEqual(warn_res["unknown_flags"][0]["flag"], "unknown_beta_flag")

    def test_run_doctor_feature_flags_warning_and_report_rendering(self):
        """run_doctor tallies feature_flags WARNING in summary and print_cli_report renders Feature Flags row."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            (ws_dir / ".agyis").mkdir(parents=True)
            ws_cfg = ws_dir / ".agyis" / "config.json"
            ws_cfg.write_text(
                json.dumps({"rea": False, "features": {"unknown_beta_flag": True}}),
                encoding="utf-8",
            )
            clean_env = {
                k: v for k, v in os.environ.items() if not k.startswith("AGYIS_FEATURE_")
            }
            clean_env.update({
                "AGYIS_CONFIG_DIR": str(cfg_dir),
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURES": "",
            })
            with patch.dict(os.environ, clean_env, clear=True), \
                 _fast_doctor_probes(), \
                 patch("harness.runtime.doctor.check_feature_flags", wraps=check_feature_flags), \
                 patch("harness.runtime.doctor.check_tool", return_value={"name": "m", "binary": "m", "status": "OK", "path": "/bin/m", "version": "99.0.0", "min_version": "1.0.0", "is_shim": False, "shim_details": None, "is_collision": False, "collision_details": None, "spec": {}}), \
                 patch("harness.runtime.doctor.check_cli_binary", return_value={"status": "OK", "collision": False}), \
                 patch("harness.runtime.doctor.check_stale_psl_shims", return_value={"status": "OK", "stale_shims": [], "count": 0}):
                doc_audit = run_doctor(DEFAULT_MATRIX, workspace_root=ws_dir, rea=False)

            self.assertEqual(doc_audit["feature_flags"]["status"], "WARNING")
            self.assertEqual(doc_audit["summary"]["warning"], 1)

            out_buf = io.StringIO()
            with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), contextlib.redirect_stdout(out_buf):
                print_cli_report(doc_audit)
            rendered = out_buf.getvalue()
            self.assertIn("Feature Flags:", rendered)
            self.assertIn("[WARN]", rendered)
            self.assertIn("1 unknown", rendered)

            ok_report_audit = {
                "os_family": "linux",
                "feature_flags": {
                    "status": "OK",
                    "channel": "stable",
                    "enabled_count": 0,
                    "total_flags": 5,
                },
                "tiers": {},
                "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0},
            }
            ok_buf = io.StringIO()
            with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), contextlib.redirect_stdout(ok_buf):
                print_cli_report(ok_report_audit)
            ok_rendered = ok_buf.getvalue()
            self.assertIn("Feature Flags:", ok_rendered)
            self.assertIn("[PASS]", ok_rendered)
            self.assertIn("channel=stable | 0/5 enabled", ok_rendered)

    def test_heal_duplicates_hooks_and_db_preserves_exception_details(self):
        """P2-RT-2: _heal_duplicates_hooks_and_db surfaces exception messages instead of dropping them."""
        from harness.runtime.healing import _heal_duplicates_hooks_and_db

        audit = {
            "duplicate_agents": {"status": "WARNING", "remediation": "run agent cleanup"},
            "duplicate_skills": {"status": "WARNING", "remediation": "run skill cleanup"},
            "hooks_health": {"status": "WARNING", "remediation": "run sync surfaces"},
        }
        with patch("harness.delivery.installer.PluginInstaller", side_effect=RuntimeError("agent-boom")), \
             patch("harness.delivery.surfaces.enforce_single_source_skills", side_effect=RuntimeError("skill-boom")), \
             patch("harness.delivery.surfaces.sync_surfaces", side_effect=RuntimeError("hooks-boom")):
            actions = _heal_duplicates_hooks_and_db(audit, workspace_dir=None)

        joined = "\n".join(actions)
        self.assertIn("agent-boom", joined)
        self.assertIn("run agent cleanup", joined)
        self.assertIn("skill-boom", joined)
        self.assertIn("run skill cleanup", joined)
        self.assertIn("hooks-boom", joined)
        self.assertIn("run sync surfaces", joined)

    def test_read_json_version_and_probe_antigravity_surfaces(self):
        """Covers _read_json_version edge cases, _probe_antigravity_surface_versions, and _render_antigravity_surfaces."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = root / "missing.json"
            non_dict = root / "array.json"
            non_dict.write_text("[]", encoding="utf-8")
            empty_keys = root / "empty.json"
            empty_keys.write_text(json.dumps({"ideVersion": "", "version": None}), encoding="utf-8")
            valid = root / "valid.json"
            valid.write_text(json.dumps({"ideVersion": "", "version": "2.43.1"}), encoding="utf-8")

            self.assertIsNone(_read_json_version([missing], ("version",)))
            self.assertIsNone(_read_json_version([non_dict], ("version",)))
            self.assertIsNone(_read_json_version([empty_keys], ("ideVersion", "version")))
            self.assertEqual(
                _read_json_version([missing, non_dict, empty_keys, valid], ("ideVersion", "version")),
                "2.43.1",
            )

            # Valid CLI rc=0 with semver asserts subprocess.run kwargs (capture_output=True, text=True, check=False)
            ok_proc = subprocess.CompletedProcess(args=["agy", "--version"], returncode=0, stdout="agy 1.6.4\n", stderr="")
            with patch("harness.runtime.doctor.subprocess.run", return_value=ok_proc) as m_run:
                res_ok = _probe_antigravity_surface_versions(None, "/usr/bin/agy", None)
            self.assertEqual(res_ok["cli_version"], "1.6.4")
            self.assertTrue(m_run.call_args.kwargs.get("capture_output"))
            self.assertTrue(m_run.call_args.kwargs.get("text"))
            self.assertFalse(m_run.call_args.kwargs.get("check"))

            # Non-zero returncode with semver in stdout must return None
            fail_proc = subprocess.CompletedProcess(args=["agy", "--version"], returncode=1, stdout="agy 1.6.4\n", stderr="")
            with patch("harness.runtime.doctor.subprocess.run", return_value=fail_proc):
                res_fail = _probe_antigravity_surface_versions(None, "/usr/bin/agy", None)
            self.assertIsNone(res_fail["cli_version"])

            # Zero returncode with non-semver output must return None
            nosemver_proc = subprocess.CompletedProcess(args=["agy", "--version"], returncode=0, stdout="dev-build\n", stderr="")
            with patch("harness.runtime.doctor.subprocess.run", return_value=nosemver_proc):
                res_nosemver = _probe_antigravity_surface_versions(None, "/usr/bin/agy", None)
            self.assertIsNone(res_nosemver["cli_version"])

            # IDE and Desktop relative resource probes (distinct versions from any host install)
            ide_root = root / "ide_probe"
            (ide_root / "bin").mkdir(parents=True)
            (ide_root / "resources" / "app").mkdir(parents=True)
            ide_bin = ide_root / "bin" / "antigravity-ide"
            ide_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            (ide_root / "resources" / "app" / "product.json").write_text(
                json.dumps({"ideVersion": "9.8.7"}), encoding="utf-8"
            )

            desktop_root = root / "desktop_probe"
            (desktop_root / "bin").mkdir(parents=True)
            (desktop_root / "resources" / "app").mkdir(parents=True)
            desktop_bin = desktop_root / "bin" / "antigravity"
            desktop_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            (desktop_root / "resources" / "app" / "package.json").write_text(
                json.dumps({"version": "9.7.6"}), encoding="utf-8"
            )

            res_surfaces = _probe_antigravity_surface_versions(str(desktop_bin), None, str(ide_bin))
            self.assertEqual(res_surfaces["ide_version"], "9.8.7")
            self.assertEqual(res_surfaces["desktop_version"], "9.7.6")
            self.assertIsNone(res_surfaces["cli_version"])

        # check_telemetry_daemon delegates to LaunchAgent check when systemctl is absent
        from harness.runtime.doctor import check_telemetry_daemon

        sentinel_doc = {"status": "OK", "backend": "launchd", "service": "com.agyis.sync"}
        with (
            patch("harness.runtime.doctor.shutil.which", return_value=None),
            patch("harness.utils.launchd.is_launchd_available", return_value=True),
            patch(
                "harness.utils.launchd_services.check_sync_launchd_daemon",
                return_value=sentinel_doc,
            ) as mock_ld_check,
        ):
            ld_res = check_telemetry_daemon()
        mock_ld_check.assert_called_once()
        self.assertIs(ld_res, sentinel_doc)

        # _render_antigravity_surfaces returns None cleanly on missing/non-dict surfaces and renders dict surfaces
        buf_empty = io.StringIO()
        with contextlib.redirect_stdout(buf_empty):
            self.assertIsNone(_render_antigravity_surfaces({}))
            self.assertIsNone(_render_antigravity_surfaces({"antigravity_surfaces": "invalid"}))
        self.assertEqual(buf_empty.getvalue(), "")

        buf_none = io.StringIO()
        with contextlib.redirect_stdout(buf_none):
            self.assertIsNone(_render_antigravity_surfaces({"antigravity_surfaces": {}}))
        self.assertIn("No Antigravity binaries detected on PATH", buf_none.getvalue())

    def test_windows_uninstall_version_excludes_ide_and_prefers_exact_match(self):
        """P2-4: exclude_prefixes skips Antigravity IDE and prefers exact DisplayName match."""
        import sys
        import types
        from harness.runtime.surface_checks import _read_windows_uninstall_version

        entries = [
            ("item0", {"DisplayName": "Antigravity IDE", "DisplayVersion": "9.9.9"}),
            ("item1", {"DisplayName": "Antigravity Helper", "DisplayVersion": "8.8.8"}),
            ("item2", {"DisplayName": "Antigravity", "DisplayVersion": "2.4.1"}),
        ]

        class _FakeKey:
            def __init__(self, payload):
                self._payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        fake_winreg = types.ModuleType("winreg")
        fake_winreg.HKEY_CURRENT_USER = 1
        fake_winreg.HKEY_LOCAL_MACHINE = 2

        def _open_key(hive, path):
            if hive == 1 and path.endswith("Uninstall"):
                return _FakeKey(entries)
            for name, meta in entries:
                if path == name:
                    return _FakeKey(meta)
            raise OSError("not found")

        def _enum_key(key, idx):
            if isinstance(key._payload, list) and idx < len(key._payload):
                return key._payload[idx][0]
            raise OSError("no more")

        def _query_value_ex(key, val_name):
            if isinstance(key._payload, dict) and val_name in key._payload:
                return key._payload[val_name], 1
            raise OSError("missing value")

        fake_winreg.OpenKey = _open_key
        fake_winreg.EnumKey = _enum_key
        fake_winreg.QueryValueEx = _query_value_ex

        with patch.dict(sys.modules, {"winreg": fake_winreg}), \
             patch("harness.runtime.surface_checks.sys.platform", "win32"):
            ver = _read_windows_uninstall_version("Antigravity", exclude_prefixes=("Antigravity IDE",))
            self.assertEqual(ver, "2.4.1")
            ver_ide = _read_windows_uninstall_version("Antigravity IDE")
            self.assertEqual(ver_ide, "9.9.9")

    def test_windows_hygiene_and_store_stub_normalization(self):
        """Covers .exe/.cmd hook CLI stem matching and normalized WindowsApps stub path check."""
        from harness.runtime.hygiene_checks import _classify_hook_command
        from harness.runtime.tool_checks import _is_windows_store_python_stub

        for cmd in ("agyis.cmd hook anti-drift", "agyis.exe hook anti-drift", "C:/bin/psl.cmd hook anti-drift"):
            hooks_found = {}
            scripts_found = {}
            failures = []
            _classify_hook_command(
                cmd,
                Path("hooks.json"),
                lambda name: f"harness.hooks.{name}",
                hooks_found,
                scripts_found,
                failures,
            )
            self.assertIn("anti-drift", hooks_found, f"Failed to match hook CLI for: {cmd}")
            self.assertEqual(failures, [])

        with patch("harness.runtime.tool_checks.sys.platform", "win32"):
            self.assertTrue(_is_windows_store_python_stub(r"C:\Users\u\AppData\Local\Microsoft\WindowsApps\python3.exe"))
            self.assertTrue(_is_windows_store_python_stub("C:/Users/u/AppData/Local/Microsoft/WindowsApps/python3.exe"))
            self.assertFalse(_is_windows_store_python_stub(r"C:\Python314\python.exe"))

    def test_check_tool_ripgrep_missing_emits_advisory_optional_missing(self):
        """Missing optional ripgrep emits an advisory note without warning/outdated/missing status."""
        spec = {"binary": "rg", "optional": True, "min_version": "13.0.0"}
        with patch("harness.runtime.tool_checks.shutil.which", return_value=None):
            res = check_tool("ripgrep", spec)
        self.assertEqual(res["status"], "OPTIONAL_MISSING")
        self.assertIn("advisory", res)
        self.assertIn("rg", res["advisory"])


if __name__ == "__main__":
    unittest.main()
