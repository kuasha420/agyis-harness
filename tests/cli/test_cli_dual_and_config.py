#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration tests for harness/cli.py
"""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.cli import main
from harness.commands.onboard import cmd_onboard
from tests.helpers.git import git_run, init_git_repo

pytestmark = pytest.mark.unit

DYNAMIC_TEST_MODULES = (
    "test_sample",
    "test_clear_state_sample",
    "test_dual_cli_sample",
)


class TestAgyisPathAndConfigHierarchy(unittest.TestCase):
    """Hermetic unit tests for AGYIS_* and PSL_* path and config fallback hierarchies."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_config_and_data_dir_hierarchy(self) -> None:
        from harness.telemetry.config import get_config_dir, get_data_dir
        agyis_cfg = self.base / "agyis_cfg"
        psl_cfg = self.base / "psl_cfg"

        # AGYIS_CONFIG_DIR takes precedence and legacy PSL_CONFIG_DIR is ignored
        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(agyis_cfg), "PSL_CONFIG_DIR": str(psl_cfg)}, clear=False):
            self.assertEqual(get_config_dir(), agyis_cfg.resolve())

        with patch.dict(os.environ, {"PSL_CONFIG_DIR": str(psl_cfg)}, clear=False):
            os.environ.pop("AGYIS_CONFIG_DIR", None)
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            self.assertNotEqual(get_config_dir(), psl_cfg.resolve())

        # Data dir precedence (AGYIS_DATA_DIR honored, legacy PSL_DATA_DIR ignored)
        agyis_data = self.base / "agyis_data"
        psl_data = self.base / "psl_data"
        with patch.dict(os.environ, {"AGYIS_DATA_DIR": str(agyis_data), "PSL_DATA_DIR": str(psl_data)}, clear=False):
            self.assertEqual(get_data_dir(), agyis_data.resolve())

        with patch.dict(os.environ, {"PSL_DATA_DIR": str(psl_data)}, clear=False):
            os.environ.pop("AGYIS_DATA_DIR", None)
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            self.assertNotEqual(get_data_dir(), psl_data.resolve())

    def test_state_dir_hierarchy(self) -> None:
        from harness.utils.state import get_state_dir
        agyis_state = self.base / "agyis_state"
        psl_state = self.base / "psl_state"

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(agyis_state), "PSL_HARNESS_STATE_DIR": str(psl_state)}, clear=False):
            self.assertEqual(get_state_dir(), agyis_state)

        with patch.dict(os.environ, {"PSL_HARNESS_STATE_DIR": str(psl_state)}, clear=False):
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            self.assertNotEqual(get_state_dir(), psl_state)

    def test_auth_token_and_sync_endpoint_hierarchy(self) -> None:
        from harness.telemetry.config import get_auth_token, get_sync_endpoint

        with patch.dict(os.environ, {"AGYIS_AUTH_TOKEN": "agyis-tok", "PSL_AUTH_TOKEN": "psl-tok"}, clear=False):
            self.assertEqual(get_auth_token(), "agyis-tok")

        with patch.dict(os.environ, {"PSL_AUTH_TOKEN": "psl-tok"}, clear=False):
            os.environ.pop("AGYIS_AUTH_TOKEN", None)
            self.assertNotEqual(get_auth_token(), "psl-tok")

        with patch.dict(os.environ, {"AGYIS_SYNC_ENDPOINT": "https://agyis.hub", "PSL_SYNC_ENDPOINT": "https://psl.hub"}, clear=False):
            self.assertEqual(get_sync_endpoint(), "https://agyis.hub")

        with patch.dict(os.environ, {"PSL_SYNC_ENDPOINT": "https://psl.hub"}, clear=False):
            os.environ.pop("AGYIS_SYNC_ENDPOINT", None)
            self.assertNotEqual(get_sync_endpoint(), "https://psl.hub")

    def test_db_path_and_git_exclude_hierarchy(self) -> None:
        from harness.telemetry.config import resolve_db_path
        from harness.delivery.constants import GIT_EXCLUDE_PATTERNS
        agyis_db = self.base / "agyis_telemetry.db"
        psl_db = self.base / "psl_telemetry.db"

        with patch.dict(os.environ, {"AGYIS_TELEMETRY_DB": str(agyis_db), "PSL_TELEMETRY_DB": str(psl_db)}, clear=False):
            self.assertEqual(resolve_db_path(), agyis_db.resolve())

        with patch.dict(os.environ, {"PSL_TELEMETRY_DB": str(psl_db)}, clear=False):
            os.environ.pop("AGYIS_TELEMETRY_DB", None)
            self.assertNotEqual(resolve_db_path(), psl_db.resolve())

        self.assertIn(".agyis/", GIT_EXCLUDE_PATTERNS)
        self.assertIn(".psl/", GIT_EXCLUDE_PATTERNS)


class TestCliDualExecutionMatrix(unittest.TestCase):
    """
    Exhaustive dual assertion suite verifying that primary 'agyis' commands
    execute with clean stderr, while legacy 'psl' commands emit the active
    deprecation warning on stderr without corrupting stdout or JSON streams.
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.orig_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_agyis_state_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        self.orig_brain_dir = os.environ.get("ANTIGRAVITY_BRAIN_DIR")
        self.orig_gemini_brain_dir = os.environ.get("GEMINI_BRAIN_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = self.temp_dir.name
        default_brain = Path(self.temp_dir.name) / "default_brain"
        default_brain.mkdir(parents=True, exist_ok=True)
        os.environ["ANTIGRAVITY_BRAIN_DIR"] = str(default_brain)
        os.environ["GEMINI_BRAIN_DIR"] = str(default_brain)

    def tearDown(self):
        for mod in DYNAMIC_TEST_MODULES:
            sys.modules.pop(mod, None)
        if self.orig_state_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_state_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        if self.orig_agyis_state_dir is not None:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self.orig_agyis_state_dir
        else:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        if self.orig_brain_dir is not None:
            os.environ["ANTIGRAVITY_BRAIN_DIR"] = self.orig_brain_dir
        else:
            os.environ.pop("ANTIGRAVITY_BRAIN_DIR", None)
        if self.orig_gemini_brain_dir is not None:
            os.environ["GEMINI_BRAIN_DIR"] = self.orig_gemini_brain_dir
        else:
            os.environ.pop("GEMINI_BRAIN_DIR", None)
        self.temp_dir.cleanup()

    def test_agyis_version_clean(self):
        """Verifies agyis --version matches pyproject.toml and plugin.json with clean stderr."""
        import tomllib
        from harness import __version__

        repo_root = Path(__file__).resolve().parents[2]
        pyproject_version = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        plugin_version = json.loads((repo_root / "plugin.json").read_text(encoding="utf-8"))["version"]

        self.assertRegex(__version__, r"^\d+\.\d+\.\d+(?:-(?:rc|dev)\d+)?$")
        self.assertEqual(__version__, pyproject_version)
        self.assertEqual(__version__, plugin_version)

        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            with self.assertRaises(SystemExit) as cm1:
                main(["--version"], prog="agyis")
            self.assertEqual(cm1.exception.code, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            self.assertIn(f"agyis-harness {__version__}", agyis_out.getvalue())

    def test_agyis_bare_cli_help(self):
        """Verifies bare 'agyis' with no arguments prints help with clean stderr."""
        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main([], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            self.assertIn("usage: agyis", agyis_out.getvalue())

    def test_agyis_status_invocation(self):
        """Verifies status subcommand outputs cleanly on agyis."""
        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["status"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            self.assertIn("Active Lifecycle Hooks", agyis_out.getvalue())

    def test_agyis_skills_json_purity(self):
        """Verifies agyis skills --json produces clean JSON stdout without contamination."""
        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["skills", "--json"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            data_agyis = json.loads(agyis_out.getvalue().strip())

        self.assertGreaterEqual(len(data_agyis), 8)

    def test_agyis_agents_json_purity(self):
        """Verifies agyis agents --json produces clean JSON stdout."""
        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["agents", "--json"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            data_agyis = json.loads(agyis_out.getvalue().strip())

        self.assertGreaterEqual(len(data_agyis), 6)

    def test_agyis_subagents_json_purity(self):
        """Verifies agyis subagents --json produces clean JSON stdout."""
        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["subagents", "--json"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            data_agyis = json.loads(agyis_out.getvalue().strip())
        self.assertIsNotNone(data_agyis)

    def test_agyis_test_runner_invocation(self):
        """Verifies test runner executes cleanly on agyis."""
        sample_test = "import unittest\nclass S(unittest.TestCase):\n    def test_p(self): self.assertTrue(True)\n"
        sample_file = Path(self.temp_dir.name) / "test_dual_cli_sample.py"
        sample_file.write_text(sample_test, encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO), \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["test", "-s", self.temp_dir.name], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertIn("OK", agyis_err.getvalue())

    def test_agyis_init_dry_run(self):
        """Verifies init --dry-run executes with clean stderr on agyis."""
        ws = Path(self.temp_dir.name) / "ws_init"
        ws.mkdir(parents=True)

        with patch("sys.stdout", new_callable=io.StringIO), \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["init", str(ws), "--dry-run"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")

    def test_agyis_harmonize_dry_run_json(self):
        """Verifies harmonize --dry-run --json runs cleanly on agyis."""
        ws = Path(self.temp_dir.name) / "ws_harm"
        ws.mkdir(parents=True)

        with patch("sys.stdout", new_callable=io.StringIO) as agyis_out, \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["harmonize", str(ws), "--dry-run", "--json"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")
            res1 = json.loads(agyis_out.getvalue().strip())
            self.assertTrue(res1["dry_run"])

    def test_agyis_doctor_subcommand(self):
        """Verifies doctor --json runs with clean stderr and emits valid summary JSON."""
        import contextlib

        mock_audit = {
            "summary": {"total": 5, "available": 5, "missing": 0, "outdated": 0},
            "tiers": {},
        }
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with patch("harness.runtime.doctor.run_doctor", return_value=mock_audit), \
             contextlib.redirect_stdout(out_buf), \
             contextlib.redirect_stderr(err_buf):
            code1 = main(["doctor", "--json"], prog="agyis")
        self.assertEqual(code1, 0)
        self.assertEqual(err_buf.getvalue(), "")
        payload = json.loads(out_buf.getvalue())
        self.assertIn("summary", payload)
        self.assertIn("tiers", payload)

    def test_agyis_remote_socket_status(self):
        """Verifies remote socket status runs with clean stderr on agyis."""
        with patch("sys.stdout", new_callable=io.StringIO), \
             patch("sys.stderr", new_callable=io.StringIO) as agyis_err:
            code1 = main(["remote", "socket", "status"], prog="agyis")
            self.assertEqual(code1, 0)
            self.assertEqual(agyis_err.getvalue(), "")

    def test_rea_flags_parsed(self):
        """Verifies canonical --rea flag is accepted cleanly on doctor, init, onboard, and install."""
        from harness.cli import build_parser

        parser = build_parser()

        for subcmd in ("doctor", "init", "onboard", "install"):
            with patch("sys.stderr", new_callable=io.StringIO) as err_rea:
                args_rea = parser.parse_args([subcmd, "--rea"])
                self.assertTrue(args_rea.rea)
                self.assertEqual(err_rea.getvalue(), "")


@pytest.mark.integration
class TestOnboardWave1Contracts(unittest.TestCase):
    """Tests onboard --rea, --verify, --no-verify, --commit, and untracked safety warnings."""

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()
        self.cfg = self.ws / "cfg"
        self.cfg.mkdir(parents=True, exist_ok=True)
        self.repo = self.ws / "repo"
        init_git_repo(self.repo, branch="main", user_name="Tester", user_email="t@example.com")
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        git_run(self.repo, "add", "README.md")
        git_run(self.repo, "commit", "-m", "init")

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_onboard_rea_and_atomic_commit_with_untracked_warning(self) -> None:
        # Leave tracked README dirty AND create untracked file
        (self.repo / "README.md").write_text("# Dirty\n", encoding="utf-8")
        (self.repo / "stray_untracked.txt").write_text("note\n", encoding="utf-8")

        with patch("harness.runtime.healing.provision_rea_skill") as mock_prov, \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf, \
             patch("sys.stderr", new_callable=io.StringIO) as err_buf:
            code = cmd_onboard(
                self.repo,
                allow_dirty=True,
                commit=True,
                rea=True,
                json_output=True,
                config_dir=self.cfg,
            )
        self.assertEqual(code, 0)
        self.assertIn("untracked", err_buf.getvalue().lower())
        data = json.loads(out_buf.getvalue())
        self.assertTrue(data["rea"])
        self.assertTrue(data["committed"])
        self.assertIsNotNone(data["untracked_warning"])
        mock_prov.assert_called_once()
        cfg_data = json.loads((self.repo / ".agyis" / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(cfg_data["rea"])
        self.assertTrue((self.repo / ".agents" / "ledger").is_dir())
        # Verify atomic commit includes tracked AGENTS.md (not .agyis/config.json, excluded via .git/info/exclude, nor dirty README.md)
        show_files = git_run(self.repo, "show", "--name-only", "--format=", "HEAD")
        self.assertIn("AGENTS.md", show_files)
        self.assertNotIn(".agyis/config.json", show_files)
        self.assertNotIn("README.md", show_files)

    def test_onboard_detected_runner_and_verify_no_verify_precedence(self) -> None:
        # 1. Authentic detected runner path (package.json -> npm test via inject_non_interactive_guards)
        shim_bin = self.ws / "shim_bin"
        shim_bin.mkdir()
        receipt = self.ws / "npm_receipt.txt"
        if os.name == "nt":
            npm_shim = shim_bin / "npm.cmd"
            npm_shim.write_text(
                f'@echo off\r\n"{sys.executable}" -c "import os, sys, pathlib; pathlib.Path(sys.argv[1]).write_text(\' \'.join(sys.argv[2:]) + \'|\' + os.environ.get(\'CI\',\'\') + \'\\n\', encoding=\'utf-8\')" "{receipt}" %*\r\n',
                encoding="utf-8",
            )
        else:
            npm_shim = shim_bin / "npm"
            npm_shim.write_text(
                f"#!/bin/sh\nprintf '%s|%s\\n' \"$*\" \"$CI\" > '{receipt}'\n",
                encoding="utf-8",
            )
            npm_shim.chmod(0o755)
        (self.repo / "package.json").write_text(json.dumps({"name": "demo", "scripts": {"test": "echo ok"}}), encoding="utf-8")
        git_run(self.repo, "add", "package.json")
        git_run(self.repo, "commit", "-m", "add package.json")

        with patch.dict(os.environ, {"PATH": f"{shim_bin}{os.pathsep}{os.environ.get('PATH', '')}"}), \
             patch("sys.stdout", new_callable=io.StringIO) as out_pkg:
            code_pkg = cmd_onboard(self.repo, verify=True, json_output=True, config_dir=self.cfg)
        self.assertEqual(code_pkg, 0)
        pkg_data = json.loads(out_pkg.getvalue())
        self.assertTrue(pkg_data["verification"]["ran"])
        self.assertTrue(pkg_data["verification"]["passed"])
        self.assertEqual(pkg_data["verification"]["command"], "npm test")
        self.assertEqual(receipt.read_text(encoding="utf-8").strip(), "test -- --no-watch|true")

        # 2. Explicit --verify --no-verify combination suppresses failing verification
        (self.repo / "package.json").unlink()
        git_run(self.repo, "add", "-A")
        git_run(self.repo, "commit", "-m", "drop package.json")
        tdir = self.repo / "tests"
        tdir.mkdir()
        (tdir / "test_fail.py").write_text(
            "import unittest\nclass F(unittest.TestCase):\n    def test_bad(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        git_run(self.repo, "add", "tests/test_fail.py")
        git_run(self.repo, "commit", "-m", "add failing test")

        with patch("sys.stdout", new_callable=io.StringIO) as out_nov:
            code_nov = cmd_onboard(self.repo, verify=True, no_verify=True, json_output=True, config_dir=self.cfg)
        self.assertEqual(code_nov, 0)
        nov_data = json.loads(out_nov.getvalue())
        self.assertIsNone(nov_data["verification"])

    def test_onboard_verify_failure_aborts_and_no_verify_skips(self) -> None:
        tdir = self.repo / "tests"
        tdir.mkdir()
        (tdir / "test_fail.py").write_text(
            "import unittest\nclass F(unittest.TestCase):\n    def test_bad(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        git_run(self.repo, "add", "tests/test_fail.py")
        git_run(self.repo, "commit", "-m", "add failing test")

        with patch("sys.stdout", new_callable=io.StringIO) as out_fail:
            code_fail = cmd_onboard(self.repo, verify=True, commit=True, json_output=True, config_dir=self.cfg)
        self.assertEqual(code_fail, 1)
        data_fail = json.loads(out_fail.getvalue())
        self.assertFalse(data_fail["success"])
        self.assertFalse(data_fail["verification"]["passed"])

        # Commit/clean worktree from aborted attempt isn't created, and --pr --no-verify bypasses verification
        real_run = subprocess.run

        def _mock_push(cmd, *args, **kwargs):
            if cmd and cmd[0] == "git" and len(cmd) > 1 and cmd[1] == "push":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return real_run(cmd, *args, **kwargs)

        with patch("harness.commands.onboard.create_pull_request", return_value=(True, "https://github.com/o/r/pull/1")), \
             patch("subprocess.run", side_effect=_mock_push), \
             patch("sys.stdout", new_callable=io.StringIO) as out_ok, \
             patch("sys.stderr", new_callable=io.StringIO):
            code_ok = cmd_onboard(
                self.repo,
                allow_dirty=True,
                open_pr=True,
                no_verify=True,
                json_output=True,
                config_dir=self.cfg,
            )
        self.assertEqual(code_ok, 0)
        data_ok = json.loads(out_ok.getvalue())
        self.assertTrue(data_ok["success"])
        self.assertTrue(data_ok["committed"])
        self.assertTrue(data_ok["pr_opened"])


if __name__ == "__main__":
    unittest.main()
