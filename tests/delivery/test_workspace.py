#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit Tests for harness/utils/workspace.py (PSL-SPEC-2026-DRA-001 Phase 3).

Validates:
1. is_harness_workspace detects harness repository markers and distinguishes client repos.
2. detect_project_test_runner accurately identifies test runners across mock client directory trees.
"""

from __future__ import annotations

import pytest
import argparse
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main
from harness.commands.init import cmd_init
from harness.delivery import (
    REPO_ROOT,
    CoexistenceEngine,
    adapt_spdx_license,
    detect_repository_license,
    detect_test_command,
    extract_command_descriptions,
    extract_command_dictionary,
    find_workspace_root,
    install_workspace,
)
from harness.delivery.workspace import (
    _has_python_files,
    resolve_skills_for_workspace,
)
from harness.utils.workspace import (
    detect_project_test_runner,
    is_harness_workspace,
)
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestWorkspaceDetection(unittest.TestCase):
    """Hermetic unit tests for workspace identification and test runner discovery."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    # --- is_harness_workspace tests ---

    def test_is_harness_workspace_on_actual_repo(self):
        """The actual psl-agy-harness repository checkout is detected as a harness workspace."""
        repo_root = Path(__file__).resolve().parents[2]
        self.assertTrue(is_harness_workspace(repo_root))
        self.assertTrue(is_harness_workspace(str(repo_root)))

    def test_is_harness_workspace_mock_with_hooks_json(self):
        """Mock directory with harness/cli.py, harvest_conversations.py, and hooks.json matches."""
        cli_file = self.workspace_dir / "harness" / "cli.py"
        cli_file.parent.mkdir(parents=True, exist_ok=True)
        cli_file.touch()

        harvest_file = self.workspace_dir / "pipeline" / "harvest_conversations.py"
        harvest_file.parent.mkdir(parents=True, exist_ok=True)
        harvest_file.touch()

        hooks_file = self.workspace_dir / "harness" / "hooks" / "hooks.json"
        hooks_file.parent.mkdir(parents=True, exist_ok=True)
        hooks_file.touch()

        self.assertTrue(is_harness_workspace(self.workspace_dir))
        self.assertTrue(is_harness_workspace(str(self.workspace_dir)))

    def test_is_harness_workspace_mock_with_manifest_json(self):
        """Mock directory with harness/cli.py, harvest_conversations.py, and manifest.json matches."""
        cli_file = self.workspace_dir / "harness" / "cli.py"
        cli_file.parent.mkdir(parents=True, exist_ok=True)
        cli_file.touch()

        harvest_file = self.workspace_dir / "pipeline" / "harvest_conversations.py"
        harvest_file.parent.mkdir(parents=True, exist_ok=True)
        harvest_file.touch()

        manifest_file = self.workspace_dir / "harness" / "manifest.json"
        manifest_file.parent.mkdir(parents=True, exist_ok=True)
        manifest_file.touch()

        self.assertTrue(is_harness_workspace(self.workspace_dir))

    def test_is_harness_workspace_negative_cases(self):
        """Missing any required marker file returns False."""
        # 1. Empty directory
        self.assertFalse(is_harness_workspace(self.workspace_dir))

        # 2. Only harness/cli.py
        cli_file = self.workspace_dir / "harness" / "cli.py"
        cli_file.parent.mkdir(parents=True, exist_ok=True)
        cli_file.touch()
        self.assertFalse(is_harness_workspace(self.workspace_dir))

        # 3. Only pipeline/harvest_conversations.py and cli.py (no hooks.json or manifest.json)
        harvest_file = self.workspace_dir / "pipeline" / "harvest_conversations.py"
        harvest_file.parent.mkdir(parents=True, exist_ok=True)
        harvest_file.touch()
        self.assertFalse(is_harness_workspace(self.workspace_dir))

        # 4. Non-existent path
        self.assertFalse(is_harness_workspace(self.workspace_dir / "does_not_exist"))

        # 5. File instead of directory
        dummy_file = self.workspace_dir / "somefile.txt"
        dummy_file.touch()
        self.assertFalse(is_harness_workspace(dummy_file))

    # --- detect_project_test_runner tests ---

    def test_detect_pnpm_test_runner(self):
        """pnpm-lock.yaml or .pnpm-lock.yaml triggers 'pnpm test'."""
        pkg_json = self.workspace_dir / "package.json"
        pkg_json.write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
        (self.workspace_dir / "pnpm-lock.yaml").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "pnpm test")
        self.assertEqual(detect_project_test_runner(str(self.workspace_dir)), "pnpm test")

    def test_detect_pnpm_test_runner_alt_lock(self):
        """.pnpm-lock.yaml triggers 'pnpm test' even without scripts."""
        (self.workspace_dir / "package.json").write_text("{}", encoding="utf-8")
        (self.workspace_dir / ".pnpm-lock.yaml").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "pnpm test")

    def test_detect_npm_test_runner_with_test_script(self):
        """package.json with test script triggers 'npm test'."""
        pkg_json = self.workspace_dir / "package.json"
        pkg_json.write_text(json.dumps({"scripts": {"test": "jest"}}), encoding="utf-8")

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "npm test")

    def test_detect_npm_test_runner_with_yarn_lock(self):
        """package.json with yarn.lock triggers 'yarn test'."""
        (self.workspace_dir / "package.json").write_text("{}", encoding="utf-8")
        (self.workspace_dir / "yarn.lock").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "yarn test")

    def test_detect_cargo_test_runner(self):
        """Cargo.toml triggers 'cargo test'."""
        (self.workspace_dir / "Cargo.toml").write_text("[package]\nname = 'test-pkg'\n", encoding="utf-8")
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "cargo test")

    def test_detect_pytest_runner_pyproject(self):
        """pyproject.toml triggers 'pytest'."""
        (self.workspace_dir / "pyproject.toml").write_text("[tool.pytest]\n", encoding="utf-8")
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "pytest")

    def test_detect_pytest_runner_pytest_ini(self):
        """pytest.ini triggers 'pytest'."""
        (self.workspace_dir / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "pytest")

    def test_detect_pytest_runner_setup_cfg(self):
        """setup.cfg triggers 'pytest'."""
        (self.workspace_dir / "setup.cfg").write_text("[tool:pytest]\n", encoding="utf-8")
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "pytest")

    def test_detect_makefile_runner(self):
        """Makefile triggers 'make test'."""
        (self.workspace_dir / "Makefile").write_text("test:\n\t@echo ok\n", encoding="utf-8")
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "make test")

    def test_detect_shell_tests_runner(self):
        """Shell test scripts in tests/*.sh trigger 'bash tests/*.sh'."""
        tests_dir = self.workspace_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        (tests_dir / "test_suite.sh").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "bash tests/*.sh")

    def test_detect_shell_test_runner_singular(self):
        """Shell test scripts in test/*.sh (singular) trigger 'bash test/*.sh'."""
        test_dir = self.workspace_dir / "test"
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "suite.sh").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "bash test/*.sh")
        self.assertEqual(detect_project_test_runner(str(self.workspace_dir)), "bash test/*.sh")

    def test_detect_shell_tests_runner_plural_precedence(self):
        """When both tests/ and test/ contain .sh scripts, tests/ takes precedence."""
        tests_dir = self.workspace_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        (tests_dir / "suite_a.sh").touch()

        test_dir = self.workspace_dir / "test"
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "suite_b.sh").touch()

        self.assertEqual(detect_project_test_runner(self.workspace_dir), "bash tests/*.sh")

    def test_detect_shell_test_runner_no_sh_files(self):
        """Directories named test or tests without .sh files return None."""
        test_dir = self.workspace_dir / "test"
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "helper.py").touch()

        self.assertIsNone(detect_project_test_runner(self.workspace_dir))

    def test_detect_runner_precedence(self):
        """Project manifest (Cargo.toml, package.json) takes precedence over generic Makefile."""
        (self.workspace_dir / "Makefile").write_text("test:\n\t@echo ok\n", encoding="utf-8")
        (self.workspace_dir / "Cargo.toml").write_text("[package]\nname = 'rust-pkg'\n", encoding="utf-8")

        # Cargo.toml should take priority over Makefile
        self.assertEqual(detect_project_test_runner(self.workspace_dir), "cargo test")

    def test_detect_runner_empty_or_missing(self):
        """Empty or missing directory returns None."""
        self.assertIsNone(detect_project_test_runner(self.workspace_dir))
        self.assertIsNone(detect_project_test_runner(self.workspace_dir / "nonexistent"))



class TestDeliveryWorkspacePythonCommandExtraction(unittest.TestCase):
    """
    Hermetic unit tests for Python test command extraction fallback (GAP-06, GAP-07).
    Validates detect_test_command and extract_command_dictionary across multi-manifest scenarios.
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    # --- _has_python_files helper tests ---

    def test_has_python_files_empty_and_nonexistent(self):
        """Empty or nonexistent directory returns False."""
        self.assertFalse(_has_python_files(self.ws / "nonexistent"))
        empty_dir = self.ws / "empty"
        empty_dir.mkdir()
        self.assertFalse(_has_python_files(empty_dir))

    def test_has_python_files_shell_only(self):
        """Directory with only shell scripts returns False."""
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "suite.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.assertFalse(_has_python_files(tests_dir))

    def test_has_python_files_with_nested_py(self):
        """Directory with nested python files returns True."""
        nested = self.ws / "tests" / "unit"
        nested.mkdir(parents=True)
        (nested / "test_nested.py").write_text("import unittest\n", encoding="utf-8")
        self.assertTrue(_has_python_files(self.ws / "tests"))

    # --- detect_test_command manifest scenarios ---

    def test_detect_test_command_setup_py_unittest(self):
        """setup.py without pytest + tests/ extracts unittest discovery."""
        (self.ws / "setup.py").write_text(
            "from setuptools import setup\nsetup(name='myapp', version='0.1.0')\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_app.py").write_text("import unittest\n", encoding="utf-8")

        self.assertEqual(
            detect_test_command(self.ws),
            "python3 -m unittest discover -s tests -v",
        )
        self.assertEqual(
            detect_test_command(str(self.ws)),
            "python3 -m unittest discover -s tests -v",
        )

    def test_detect_test_command_setup_py_pytest(self):
        """setup.py mentioning pytest extracts pytest runner."""
        (self.ws / "setup.py").write_text(
            "from setuptools import setup\nsetup(name='myapp', tests_require=['pytest'])\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_app.py").write_text("import pytest\n", encoding="utf-8")

        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_setup_cfg_flake8_unittest(self):
        """setup.cfg configuring only flake8/mypy falls back to unittest discovery (GAP-06 fix)."""
        (self.ws / "setup.cfg").write_text(
            "[flake8]\nmax-line-length = 88\n[mypy]\nignore_missing_imports = True\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_mod.py").write_text("import unittest\n", encoding="utf-8")

        self.assertEqual(
            detect_test_command(self.ws),
            "python3 -m unittest discover -s tests -v",
        )

    def test_detect_test_command_setup_cfg_tool_pytest(self):
        """setup.cfg configuring [tool:pytest] extracts pytest."""
        (self.ws / "setup.cfg").write_text(
            "[tool:pytest]\naddopts = -ra -q\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_mod.py").write_text("import pytest\n", encoding="utf-8")

        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_setup_cfg_section_pytest(self):
        """setup.cfg configuring [pytest] extracts pytest."""
        (self.ws / "setup.cfg").write_text(
            "[pytest]\nminversion = 6.0\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_requirements_txt_pytest(self):
        """requirements.txt containing pytest extracts pytest."""
        (self.ws / "requirements.txt").write_text(
            "requests==2.28.1\npytest>=7.4.0\nblack\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_req.py").write_text("import pytest\n", encoding="utf-8")

        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_requirements_dev_txt_pytest(self):
        """requirements-dev.txt containing pytest extracts pytest."""
        (self.ws / "requirements-dev.txt").write_text(
            "pytest-cov==4.1.0\npytest\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_test_requirements_txt_pytest(self):
        """test-requirements.txt containing pytest extracts pytest."""
        (self.ws / "test-requirements.txt").write_text(
            "pytest>=7.0\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_pyproject_toml_pytest(self):
        """pyproject.toml configuring pytest extracts pytest."""
        (self.ws / "pyproject.toml").write_text(
            "[project]\nname = 'demo'\n[tool.pytest.ini_options]\naddopts = '-v'\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_pyproject_toml_dependencies_pytest(self):
        """pyproject.toml listing pytest in dependencies extracts pytest."""
        (self.ws / "pyproject.toml").write_text(
            '[project]\nname = "demo"\ndependencies = ["pytest>=7.0"]\n',
            encoding="utf-8",
        )
        self.assertEqual(detect_test_command(self.ws), "pytest")

    def test_detect_test_command_pyproject_toml_unittest_fallback(self):
        """pyproject.toml without pytest falls back to unittest discovery."""
        (self.ws / "pyproject.toml").write_text(
            '[project]\nname = "demo"\nversion = "0.1.0"\n',
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_core.py").write_text("import unittest\n", encoding="utf-8")

        self.assertEqual(
            detect_test_command(self.ws),
            "python3 -m unittest discover -s tests -v",
        )

    def test_detect_test_command_plain_tests_dir_unittest(self):
        """Plain tests/ directory with .py files without pyproject.toml extracts unittest."""
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_simple.py").write_text("import unittest\n", encoding="utf-8")

        self.assertEqual(
            detect_test_command(self.ws),
            "python3 -m unittest discover -s tests -v",
        )

    def test_detect_test_command_singular_test_dir_unittest(self):
        """Singular test/ directory with .py files extracts unittest."""
        test_dir = self.ws / "test"
        test_dir.mkdir()
        (test_dir / "test_singular.py").write_text("import unittest\n", encoding="utf-8")

        self.assertEqual(
            detect_test_command(self.ws),
            "python3 -m unittest discover -s test -v",
        )

    def test_detect_test_command_shell_tests_ignored(self):
        """Directory with only shell scripts returns None (not Python unittest)."""
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "run_all.sh").write_text("#!/bin/bash\npytest\n", encoding="utf-8")

        self.assertIsNone(detect_test_command(self.ws))

    def test_detect_test_command_package_manager_prefixes(self):
        """Package manager prefixes (poetry, uv, pipenv) are preserved."""
        # Poetry
        (self.ws / "poetry.lock").write_text("", encoding="utf-8")
        (self.ws / "pyproject.toml").write_text("[tool.pytest]\n", encoding="utf-8")
        self.assertEqual(detect_test_command(self.ws), "poetry run pytest")

        # Cleanup poetry
        (self.ws / "poetry.lock").unlink()

        # uv
        (self.ws / "uv.lock").write_text("", encoding="utf-8")
        self.assertEqual(detect_test_command(self.ws), "uv run pytest")

        # Cleanup uv
        (self.ws / "uv.lock").unlink()
        (self.ws / "pyproject.toml").unlink()

        # Pipfile with unittest
        (self.ws / "Pipfile").write_text("", encoding="utf-8")
        tests_dir = self.ws / "tests"
        tests_dir.mkdir(exist_ok=True)
        (tests_dir / "test_pip.py").write_text("import unittest\n", encoding="utf-8")
        self.assertEqual(
            detect_test_command(self.ws),
            "pipenv run python3 -m unittest discover -s tests -v",
        )

    # --- extract_command_dictionary integration tests ---

    def test_extract_command_dictionary_setup_py_fallback(self):
        """extract_command_dictionary extracts unittest command for setup.py repo."""
        (self.ws / "setup.py").write_text("from setuptools import setup\nsetup(name='pkg')\n", encoding="utf-8")
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_pkg.py").write_text("import unittest\n", encoding="utf-8")

        cmds = extract_command_dictionary(self.ws)
        self.assertEqual(cmds.get("test"), "python3 -m unittest discover -s tests -v")

    def test_extract_command_dictionary_setup_cfg_tooling_fallbacks(self):
        """extract_command_dictionary extracts lint and check from setup.cfg without pyproject.toml."""
        (self.ws / "setup.cfg").write_text(
            "[flake8]\nmax-line-length = 100\n[mypy]\npython_version = 3.12\n",
            encoding="utf-8",
        )
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_lint.py").write_text("import unittest\n", encoding="utf-8")

        cmds = extract_command_dictionary(self.ws)
        self.assertEqual(cmds.get("test"), "python3 -m unittest discover -s tests -v")
        self.assertEqual(cmds.get("lint"), "flake8")
        self.assertEqual(cmds.get("check"), "mypy .")

    def test_extract_command_dictionary_requirements_txt(self):
        """extract_command_dictionary extracts pytest command when requirements.txt specifies pytest."""
        (self.ws / "requirements.txt").write_text("pytest\n", encoding="utf-8")
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_req.py").write_text("import pytest\n", encoding="utf-8")

        cmds = extract_command_dictionary(self.ws)
        self.assertEqual(cmds.get("test"), "pytest")

    def test_extract_command_dictionary_pure_shell_not_python_unittest(self):
        """extract_command_dictionary does not assign python unittest to a shell test suite."""
        tests_dir = self.ws / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_sh.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

        cmds = extract_command_dictionary(self.ws)
        self.assertNotIn("test", cmds)

    def test_extract_command_dictionary_tauri_polyglot(self):
        """extract_command_dictionary extracts both Node and namespaced Rust commands for Tauri apps."""
        (self.ws / "package.json").write_text(
            json.dumps({"scripts": {"test": "vitest", "build": "vite build", "dev": "tauri dev"}}),
            encoding="utf-8",
        )
        (self.ws / "pnpm-lock.yaml").write_text("", encoding="utf-8")
        (self.ws / "src-tauri").mkdir()
        (self.ws / "src-tauri" / "Cargo.toml").write_text('[package]\nname = "src-tauri"\n', encoding="utf-8")

        cmds = extract_command_dictionary(self.ws)
        self.assertEqual(cmds.get("test"), "pnpm test")
        self.assertEqual(cmds.get("build"), "pnpm build")
        self.assertEqual(cmds.get("dev"), "pnpm dev")
        self.assertEqual(cmds.get("test:rust"), "cargo test --manifest-path src-tauri/Cargo.toml")
        self.assertEqual(cmds.get("build:rust"), "cargo build --manifest-path src-tauri/Cargo.toml")
        self.assertEqual(cmds.get("lint:rust"), "cargo clippy --manifest-path src-tauri/Cargo.toml")

        from harness.delivery.workspace import install_workspace

        ws_agent = self.ws / "legacy_agent_ws"
        (ws_agent / ".agent").mkdir(parents=True)
        res_agent = install_workspace(ws_agent, dry_run=True)
        self.assertIsNotNone(res_agent.legacy_notice)
        self.assertIn(".agent", res_agent.legacy_notice)

        ws_wf = self.ws / "legacy_wf_ws"
        (ws_wf / "workflows").mkdir(parents=True)
        res_wf = install_workspace(ws_wf, dry_run=True)
        self.assertIsNotNone(res_wf.legacy_notice)
        self.assertIn("workflow", res_wf.legacy_notice.lower())


class TestResolveSkillsForWorkspace(unittest.TestCase):
    """Hermetic unit tests for resolve_skills_for_workspace stack and role resolution."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_resolve_audit_stack_returns_agyis_audit_toolkit(self) -> None:
        """Stack 'audit' resolves strictly to ['agyis-audit-toolkit'] while non-audit stacks omit it."""
        self.assertEqual(
            resolve_skills_for_workspace(self.ws, stack="audit"),
            ["agyis-audit-toolkit"],
        )
        self.assertEqual(resolve_skills_for_workspace(self.ws, stack="generic"), [])
        self.assertEqual(
            resolve_skills_for_workspace(self.ws, stack="python"),
            ["agyis-stack-standards", "agyis-test-contracts"],
        )

    def test_resolve_composite_audit_role_and_all_presets(self) -> None:
        """Composite stack tokens, role presets, and 'all' include consolidated agyis-* skills cleanly."""
        self.assertEqual(
            resolve_skills_for_workspace(self.ws, stack="audit,python"),
            ["agyis-audit-toolkit", "agyis-stack-standards", "agyis-test-contracts"],
        )
        self.assertEqual(
            resolve_skills_for_workspace(self.ws, stack="audit", role="backend"),
            ["agyis-audit-toolkit", "agyis-stack-standards", "db-ops"],
        )
        all_skills = resolve_skills_for_workspace(self.ws, stack="all")
        for expected in ("agyis-stack-standards", "agyis-test-contracts", "agyis-test-harmonize", "agyis-audit-toolkit", "re-ops"):
            self.assertIn(expected, all_skills)


class TestDeliveryWorkspaceInit(unittest.TestCase):
    """Test suite for workspace installation, command dictionary extraction, and cmd_init."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.isolated_base = Path(self.temp_dir.name).resolve()
        # Always install strictly to a subfolder inside temp
        self.target_dir = self.isolated_base / "installed_plugin"
        self.bin_dir = self.isolated_base / "bin"
        self.aux_bin_1 = self.isolated_base / "gemini" / "antigravity" / "bin"
        self.aux_bin_2 = self.isolated_base / "gemini" / "antigravity-cli" / "bin"
        self.config_dir = self.isolated_base / "gemini" / "config"
        self.surfaces = [
            self.isolated_base / "gemini" / "antigravity",
            self.isolated_base / "gemini" / "antigravity-cli",
            self.isolated_base / "gemini" / "antigravity-ide",
        ]
        self.orig_bin_dir = os.environ.get("AGYIS_BIN_DIR")
        os.environ["AGYIS_BIN_DIR"] = str(self.bin_dir)
        self.orig_aux_bin_dirs = os.environ.get("AGYIS_AUX_BIN_DIRS")
        os.environ["AGYIS_AUX_BIN_DIRS"] = f"{self.aux_bin_1}:{self.aux_bin_2}"
        self.orig_agyis_config_dir = os.environ.get("AGYIS_CONFIG_DIR")
        os.environ["AGYIS_CONFIG_DIR"] = str(self.config_dir)
        self.orig_psl_config_dir = self.orig_agyis_config_dir
        self.orig_agyis_surfaces = os.environ.get("AGYIS_SURFACES")
        os.environ["AGYIS_SURFACES"] = os.pathsep.join(str(s) for s in self.surfaces)

    def tearDown(self) -> None:
        for key, orig in (
            ("AGYIS_BIN_DIR", self.orig_bin_dir),
            ("AGYIS_AUX_BIN_DIRS", self.orig_aux_bin_dirs),
            ("AGYIS_CONFIG_DIR", self.orig_agyis_config_dir),
            ("AGYIS_CONFIG_DIR", self.orig_psl_config_dir),
            ("AGYIS_SURFACES", self.orig_agyis_surfaces),
        ):
            if orig is not None:
                os.environ[key] = orig
            else:
                os.environ.pop(key, None)

        self.temp_dir.cleanup()

    def test_coexistence_layer2_config_dir_and_workspace_alt_roots(self) -> None:
        """DRIFT-P1-09: CoexistenceEngine defaults Layer 2 to ~/.gemini/config and supports _agents/."""
        default_engine = CoexistenceEngine()
        self.assertEqual(default_engine.user_dir, (Path.home() / ".gemini" / "config").resolve())

        ws_dir = self.isolated_base / "ws_alt_roots"
        alt_agent = ws_dir / "_agents" / "agents" / "custom.md"
        alt_agent.parent.mkdir(parents=True)
        alt_agent.write_text("# alt\n", encoding="utf-8")
        engine = CoexistenceEngine(workspace_root=ws_dir, user_dir=self.config_dir)
        res = engine.resolve_resource("agent", "custom")
        self.assertTrue(res["found"])
        self.assertEqual(res["layer"], 3)
        self.assertEqual(res["path"], alt_agent)

    def test_tagged_rules_insertion_and_idempotence(self) -> None:
        """Workspace AGENTS.md preserves domain rules and manages tagged block idempotently."""
        ws_dir = self.isolated_base / "workspace_jasper"
        ws_dir.mkdir(parents=True)
        rules_file = ws_dir / "AGENTS.md"

        initial_rules = (
            "# Jasper Project Rules\n\n"
            "- Wait 10 minutes before merging PRs to allow CI fences to settle.\n"
            "- Always target staging branch.\n"
        )
        rules_file.write_text(initial_rules, encoding="utf-8")

        res1 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res1.success)
        self.assertTrue(res1.rules_updated)

        updated_content = rules_file.read_text(encoding="utf-8")
        self.assertIn("- Wait 10 minutes before merging PRs", updated_content)
        self.assertIn("- Always target staging branch.", updated_content)
        self.assertIn("<!-- Added by AGYIS-HARNESS -->", updated_content)
        self.assertIn("<!-- End AGYIS-HARNESS -->", updated_content)
        self.assertNotIn("<!-- Added by PSL-HARNESS -->", updated_content)
        self.assertNotIn("<!-- End PSL-HARNESS -->", updated_content)

        res2 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res2.success)
        self.assertFalse(res2.rules_updated)

        re_read_content = rules_file.read_text(encoding="utf-8")
        self.assertEqual(re_read_content, updated_content)
        self.assertEqual(re_read_content.count("<!-- Added by AGYIS-HARNESS -->"), 1)
        self.assertEqual(re_read_content.count("<!-- End AGYIS-HARNESS -->"), 1)
        self.assertEqual(re_read_content.count("<!-- Added by PSL-HARNESS -->"), 0)
        self.assertEqual(re_read_content.count("<!-- End PSL-HARNESS -->"), 0)

    def test_workspace_stack_instantiation_and_dedup(self) -> None:
        """Workspace install auto-detects stack, installs stack skills, and respects dedup."""
        ws_dir = self.isolated_base / "workspace_ts"
        ws_dir.mkdir(parents=True)
        (ws_dir / "package.json").write_text(
            json.dumps({"name": "test-ts-app", "devDependencies": {"typescript": "^5.0.0"}}),
            encoding="utf-8",
        )

        res1 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res1.success)
        self.assertEqual(res1.stack, "typescript")
        self.assertIn("agyis-stack-standards", res1.skills_installed)
        self.assertTrue((ws_dir / ".agents" / "skills" / "agyis-stack-standards" / "SKILL.md").is_file())
        self.assertFalse((ws_dir / ".agents" / "agents").exists())

        res2 = install_workspace(ws_dir, source_dir=REPO_ROOT, dedup=True)
        self.assertTrue(res2.success)
        self.assertIn("agyis-stack-standards", res2.skills_skipped)
        self.assertEqual(res2.skills_installed, [])

        res3 = install_workspace(ws_dir, source_dir=REPO_ROOT, override=True)
        self.assertTrue(res3.success)
        self.assertIn("agyis-stack-standards", res3.skills_installed)

        (ws_dir / ".agents" / "agents").mkdir(parents=True)
        (ws_dir / ".agents" / "agents" / "agyis_builder.md").write_text("# stale", encoding="utf-8")
        res4 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res4.success)
        self.assertFalse((ws_dir / ".agents" / "agents" / "agyis_builder.md").exists())
        self.assertFalse((ws_dir / ".agents" / "agents").exists())

    def test_workspace_rust_and_go_stack_instantiation(self) -> None:
        """Rust (Cargo.toml) and Go (go.mod) workspaces install respective stack and test runner skills."""
        ws_rust = self.isolated_base / "workspace_rust"
        ws_rust.mkdir(parents=True)
        (ws_rust / "Cargo.toml").write_text("[package]\nname = 'rust-crate'\n", encoding="utf-8")

        res_rust = install_workspace(ws_rust, source_dir=REPO_ROOT)
        self.assertTrue(res_rust.success)
        self.assertEqual(res_rust.stack, "rust")
        self.assertIn("agyis-test-contracts", res_rust.skills_installed)
        self.assertIn("agyis-stack-standards", res_rust.skills_installed)
        self.assertTrue((ws_rust / ".agents" / "skills" / "agyis-test-contracts" / "SKILL.md").is_file())

        ws_go = self.isolated_base / "workspace_go"
        ws_go.mkdir(parents=True)
        (ws_go / "go.mod").write_text("module example.com/gomod\n\ngo 1.22\n", encoding="utf-8")

        res_go = install_workspace(ws_go, source_dir=REPO_ROOT)
        self.assertTrue(res_go.success)
        self.assertEqual(res_go.stack, "go")
        self.assertIn("agyis-test-contracts", res_go.skills_installed)
        self.assertNotIn("db-ops", res_go.skills_installed)
        self.assertTrue((ws_go / ".agents" / "skills" / "agyis-test-contracts" / "SKILL.md").is_file())

    def test_legacy_setup_detection_notice(self) -> None:
        """Legacy .agent/ or workflows/ directory triggers actionable notice recommending /agyis-harmonize."""
        ws_dir = self.isolated_base / "legacy_ws"
        (ws_dir / ".agent").mkdir(parents=True)

        res = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res.success)
        self.assertIsNotNone(res.legacy_notice)
        self.assertIn(".agent", res.legacy_notice)
        self.assertIn("/agyis-harmonize", res.legacy_notice)

        ws_wf = self.isolated_base / "legacy_wf_only"
        (ws_wf / "workflows").mkdir(parents=True)
        res_wf = install_workspace(ws_wf, source_dir=REPO_ROOT)
        self.assertTrue(res_wf.success)
        self.assertIsNotNone(res_wf.legacy_notice)
        self.assertIn("workflow", res_wf.legacy_notice.lower())

    def test_find_workspace_root(self) -> None:
        """find_workspace_root walks up directory tree to find marker files."""
        ws_dir = self.isolated_base / "project_root"
        nested_dir = ws_dir / "src" / "deep" / "nested"
        nested_dir.mkdir(parents=True)
        (ws_dir / ".git").mkdir()

        root = find_workspace_root(nested_dir)
        self.assertEqual(root, ws_dir)
        self.assertEqual(find_workspace_root(ws_dir), ws_dir)

    def test_cli_init_subcommand(self) -> None:
        """CLI `psl init` initializes a workspace project."""
        ws_dir = self.isolated_base / "cli_ws"
        ws_dir.mkdir(parents=True)
        (ws_dir / "pyproject.toml").write_text("[project]\nname = 'sample-py'\n", encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["init", str(ws_dir), "--yes", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertEqual(data["stack"], "python")
            self.assertIn("agyis-stack-standards", data["skills_installed"])
            self.assertTrue((ws_dir / "AGENTS.md").is_file())

    def test_install_workspace_with_standalone_plugin_layout(self) -> None:
        """install_workspace resolves skills, agents, and rules when source is a distributed plugin layout."""
        fake_plugin = self.isolated_base / "dist_plugin"
        (fake_plugin / "skills" / "agyis-harmonize").mkdir(parents=True)
        (fake_plugin / "skills" / "agyis-harmonize" / "SKILL.md").write_text("# Harmonize", encoding="utf-8")
        (fake_plugin / "agents").mkdir(parents=True)
        (fake_plugin / "agents" / "hammer.md").write_text("# Hammer", encoding="utf-8")
        (fake_plugin / "rules").mkdir(parents=True)
        (fake_plugin / "rules" / "AGENTS.md").write_text("Universal Rules", encoding="utf-8")

        ws_dir = self.isolated_base / "dist_ws"
        ws_dir.mkdir(parents=True)

        res = install_workspace(
            ws_dir,
            skills=["agyis-harmonize"],
            include_agents=True,
            source_dir=fake_plugin,
        )
        self.assertTrue(res.success)
        self.assertIn("agyis-harmonize", res.skills_installed)
        self.assertTrue((ws_dir / ".agents" / "skills" / "agyis-harmonize" / "SKILL.md").is_file())
        self.assertIn("hammer", res.agents_installed)
        self.assertTrue((ws_dir / ".agents" / "agents" / "hammer.md").is_file())
        self.assertTrue((ws_dir / "AGENTS.md").is_file())
        self.assertIn("Universal Rules", (ws_dir / "AGENTS.md").read_text(encoding="utf-8"))

    def test_tagged_rules_migration_from_legacy_psl_harness(self) -> None:
        """Workspace AGENTS.md converts legacy PSL-HARNESS blocks to AGYIS-HARNESS in place."""
        ws_dir = self.isolated_base / "workspace_legacy_migration"
        ws_dir.mkdir(parents=True)
        rules_file = ws_dir / "AGENTS.md"

        legacy_rules = (
            "# Existing Domain Rules\n\n"
            "- Wait 10 minutes before merging PRs to allow CI fences to settle.\n"
            "- Always target staging branch.\n\n"
            "<!-- Added by PSL-HARNESS -->\n"
            "# Universal Empirical Agent Rules: PSL Harness Guidelines\n"
            "- Pre-flight tool availability\n"
            "<!-- End PSL-HARNESS -->\n\n"
            "# Custom Footer Rules\n"
            "- Enforce clean code hygiene.\n"
        )
        rules_file.write_text(legacy_rules, encoding="utf-8")

        res1 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res1.success)
        self.assertTrue(res1.rules_updated)

        updated_content = rules_file.read_text(encoding="utf-8")
        self.assertIn("# Existing Domain Rules", updated_content)
        self.assertIn("- Wait 10 minutes before merging PRs", updated_content)
        self.assertIn("- Always target staging branch.", updated_content)
        self.assertIn("# Custom Footer Rules", updated_content)
        self.assertIn("- Enforce clean code hygiene.", updated_content)
        self.assertNotIn("<!-- Added by PSL-HARNESS -->", updated_content)
        self.assertNotIn("<!-- End PSL-HARNESS -->", updated_content)
        self.assertIn("<!-- Added by AGYIS-HARNESS -->", updated_content)
        self.assertIn("<!-- End AGYIS-HARNESS -->", updated_content)
        self.assertEqual(updated_content.count("<!-- Added by AGYIS-HARNESS -->"), 1)
        self.assertEqual(updated_content.count("<!-- End AGYIS-HARNESS -->"), 1)

        res2 = install_workspace(ws_dir, source_dir=REPO_ROOT)
        self.assertTrue(res2.success)
        self.assertFalse(res2.rules_updated)

        re_read_content = rules_file.read_text(encoding="utf-8")
        self.assertEqual(re_read_content, updated_content)
        self.assertEqual(re_read_content.count("<!-- Added by AGYIS-HARNESS -->"), 1)
        self.assertEqual(re_read_content.count("<!-- End AGYIS-HARNESS -->"), 1)
        self.assertEqual(re_read_content.count("<!-- Added by PSL-HARNESS -->"), 0)
        self.assertEqual(re_read_content.count("<!-- End PSL-HARNESS -->"), 0)

    def test_tagged_rules_constants_and_pattern_exports(self) -> None:
        """TAG_START, TAG_END, LEGACY_TAG_START, LEGACY_TAG_END, and TAGGED_BLOCK_PATTERN are exported."""
        from harness.delivery import (
            LEGACY_TAG_END,
            LEGACY_TAG_START,
            TAG_END,
            TAG_START,
            TAGGED_BLOCK_PATTERN,
        )

        self.assertEqual(TAG_START, "<!-- Added by AGYIS-HARNESS -->")
        self.assertEqual(TAG_END, "<!-- End AGYIS-HARNESS -->")
        self.assertEqual(LEGACY_TAG_START, "<!-- Added by PSL-HARNESS -->")
        self.assertEqual(LEGACY_TAG_END, "<!-- End PSL-HARNESS -->")

        self.assertTrue(bool(TAGGED_BLOCK_PATTERN.search(f"{TAG_START}\nRules\n{TAG_END}")))
        self.assertTrue(bool(TAGGED_BLOCK_PATTERN.search(f"{LEGACY_TAG_START}\nRules\n{LEGACY_TAG_END}")))
        self.assertTrue(bool(TAGGED_BLOCK_PATTERN.search(f"{LEGACY_TAG_START}\nRules\n{TAG_END}")))
        self.assertFalse(bool(TAGGED_BLOCK_PATTERN.search("# Plain rules without demarcations")))

    def test_extract_command_dictionary_node(self) -> None:
        """Extracts command dictionary from package.json with pnpm, yarn, bun, and npm."""
        ws = self.isolated_base / "node_cmd_ws"
        ws.mkdir(parents=True)
        (ws / "package.json").write_text(
            json.dumps({"scripts": {"test": "vitest", "build": "tsc", "lint": "eslint ."}}),
            encoding="utf-8",
        )
        (ws / "pnpm-lock.yaml").write_text("", encoding="utf-8")

        cmds = extract_command_dictionary(ws)
        self.assertEqual(cmds.get("test"), "pnpm test")
        self.assertEqual(cmds.get("build"), "pnpm build")
        self.assertEqual(cmds.get("lint"), "pnpm lint")

    def test_extract_command_dictionary_python(self) -> None:
        """Extracts command dictionary from pyproject.toml with pytest and ruff."""
        ws = self.isolated_base / "py_cmd_ws"
        ws.mkdir(parents=True)
        (ws / "pyproject.toml").write_text(
            '[tool.pytest.ini_options]\naddopts = "-q"\n[tool.ruff]\nline-length = 88\n',
            encoding="utf-8",
        )

        cmds = extract_command_dictionary(ws)
        self.assertEqual(cmds.get("test"), "pytest")
        self.assertEqual(cmds.get("lint"), "ruff check .")
        self.assertEqual(cmds.get("format"), "ruff format .")

    def test_extract_command_dictionary_makefile(self) -> None:
        """Extracts command dictionary from Makefile."""
        ws = self.isolated_base / "make_cmd_ws"
        ws.mkdir(parents=True)
        (ws / "Makefile").write_text(
            "all:\n\tgcc main.c\n\ntest:\n\t./test.sh\n\nclean:\n\trm -rf *.o\n",
            encoding="utf-8",
        )

        cmds = extract_command_dictionary(ws)
        self.assertEqual(cmds.get("all"), "make all")
        self.assertEqual(cmds.get("test"), "make test")
        self.assertEqual(cmds.get("clean"), "make clean")

    def test_extract_command_dictionary_rust_and_go(self) -> None:
        """Extracts command dictionary from Cargo.toml and go.mod."""
        ws_rust = self.isolated_base / "rust_cmd_ws"
        ws_rust.mkdir(parents=True)
        (ws_rust / "Cargo.toml").write_text('[package]\nname = "foo"\n', encoding="utf-8")
        rust_cmds = extract_command_dictionary(ws_rust)
        self.assertEqual(rust_cmds.get("test"), "cargo test")
        self.assertEqual(rust_cmds.get("build"), "cargo build")
        self.assertEqual(rust_cmds.get("lint"), "cargo clippy")

        ws_go = self.isolated_base / "go_cmd_ws"
        ws_go.mkdir(parents=True)
        (ws_go / "go.mod").write_text("module example.com/foo\n", encoding="utf-8")
        go_cmds = extract_command_dictionary(ws_go)
        self.assertEqual(go_cmds.get("test"), "go test ./...")
        self.assertEqual(go_cmds.get("build"), "go build ./...")

    def test_install_workspace_dry_run_zero_mutations(self) -> None:
        """install_workspace with dry_run=True performs zero filesystem modifications."""
        ws = self.isolated_base / "dry_run_ws"
        ws.mkdir(parents=True)
        (ws / "package.json").write_text(
            json.dumps({"scripts": {"test": "jest"}}),
            encoding="utf-8",
        )

        res = install_workspace(ws, dry_run=True, source_dir=REPO_ROOT)
        self.assertTrue(res.success)
        self.assertTrue(res.dry_run)
        self.assertEqual(res.stack, "typescript")
        self.assertIn("agyis-stack-standards", res.skills_installed)
        self.assertEqual(res.command_dictionary.get("test"), "npm test")

        self.assertFalse((ws / ".agents").exists())
        self.assertFalse((ws / "AGENTS.md").exists())

    def test_install_workspace_injects_command_dictionary(self) -> None:
        """install_workspace embeds extracted command dictionary into AGENTS.md."""
        ws = self.isolated_base / "inject_cmd_ws"
        ws.mkdir(parents=True)
        (ws / "package.json").write_text(
            json.dumps({"scripts": {"test": "jest", "build": "tsc"}}),
            encoding="utf-8",
        )

        res = install_workspace(ws, dry_run=False, source_dir=REPO_ROOT)
        self.assertTrue(res.success)
        self.assertFalse(res.dry_run)
        self.assertTrue((ws / "AGENTS.md").is_file())

        content = (ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("# ◆ Project Verification & Native Toolchain", content)
        self.assertIn("npm test", content)
        self.assertIn("<!-- Added by AGYIS-HARNESS -->", content)

    def test_cmd_init_with_role_and_subproject(self) -> None:
        """cmd_init targets subproject and provisions decoupled role skills."""
        ws = self.isolated_base / "monorepo_init_subproject"
        ws.mkdir(parents=True)
        (ws / "pnpm-workspace.yaml").write_text("packages:\n  - 'services/*'\n", encoding="utf-8")

        svc_api = ws / "services" / "api"
        svc_api.mkdir(parents=True)
        (svc_api / "pyproject.toml").write_text("[project]\nname = 'api'\n", encoding="utf-8")

        args = argparse.Namespace(
            path=str(ws),
            subproject="services/api",
            stack=None,
            role="backend",
            skills=None,
            agents=None,
            override=False,
            no_dedup=False,
            dry_run=False,
            json=True,
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            exit_code = cmd_init(args)
            self.assertEqual(exit_code, 0)
            data = json.loads(mock_stdout.getvalue())
            self.assertTrue(data["success"])
            self.assertEqual(data["role"], "backend")
            self.assertEqual(data["subproject"], "services/api")
            self.assertIn("agyis-stack-standards", data["skills_installed"])
            self.assertIn("agyis-test-contracts", data["skills_installed"])
            self.assertIn("db-ops", data["skills_installed"])

        self.assertTrue((svc_api / ".agents" / "skills" / "agyis-stack-standards" / "SKILL.md").is_file())
        self.assertTrue((svc_api / ".agents" / "skills" / "db-ops" / "SKILL.md").is_file())
        self.assertTrue((svc_api / "AGENTS.md").is_file())

    def test_cmd_init_monorepo_auto_discovery(self) -> None:
        """cmd_init at monorepo root auto-detects polyglot child services at depth 2."""
        ws = self.isolated_base / "monorepo_root_init"
        ws.mkdir(parents=True)
        (ws / "turbo.json").write_text("{}", encoding="utf-8")

        app_web = ws / "apps" / "web"
        app_web.mkdir(parents=True)
        (app_web / "tsconfig.json").write_text("{}", encoding="utf-8")

        svc_api = ws / "services" / "api"
        svc_api.mkdir(parents=True)
        (svc_api / "pyproject.toml").write_text("[project]\nname = 'api'\n", encoding="utf-8")

        args = argparse.Namespace(
            path=str(ws),
            subproject=None,
            stack=None,
            role=None,
            skills=None,
            agents=None,
            override=False,
            no_dedup=False,
            dry_run=False,
            json=True,
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout, patch(
            "harness.commands.init.resolve_skills_for_workspace",
            side_effect=AssertionError("monorepo preset path should not fall back"),
        ):
            exit_code = cmd_init(args)
            self.assertEqual(exit_code, 0)
            data = json.loads(mock_stdout.getvalue())
            self.assertTrue(data["success"])
            self.assertIn("agyis-stack-standards", data["skills_installed"])
            self.assertIn("agyis-test-contracts", data["skills_installed"])
            self.assertNotIn("db-ops", data["skills_installed"])

    def test_cmd_init_boundary_role_cli(self) -> None:
        """cmd_init with role='cli' installs zero extraneous backend skills."""
        ws = self.isolated_base / "cli_tool_ws"
        ws.mkdir(parents=True)
        (ws / "pyproject.toml").write_text("[project]\nname = 'cli-tool'\n", encoding="utf-8")

        args = argparse.Namespace(
            path=str(ws),
            subproject=None,
            stack="python",
            role="cli",
            skills=None,
            agents=None,
            override=False,
            no_dedup=False,
            dry_run=False,
            json=True,
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            exit_code = cmd_init(args)
            self.assertEqual(exit_code, 0)
            data = json.loads(mock_stdout.getvalue())
            self.assertTrue(data["success"])
            self.assertIn("agyis-stack-standards", data["skills_installed"])
            self.assertIn("agyis-test-contracts", data["skills_installed"])
            self.assertNotIn("db-ops", data["skills_installed"])


class TestDeliveryEngineRemediation(unittest.TestCase):
    """Hermetic unit tests for Delivery Engine remediation:
    - Dynamic license matching (MIT vs Apache-2.0)
    - Context-aware command descriptions
    - Shared-mesh symlink preservation in .agents/skills/<name>
    """

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name) / "workspace"
        self.ws.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_detect_repository_license(self) -> None:
        """detect_repository_license detects MIT and Apache-2.0 across manifests."""
        self.assertIsNone(detect_repository_license(self.ws / "nonexistent"))

        (self.ws / "package.json").write_text(json.dumps({"name": "pkg", "license": "MIT"}), encoding="utf-8")
        self.assertEqual(detect_repository_license(self.ws), "MIT")

        (self.ws / "package.json").unlink()
        (self.ws / "pyproject.toml").write_text('[project]\nname = "py"\nlicense = "Apache-2.0"\n', encoding="utf-8")
        self.assertEqual(detect_repository_license(self.ws), "Apache-2.0")

        (self.ws / "pyproject.toml").unlink()
        (self.ws / "Cargo.toml").write_text('[package]\nname = "rs"\nlicense = "MIT OR Apache-2.0"\n', encoding="utf-8")
        self.assertEqual(detect_repository_license(self.ws), "MIT OR Apache-2.0")

        (self.ws / "Cargo.toml").unlink()
        (self.ws / "LICENSE").write_text("MIT License\n\nPermission is hereby granted...", encoding="utf-8")
        self.assertEqual(detect_repository_license(self.ws), "MIT")

        (self.ws / "LICENSE").write_text("Apache License\nVersion 2.0, January 2004\n...", encoding="utf-8")
        self.assertEqual(detect_repository_license(self.ws), "Apache-2.0")

    def test_adapt_spdx_license(self) -> None:
        """adapt_spdx_license replaces SPDX identifiers appropriately."""
        original = "# SPDX-License-Identifier: Apache-2.0\n# Copyright 2026\n"
        adapted = adapt_spdx_license(original, "MIT")
        self.assertIn("SPDX-License-Identifier: MIT", adapted)
        self.assertNotIn("SPDX-License-Identifier: Apache-2.0", adapted)
        self.assertEqual(adapt_spdx_license(original, "Apache-2.0"), original)

    def test_adapt_spdx_license_compound_expressions(self) -> None:
        """adapt_spdx_license handles compound expressions, parentheses, and boolean operators without corrupting comment tags."""
        s1 = "<!-- SPDX-License-Identifier: Apache-2.0 -->"
        res1 = adapt_spdx_license(s1, "MIT OR Apache-2.0")
        self.assertEqual(res1, "<!-- SPDX-License-Identifier: MIT OR Apache-2.0 -->")

        res2 = adapt_spdx_license(res1, "GPL-3.0")
        self.assertEqual(res2, "<!-- SPDX-License-Identifier: GPL-3.0 -->")

        res3 = adapt_spdx_license(res2, "(MIT AND BSD-3-Clause)")
        self.assertEqual(res3, "<!-- SPDX-License-Identifier: (MIT AND BSD-3-Clause) -->")

        s4 = "/* SPDX-License-Identifier: MIT OR Apache-2.0 */"
        res4 = adapt_spdx_license(s4, "Apache-2.0")
        self.assertEqual(res4, "/* SPDX-License-Identifier: Apache-2.0 */")

        s5 = "# SPDX-License-Identifier: MIT OR Apache-2.0\n# Next comment line\n"
        res5 = adapt_spdx_license(s5, "GPL-3.0")
        self.assertEqual(res5, "# SPDX-License-Identifier: GPL-3.0\n# Next comment line\n")

        s6 = "<!-- SPDX-License-Identifier: GPL-2.0-only WITH Classpath-exception-2.0 -->"
        res6 = adapt_spdx_license(s6, "MIT")
        self.assertEqual(res6, "<!-- SPDX-License-Identifier: MIT -->")

        self.assertEqual(adapt_spdx_license(s1, ""), s1)
        self.assertEqual(adapt_spdx_license(s1, None), s1)

    def test_extract_command_descriptions(self) -> None:
        """extract_command_descriptions infers context-aware semantic descriptions."""
        (self.ws / "package.json").write_text(
            json.dumps({
                "name": "app",
                "scripts": {
                    "clean": "pkill -f myapp || true",
                    "dev": "tauri dev",
                    "build": "tauri build",
                }
            }),
            encoding="utf-8",
        )
        descs = extract_command_descriptions(self.ws)
        self.assertEqual(descs.get("clean"), "Terminate zombie sidecar/app processes")
        self.assertEqual(descs.get("dev"), "Start local desktop/mobile development application")
        self.assertEqual(descs.get("build"), "Build application package & native binaries")

    def test_symlink_aware_skill_provisioning(self) -> None:
        """install_workspace preserves existing symlinks under .agents/skills/."""
        shared_dir = self.ws.parent / "shared_skills" / "agyis-stack-standards"
        shared_dir.mkdir(parents=True)
        shared_skill = shared_dir / "SKILL.md"
        shared_skill.write_text("---\nname: agyis-stack-standards\ndescription: old\n---\nOld content\n", encoding="utf-8")

        skills_parent = self.ws / ".agents" / "skills"
        skills_parent.mkdir(parents=True)
        ws_skill_dir = skills_parent / "agyis-stack-standards"
        symlink_or_skip(self, ws_skill_dir, shared_dir)

        self.assertTrue(ws_skill_dir.is_symlink())

        res = install_workspace(self.ws, skills=["agyis-stack-standards"], override=True)
        self.assertTrue(res.success)
        self.assertIn("agyis-stack-standards", res.skills_installed)
        self.assertTrue(ws_skill_dir.is_symlink())
        self.assertEqual(ws_skill_dir.resolve(), shared_dir.resolve())

        content = (shared_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Old content", content)
        self.assertIn("name: agyis-stack-standards", content)

    def test_dynamic_license_adaptation_in_install_workspace(self) -> None:
        """install_workspace adapts license to MIT when repo is MIT."""
        (self.ws / "package.json").write_text(json.dumps({"name": "mit-app", "license": "MIT"}), encoding="utf-8")
        res = install_workspace(self.ws, skills=["agyis-stack-standards"])
        self.assertTrue(res.success)

        agents_rule = self.ws / "AGENTS.md"
        self.assertTrue(agents_rule.is_file())
        self.assertIn("SPDX-License-Identifier: MIT", agents_rule.read_text(encoding="utf-8"))

        skill_file = self.ws / ".agents" / "skills" / "agyis-stack-standards" / "SKILL.md"
        self.assertTrue(skill_file.is_file())
        self.assertIn("SPDX-License-Identifier: MIT", skill_file.read_text(encoding="utf-8"))

    def test_dynamic_compound_license_adaptation_in_install_workspace(self) -> None:
        """install_workspace adapts license to compound expression when repo has compound license."""
        (self.ws / "Cargo.toml").write_text('[package]\nname = "rs"\nlicense = "MIT OR Apache-2.0"\n', encoding="utf-8")
        res = install_workspace(self.ws, skills=["agyis-stack-standards"])
        self.assertTrue(res.success)

        agents_rule = self.ws / "AGENTS.md"
        self.assertTrue(agents_rule.is_file())
        self.assertIn("SPDX-License-Identifier: MIT OR Apache-2.0", agents_rule.read_text(encoding="utf-8"))

        skill_file = self.ws / ".agents" / "skills" / "agyis-stack-standards" / "SKILL.md"
        self.assertTrue(skill_file.is_file())
        self.assertIn("SPDX-License-Identifier: MIT OR Apache-2.0", skill_file.read_text(encoding="utf-8"))

    def test_install_workspace_emits_slim_prettier_clean_agents_md(self) -> None:
        """install_workspace strips frontmatter, global PSL-INV duplicates, and inapplicable CLIs."""
        (self.ws / "package.json").write_text(
            json.dumps({"name": "ts-only", "license": "MIT", "scripts": {"test": "vitest"}}),
            encoding="utf-8",
        )
        res = install_workspace(self.ws, stack="typescript", skills=["agyis-stack-standards"], source_dir=REPO_ROOT)
        self.assertTrue(res.success)

        content = (self.ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("trigger: manual", content)
        self.assertNotIn("PSL-INV-001)", content)
        self.assertNotIn("agyis audit aff", content)
        self.assertNotIn("agyis verify --spec", content)
        self.assertIn("Inherits universal invariants PSL-INV-001 through PSL-INV-008", content)
        self.assertTrue(content.endswith("\n"))
        self.assertFalse(content.endswith("\n\n"))
        for line in content.splitlines():
            self.assertEqual(line, line.rstrip(" \t"))

    def test_install_workspace_relocates_custom_sections_and_repairs_heading_fence(self) -> None:
        """install_workspace rescues custom sections inside legacy fences and fixes ## <!-- Added by ... -->."""
        (self.ws / "AGENTS.md").write_text(
            "# Workspace Rules\n\n"
            "## <!-- Added by AGYIS-HARNESS -->\n"
            "## 2. Empirical Verification & Clean-Room Testing (PSL-INV-001)\n"
            "- Global copy.\n\n"
            "## 2.1 Oracle Grounding Invariant\n"
            "- Keep this custom invariant.\n"
            "<!-- End AGYIS-HARNESS -->\n",
            encoding="utf-8",
        )
        res1 = install_workspace(self.ws, skills=[], source_dir=REPO_ROOT)
        self.assertTrue(res1.success)
        self.assertTrue(res1.rules_updated)

        updated = (self.ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("## <!-- Added by AGYIS-HARNESS -->", updated)
        self.assertNotIn("Global copy.", updated)
        self.assertIn("<!-- Added by AGYIS-HARNESS -->", updated)
        self.assertGreater(
            updated.index("## 2.1 Oracle Grounding Invariant"),
            updated.index("<!-- End AGYIS-HARNESS -->"),
        )

        res2 = install_workspace(self.ws, skills=[], source_dir=REPO_ROOT)
        self.assertTrue(res2.success)
        self.assertFalse(res2.rules_updated)


if __name__ == "__main__":
    unittest.main()

