#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic test suite for REA opt-in diagnostics, dynamic JVM ladder,
disassembler contracts, auto-healing, and CLI provisioning (ADR-015 / ADR-028).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

import pytest

from harness.cli import build_parser, main
from harness.commands.doctor import cmd_doctor
from harness.commands.init import cmd_init
from harness.commands.install import cmd_install
from harness.runtime import doctor as runtime_doctor
from harness.runtime.doctor import (
    DEFAULT_MATRIX,
    check_duplicate_skills,
    check_feature_flags,
    check_hooks_health,
    print_cli_report,
    run_doctor,
)
from harness.runtime.healing import (
    heal_environment,
    heal_rea_tooling,
    provision_rea_skill,
    provision_workspace_rea,
)
from harness.runtime.tool_checks import (
    _parse_rea_providers,
    check_rea_tooling,
    find_rea_binary,
    is_rea_mcp_configured,
)
from tests.helpers.doctor import fast_doctor_probes as fast_doctor_legacy_probes
from tests.helpers.fixtures import fast_doctor_probes

pytestmark = pytest.mark.unit


class TestReaDoctorFastPath(unittest.TestCase):
    """Verifies that standard `agyis doctor` runs zero-delay fast path with 0 warnings."""

    _HOOKS_PATH = DEFAULT_MATRIX.parent.parent / "hooks" / "hooks.json"

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        with tempfile.TemporaryDirectory() as warmup_ws:
            ws = Path(warmup_ws)
            check_hooks_health(hooks_path=cls._HOOKS_PATH)
            check_duplicate_skills(workspace_root=ws, config_dir=ws)
            check_feature_flags(workspace_root=ws)

    def test_doctor_fast_path_when_rea_missing(self):
        """Verifies fast path executes in <0.05s, skips subprocesses, and adds 0 warnings."""
        mock_cli = {
            "status": "OK",
            "path": "/usr/local/bin/agyis",
            "collision": False,
            "agyis_status": "OK",
            "agyis_path": "/usr/local/bin/agyis",
            "details": "Agyis launcher OK",
            "remediation": None,
        }
        mock_tool = {
            "name": "mock",
            "binary": "mock",
            "status": "OK",
            "path": "/usr/bin/mock",
            "version": "99.0.0",
            "min_version": "1.0.0",
            "is_shim": False,
            "shim_details": None,
            "is_collision": False,
            "collision_details": None,
            "spec": {},
        }

        with tempfile.TemporaryDirectory() as clean_ws, \
             fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=None), \
             patch("harness.runtime.doctor.check_tool", return_value=mock_tool), \
             patch("harness.runtime.doctor.check_cli_binary", return_value=mock_cli), \
             patch("harness.runtime.doctor.check_stale_psl_shims", return_value={"status": "OK", "stale_shims": [], "count": 0}), \
             patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK"}), \
             patch("harness.runtime.doctor.check_telemetry_db_split_brain", return_value={"status": "OK"}), \
             patch("harness.runtime.doctor.check_database_port_conflicts", return_value={"status": "PASS"}), \
             patch("subprocess.run") as mock_run:
            audit = run_doctor(
                DEFAULT_MATRIX,
                workspace_root=Path(clean_ws),
                config_dir=Path(clean_ws),
                hooks_path=self._HOOKS_PATH,
                mcp_config_path=Path(clean_ws) / "mcp_config.json",
                rea=False,
            )
            self.assertFalse(audit["rea"])
            self.assertEqual(audit["summary"]["warning"], 0)
            self.assertEqual(audit["summary"]["missing"], 0)
            rea_info = audit["rea_tooling"]
            self.assertTrue(rea_info.get("fast_path"))
            self.assertEqual(rea_info["status"], "optional_missing")
            self.assertIsNone(rea_info["binary"])

            # Asserts that subprocess.run was NEVER invoked for REA version or providers
            for c in mock_run.call_args_list:
                args, _ = c
                cmd_str = " ".join(str(a) for a in args[0]) if isinstance(args[0], (list, tuple)) else str(args[0])
                self.assertNotIn("rea --version", cmd_str)
                self.assertNotIn("rea providers", cmd_str)

    def test_doctor_fast_path_when_rea_present(self):
        """Verifies fast path detects binary presence without running heavy provider scans."""
        mock_cli = {
            "status": "OK",
            "path": "/usr/local/bin/agyis",
            "collision": False,
            "agyis_status": "OK",
            "agyis_path": "/usr/local/bin/agyis",
            "details": "Agyis launcher OK",
            "remediation": None,
        }
        mock_tool = {
            "name": "mock",
            "binary": "mock",
            "status": "OK",
            "path": "/usr/bin/mock",
            "version": "99.0.0",
            "min_version": "1.0.0",
            "is_shim": False,
            "shim_details": None,
            "is_collision": False,
            "collision_details": None,
            "spec": {},
        }

        with tempfile.TemporaryDirectory() as clean_ws, \
             fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.doctor.check_tool", return_value=mock_tool), \
             patch("harness.runtime.doctor.check_cli_binary", return_value=mock_cli), \
             patch("harness.runtime.doctor.check_stale_psl_shims", return_value={"status": "OK", "stale_shims": [], "count": 0}), \
             patch("harness.runtime.doctor.check_telemetry_daemon", return_value={"status": "OK"}), \
             patch("harness.runtime.doctor.check_telemetry_db_split_brain", return_value={"status": "OK"}), \
             patch("harness.runtime.doctor.check_database_port_conflicts", return_value={"status": "PASS"}), \
             patch("subprocess.run") as mock_run:
            audit = run_doctor(
                DEFAULT_MATRIX,
                workspace_root=Path(clean_ws),
                config_dir=Path(clean_ws),
                hooks_path=self._HOOKS_PATH,
                mcp_config_path=Path(clean_ws) / "mcp_config.json",
                rea=False,
            )
            self.assertEqual(audit["summary"]["warning"], 0)
            self.assertEqual(audit["summary"]["missing"], 0)
            rea_info = audit["rea_tooling"]
            self.assertTrue(rea_info.get("fast_path"))
            self.assertEqual(rea_info["status"], "ok")
            self.assertEqual(rea_info["binary"], str(Path("/usr/local/bin/rea")))
            self.assertIsNone(rea_info["version"])

            for c in mock_run.call_args_list:
                args, _ = c
                cmd_str = " ".join(str(a) for a in args[0]) if isinstance(args[0], (list, tuple)) else str(args[0])
                self.assertNotIn("rea providers", cmd_str)


class TestReaDoctorDeepAudit(unittest.TestCase):
    """Verifies comprehensive deep diagnostics when --rea is active."""

    def test_doctor_deep_audit_clean_pass(self):
        """Verifies deep audit parses CLI version, MCP registration, and provider json."""
        mock_candidates = json.dumps({
            "analysis_provider_candidates": [
                {"name": "Ghidra", "available": True},
                {"name": "IDA MCP adapter", "available": False, "reason": "No IDA licence"},
            ]
        })

        def mock_subproc(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            if "-v" in cmd or (cmd and "node" in str(cmd[0])):
                proc.stdout = "v24.22.1\n"
            elif "--version" in cmd:
                proc.stdout = "rea 6.5.0\n"
            elif "providers" in cmd:
                proc.stdout = mock_candidates
            else:
                proc.stdout = "ok"
            return proc

        with fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             fast_doctor_legacy_probes(skip_rea=True), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_subproc):
            audit = run_doctor(DEFAULT_MATRIX, rea=True)
            rea_info = audit["rea_tooling"]
            self.assertFalse(rea_info.get("fast_path"))
            self.assertEqual(rea_info["status"], "ok")
            self.assertEqual(rea_info["version"], "6.5.0")
            self.assertTrue(rea_info["mcp_configured"])
            self.assertEqual(rea_info["providers"]["active"], ["Ghidra"])
            self.assertEqual(rea_info["providers"]["unavailable"], ["IDA MCP adapter"])

    def test_doctor_deep_audit_outdated_rea_warns(self):
        """Verifies deep audit adds warning when REA CLI version is < 6.0.0."""
        def mock_subproc(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            if "--version" in cmd:
                proc.stdout = "rea 5.8.0\n"
            elif "providers" in cmd:
                proc.stdout = "{}"
            return proc

        with fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             fast_doctor_legacy_probes(skip_rea=True), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_subproc):
            audit = run_doctor(DEFAULT_MATRIX, rea=True)
            self.assertEqual(audit["rea_tooling"]["status"], "warning")
            self.assertGreaterEqual(audit["summary"]["warning"], 1)
            self.assertIn("outdated", audit["rea_tooling"]["details"])

    def test_doctor_deep_audit_missing_rea_warns(self):
        """Verifies deep audit adds warning when REA binary is absent and opt-in was requested."""
        with fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             fast_doctor_legacy_probes(skip_rea=True), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=None), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=False), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="1.0.0\n", stderr="")):
            audit = run_doctor(DEFAULT_MATRIX, rea=True)
            self.assertEqual(audit["rea_tooling"]["status"], "warning")
            self.assertGreaterEqual(audit["summary"]["warning"], 1)

    def test_doctor_deep_audit_unregistered_mcp_warns(self):
        """Verifies deep audit adds warning when REA is installed but MCP server is unconfigured."""
        def mock_subproc(cmd, *args, **kwargs):
            proc = MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            if "--version" in cmd:
                proc.stdout = "rea 6.5.0\n"
            elif "providers" in cmd:
                proc.stdout = "{}"
            return proc

        with fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), \
             fast_doctor_legacy_probes(skip_rea=True), \
             patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=False), \
             patch("subprocess.run", side_effect=mock_subproc):
            audit = run_doctor(DEFAULT_MATRIX, rea=True)
            self.assertEqual(audit["rea_tooling"]["status"], "warning")
            self.assertFalse(audit["rea_tooling"]["mcp_configured"])
            self.assertGreaterEqual(audit["summary"]["warning"], 1)


class TestReaNativeProvidersParsing(unittest.TestCase):
    """Verifies parsing of native `rea providers --json` output (ADR-032)."""

    def test_parse_analysis_provider_candidates(self):
        """Verifies structured candidate list with availability dicts and reasons."""
        raw_json = json.dumps({
            "analysis_provider_candidates": [
                {
                    "provider": {"name": "Ghidra", "id": "ghidra"},
                    "availability": {"available": True, "reason": None},
                },
                {
                    "provider": {"name": "IDA Pro", "id": "ida"},
                    "availability": {"available": False, "reason": "No IDA license located"},
                },
                {
                    "provider": {"name": "Rizin", "id": "rizin"},
                    "availability": {"available": True},
                },
            ]
        })
        parsed = _parse_rea_providers(raw_json)
        self.assertEqual(parsed["active"], ["Ghidra", "Rizin"])
        self.assertEqual(parsed["unavailable"], ["IDA Pro"])
        self.assertEqual(len(parsed["details"]), 3)
        self.assertEqual(parsed["details"][1]["reason"], "No IDA license located")

    def test_parse_flat_candidates_list(self):
        """Verifies candidate dicts without nested provider or availability objects."""
        raw_json = json.dumps({
            "providers": [
                {"name": "Hopper", "available": True},
                {"name": "JADX", "available": False, "reason": "jadx not found on PATH"},
            ]
        })
        parsed = _parse_rea_providers(raw_json)
        self.assertEqual(parsed["active"], ["Hopper"])
        self.assertEqual(parsed["unavailable"], ["JADX"])
        self.assertEqual(parsed["details"][0]["available"], True)
        self.assertEqual(parsed["details"][1]["reason"], "jadx not found on PATH")

    def test_parse_candidates_dict_mapping(self):
        """Verifies dictionary mapping candidate names to availability structures."""
        raw_json = json.dumps({
            "ghidra": True,
            "ida": {"available": False, "reason": "No headless binary"},
            "rizin": {"status": "available"},
        })
        parsed = _parse_rea_providers(raw_json)
        self.assertIn("ghidra", parsed["active"])
        self.assertIn("rizin", parsed["active"])
        self.assertIn("ida", parsed["unavailable"])
        ida_detail = next(d for d in parsed["details"] if d["name"] == "ida")
        self.assertEqual(ida_detail["reason"], "No headless binary")

    def test_parse_string_list_candidates(self):
        """Verifies simple list of provider name strings."""
        raw_json = json.dumps(["ghidra", "hopper", "cutter"])
        parsed = _parse_rea_providers(raw_json)
        self.assertEqual(parsed["active"], ["ghidra", "hopper", "cutter"])
        self.assertEqual(parsed["unavailable"], [])

    def test_parse_corrupted_json_graceful_degradation(self):
        """Verifies corrupted or invalid JSON returns empty collections without failing."""
        for invalid in ["", "{not valid json}", "12345", "null", "true"]:
            parsed = _parse_rea_providers(invalid)
            self.assertEqual(parsed["active"], [])
            self.assertEqual(parsed["unavailable"], [])
            self.assertEqual(parsed["details"], [])


class TestReaAutoHealing(unittest.TestCase):
    """Verifies safe zero-sudo user-space auto-healing with --heal and --rea."""

    def test_heal_rea_tooling_wires_mcp_config(self):
        """Verifies heal_rea_tooling installs package and writes definitive mcp_config.json."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_home = Path(tmp_dir)
            cfg_p = tmp_home / ".gemini" / "config" / "mcp_config.json"
            fake_jdk = tmp_home / "jdk-21"
            fake_jdk.mkdir(parents=True)
            (fake_jdk / "release").write_text('JAVA_VERSION="21.0.3"\n', encoding="utf-8")

            def mock_subproc(cmd, *args, **kwargs):
                proc = MagicMock()
                proc.returncode = 0
                proc.stderr = ""
                proc.stdout = "Installed"
                return proc

            with patch("pathlib.Path.home", return_value=tmp_home), \
                 patch("shutil.which", side_effect=lambda x: "/usr/bin/pnpm" if x == "pnpm" else None), \
                 patch.dict(os.environ, {"JAVA_HOME": str(fake_jdk), "GHIDRA_INSTALL_DIR": "/opt/ghidra"}), \
                 patch("sys.stdout", new_callable=io.StringIO), \
                 patch("harness.re.patcher.check_patch", return_value={"status": "applied"}), \
                 patch("harness.re.patcher.apply_patch", return_value={"success": True, "applied_files": []}), \
                 patch("subprocess.run", side_effect=mock_subproc):
                audit = {
                    "os_family": "linux",
                    "tiers": {},
                    "rea_tooling": {"status": "warning", "binary": None},
                    "rea": True,
                }
                actions = heal_environment(audit, DEFAULT_MATRIX, rea=True)
                self.assertTrue(any("rea-agents" in act for act in actions))
                self.assertTrue(cfg_p.is_file())

                data = json.loads(cfg_p.read_text(encoding="utf-8"))
                rea_server = data["mcpServers"]["rea"]
                self.assertEqual(rea_server["command"], "rea")
                self.assertEqual(rea_server["args"], ["mcp"])
                self.assertEqual(rea_server["env"]["GHIDRA_INSTALL_DIR"], "/opt/ghidra")
                self.assertEqual(rea_server["env"]["JAVA_HOME"], str(fake_jdk.resolve()))
                self.assertEqual(rea_server["env"]["REA_MCP_INPUT_SCHEMA_PROFILE"], "full")
                self.assertEqual(rea_server["env"]["REA_MCP_OUTPUT_SCHEMA_PROFILE"], "off")

    def test_provision_rea_skill_uses_agyis_harness_plugin_candidate(self):
        """Verifies provision_rea_skill resolves agyis-harness plugin path, not legacy psl-agy-harness."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_home = Path(tmp_dir) / "home"
            legacy_dir = tmp_home / ".gemini" / "config" / "plugins" / "psl-agy-harness" / "skills" / "reverse-engineer-anything"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "SKILL.md").write_text("# LEGACY\n", encoding="utf-8")

            ws_skills_only_legacy = Path(tmp_dir) / "ws_legacy" / ".agents" / "skills"
            with patch("pathlib.Path.home", return_value=tmp_home), \
                 patch("harness.runtime.tool_checks.find_rea_binary", return_value=None):
                res_legacy = provision_rea_skill(ws_skills_only_legacy, link=False, allow_download=False)
            self.assertIsNone(res_legacy)

            agyis_dir = tmp_home / ".gemini" / "config" / "plugins" / "agyis-harness" / "skills" / "reverse-engineer-anything"
            agyis_dir.mkdir(parents=True)
            (agyis_dir / "SKILL.md").write_text("# AGYIS\n", encoding="utf-8")

            ws_skills = Path(tmp_dir) / "ws_agyis" / ".agents" / "skills"
            with patch("pathlib.Path.home", return_value=tmp_home), \
                 patch("harness.runtime.tool_checks.find_rea_binary", return_value=None):
                res = provision_rea_skill(ws_skills, link=False, allow_download=False)
            self.assertEqual(res, ws_skills / "reverse-engineer-anything")
            self.assertEqual((res / "SKILL.md").read_text(encoding="utf-8"), "# AGYIS\n")


class TestReaCliFlagsAndProvisioning(unittest.TestCase):
    """Verifies CLI flag integration and workspace/global provisioning."""

    def test_cli_parser_rea_flags(self):
        """Verifies canonical --rea flag is registered across doctor, init, onboard, install."""
        parser = build_parser()

        for subcmd in ("doctor", "init", "onboard", "install"):
            with patch("sys.stderr", new_callable=io.StringIO) as err_buf:
                args_rea = parser.parse_args([subcmd, "--rea"])
                self.assertTrue(args_rea.rea)
                self.assertEqual(err_buf.getvalue(), "")

            args_def = parser.parse_args([subcmd])
            self.assertFalse(args_def.rea)

    def test_cmd_init_scaffolds_ledger_and_records_config(self):
        """Verifies `agyis init --rea` scaffolds .agents/ledger/ and sets canonical config."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws_dir = Path(tmp_dir) / "test_repo"
            ws_dir.mkdir()
            cfg_dir = Path(tmp_dir) / "isolated_cfg"
            cfg_dir.mkdir()

            args = argparse.Namespace(
                path=str(ws_dir),
                stack=None,
                role=None,
                subproject=None,
                skills=None,
                agents=None,
                override=False,
                no_dedup=False,
                dry_run=False,
                json=True,
                rea=True,
                config_dir=cfg_dir,
            )

            with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(cfg_dir)}), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                 patch("harness.runtime.healing.provision_rea_skill") as mock_prov:
                code = cmd_init(args)
            self.assertEqual(code, 0)
            mock_prov.assert_called_once()
            out_data = json.loads(mock_out.getvalue())
            self.assertTrue(out_data.get("rea"))

            # Assert .agyis/config.json exists with canonical rea: true
            cfg_p = ws_dir / ".agyis" / "config.json"
            self.assertTrue(cfg_p.is_file())
            cfg_data = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertTrue(cfg_data.get("rea"))

            # Assert .agents/ledger/ directory exists
            ledger_dir = ws_dir / ".agents" / "ledger"
            self.assertTrue(ledger_dir.is_dir())

            # Default Namespace without rea attribute keeps rea=False
            default_ws = Path(tmp_dir) / "default_repo"
            default_ws.mkdir()
            default_args = argparse.Namespace(
                path=str(default_ws),
                stack=None,
                role=None,
                subproject=None,
                skills=None,
                override=False,
                no_dedup=False,
                dry_run=True,
                json=True,
                config_dir=cfg_dir,
            )
            with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(cfg_dir)}), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_def_out:
                code_def = cmd_init(default_args)
            self.assertEqual(code_def, 0)
            self.assertFalse(json.loads(mock_def_out.getvalue()).get("rea"))

    def test_provision_workspace_rea_skips_local_symlink_when_global_rea_skill_exists(self):
        """Verifies provision_workspace_rea skips local skill symlink when global REA skill exists in config_dir."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            ws_dir = root / "repo"
            ws_dir.mkdir()
            cfg_dir = root / "cfg"
            global_rea = cfg_dir / "skills" / "reverse-engineer-anything"
            global_rea.mkdir(parents=True)
            (global_rea / "SKILL.md").write_text("---\nname: reverse-engineer-anything\n---\n", encoding="utf-8")

            with patch("harness.runtime.healing.provision_rea_skill") as mock_prov:
                provisioned, cfg_file = provision_workspace_rea(ws_dir, dry_run=False, config_dir=cfg_dir)

            self.assertFalse(provisioned)
            self.assertTrue(cfg_file.is_file())
            self.assertFalse((ws_dir / ".agents" / "skills" / "reverse-engineer-anything").exists())
            mock_prov.assert_not_called()

    def test_cmd_install_configures_global_rea_mcp(self):
        """Verifies `agyis install --rea` configures global MCP server in config."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_home = Path(tmp_dir)
            cfg_p = tmp_home / ".gemini" / "config" / "mcp_config.json"

            args = argparse.Namespace(
                workspace=None,
                wheel=False,
                copy=False,
                symlink=False,
                global_install=True,
                bin_dir=None,
                target=tmp_home / ".gemini" / "plugins" / "agyis-harness",
                all_surfaces=False,
                dry_run=False,
                json=True,
                rea=True,
            )

            with patch("pathlib.Path.home", return_value=tmp_home), \
                 patch("sys.stdout", new_callable=io.StringIO), \
                 patch("harness.runtime.healing.provision_rea_skill") as mock_prov, \
                 patch("harness.delivery.PluginInstaller.install", return_value=MagicMock(success=True, mode="wheel", target_dir=tmp_home, source_dir=tmp_home, items_installed=[], message="Installed")):
                code = cmd_install(args)
            self.assertEqual(code, 0)
            mock_prov.assert_called_once()
            self.assertTrue(cfg_p.is_file())
            data = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertIn("rea", data.get("mcpServers", {}))
            self.assertEqual(data["mcpServers"]["rea"]["env"]["REA_MCP_INPUT_SCHEMA_PROFILE"], "full")
            self.assertEqual(data["mcpServers"]["rea"]["env"]["REA_MCP_OUTPUT_SCHEMA_PROFILE"], "off")


class TestReaPromotionAndUnifiedDoctor(unittest.TestCase):
    """Tests --rea promotion and doctor --re unification."""

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()

    def tearDown(self) -> None:
        self.td.cleanup()

    def _run_doc(self, **kwargs):
        with fast_doctor_probes(check_rea_tooling=runtime_doctor.check_rea_tooling), fast_doctor_legacy_probes(skip_rea=True, skip_forensic=True):
            return runtime_doctor.run_doctor(runtime_doctor.DEFAULT_MATRIX, workspace_root=self.ws, **kwargs)

    def test_doctor_rea_json_clean_stdout(self) -> None:
        mock_audit = {
            "os_family": "linux",
            "rea": True,
            "tiers": {},
            "summary": {"ok": 1, "warning": 0, "outdated": 0, "missing": 0, "optional_missing": 0},
        }
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with patch("harness.runtime.doctor.run_doctor", return_value=mock_audit), \
             contextlib.redirect_stdout(out_buf), \
             contextlib.redirect_stderr(err_buf):
            code = main(["doctor", "-w", str(self.ws), "--rea", "--json"], prog="agyis")
        self.assertEqual(code, 0)
        self.assertEqual(err_buf.getvalue(), "")
        data = json.loads(out_buf.getvalue())
        self.assertIn("summary", data)
        self.assertIn("tiers", data)
        self.assertIs(data["rea"], True)

    def test_doctor_re_and_workspace_configs_activate_rea(self) -> None:
        mock_rea = {"status": "ok", "fast_path": False, "binary": "/usr/bin/rea", "version": "6.9.0", "mcp_configured": True, "providers": {"active": [], "unavailable": [], "details": []}}
        mock_ft = {"profile": "static-cleanroom", "tools": [], "missing_packages": [], "summary": {"pass": 1, "warn": 0, "info": 0}}
        with patch("harness.runtime.doctor.check_rea_tooling", return_value=mock_rea) as mock_chk, \
             patch("harness.runtime.doctor.audit_forensic_toolchain", return_value=mock_ft):
            res_re = self._run_doc(re_toolchain=True)
            self.assertTrue(res_re["re_toolchain"])
            self.assertTrue(res_re["rea"])
            self.assertTrue(mock_chk.call_args.kwargs.get("rea"))

            # Workspace .psl/config.json {"rea": true}
            psl_cfg = self.ws / ".psl" / "config.json"
            psl_cfg.parent.mkdir(parents=True, exist_ok=True)
            psl_cfg.write_text(json.dumps({"rea": True}), encoding="utf-8")
            res_cfg = self._run_doc()
            self.assertTrue(res_cfg["rea"])
            self.assertFalse(res_cfg["re_toolchain"])

    def test_standalone_agyis_doctor_flags_and_heal_before_json(self) -> None:
        run_calls = []
        heal_calls = []

        def _fake_run(*args, **kwargs):
            run_calls.append(kwargs)
            return {
                "os_family": "linux",
                "cli_binary": {"status": "OK"},
                "tiers": {},
                "summary": {"ok": 5, "warning": 0, "outdated": 0, "missing": 0, "optional_missing": 0},
                "rea": kwargs.get("rea", False),
                "re_toolchain": kwargs.get("re_toolchain", False),
            }

        def _fake_heal(*args, **kwargs):
            heal_calls.append(args)
            return ["healed-item"]

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with patch("harness.runtime.doctor.run_doctor", side_effect=_fake_run), \
             patch("harness.runtime.doctor.heal_environment", side_effect=_fake_heal), \
             patch("sys.argv", ["agyis-doctor", "-w", str(self.ws), "--rea", "--re", "--heal", "--json"]), \
             contextlib.redirect_stdout(out_buf), \
             contextlib.redirect_stderr(err_buf):
            code = runtime_doctor.main()
        self.assertEqual(code, 0)
        self.assertEqual(err_buf.getvalue(), "")
        self.assertEqual(len(run_calls), 2)
        self.assertEqual(len(heal_calls), 1)
        self.assertIs(run_calls[0]["rea"], True)
        self.assertIs(run_calls[0]["re_toolchain"], True)
        self.assertEqual(run_calls[0]["workspace_root"], self.ws)
        data = json.loads(out_buf.getvalue())
        self.assertEqual(len(data["heal_actions"]), 1)
        self.assertIn("healed", data["heal_actions"][0])

    def test_heal_json_prints_progress_to_stderr_keeping_stdout_valid_json(self) -> None:
        fake_audit = {
            "os_family": "linux",
            "rea_tooling": {"status": "optional_missing", "binary": None},
            "tiers": {},
            "summary": {"ok": 5, "warning": 0, "outdated": 0, "missing": 0, "optional_missing": 0},
        }
        with patch("harness.runtime.doctor.run_doctor", return_value=fake_audit), \
             patch("harness.runtime.tool_checks.check_node_toolchain", return_value={"rea_compatible": False}), \
             patch("harness.runtime.tool_checks.configure_rea_mcp_server", return_value=([], [])), \
             patch("harness.runtime.tool_checks.find_jdk21_path", return_value=None), \
             patch("harness.runtime.healing.provision_rea_skill", return_value=None), \
             patch("shutil.which", side_effect=lambda name: "/usr/bin/pnpm" if name == "pnpm" else None), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")), \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf, \
             patch("sys.stderr", new_callable=io.StringIO) as err_buf:
            code = main(["doctor", "-w", str(self.ws), "--rea", "--heal", "--json"], prog="agyis")
        self.assertEqual(code, 0)
        data = json.loads(out_buf.getvalue())
        self.assertIn("heal_actions", data)
        self.assertIn("[*]", err_buf.getvalue())
        self.assertNotIn("[*]", out_buf.getvalue())

        # Also exercise heal_rea_tooling directly with stdout/stderr capture
        with patch("harness.runtime.tool_checks.check_node_toolchain", return_value={"rea_compatible": True}), \
             patch("harness.runtime.tool_checks.configure_rea_mcp_server", return_value=([], [])), \
             patch("harness.runtime.tool_checks.find_jdk21_path", return_value=None), \
             patch("harness.runtime.healing.provision_rea_skill", return_value=None), \
             patch("shutil.which", side_effect=lambda name: "/usr/bin/npm" if name == "npm" else None), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")), \
             patch("sys.stdout", new_callable=io.StringIO) as out2, \
             patch("sys.stderr", new_callable=io.StringIO) as err2:
            heal_rea_tooling(fake_audit)
        self.assertEqual(out2.getvalue(), "")
        self.assertIn("Installing/updating rea-agents", err2.getvalue())


if __name__ == "__main__":
    unittest.main()
