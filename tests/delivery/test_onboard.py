# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic test suite for `agyis onboard` core lifecycle, branches, safety patches,
skill selection, legacy pruning, build-cache purging, and fail-closed rollback (ADR-031).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.cli import main as cli_main
from harness.commands.onboard import _collect_scoped_runtime_path_hints, cmd_onboard
from harness.delivery import REPO_ROOT, verify_zero_git_pollution
from harness.delivery.cache import purge_workspace_build_caches
from tests.helpers.cli import run_cli
from tests.helpers.git import commit_file, git_run, make_repo

pytestmark = pytest.mark.integration


def _create_isolated_cfg(root: Path) -> Path:
    isolated_cfg = root / "isolated_cfg"
    stub_plugin = isolated_cfg / "plugins" / "isolated_stub" / "skills" / "isolated_skill"
    stub_plugin.mkdir(parents=True)
    (stub_plugin / "SKILL.md").write_text("# Isolated Skill\n", encoding="utf-8")
    return isolated_cfg


class _OnboardRepoBase(unittest.TestCase):
    """Shared template-repo base to avoid redundant git init/commit subprocesses."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_td = tempfile.TemporaryDirectory()
        cls._tpl_root = Path(cls._class_td.name).resolve()
        cls._base_tpl = cls._tpl_root / "base_tpl"
        make_repo(cls._base_tpl, branch="main", user_name="TestUser", user_email="test@example.com")
        (cls._base_tpl / "README.md").write_text("# Test Repo\n", encoding="utf-8")
        commit_file(cls._base_tpl, ".gitignore", ".next\n.turbo\nnode_modules\n", "Initial commit")
        git_run(cls._base_tpl, "add", "README.md")
        git_run(cls._base_tpl, "commit", "--amend", "--no-edit")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._class_td.cleanup()

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name).resolve()
        self.isolated_cfg = _create_isolated_cfg(self.ws)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _clone_base_repo(self, name: str) -> Path:
        dst = self.ws / name
        shutil.copytree(self._base_tpl, dst, ignore=shutil.ignore_patterns("*.lock"))
        return dst


class TestOnboardCommand(_OnboardRepoBase):
    """Hermetic unit tests for cmd_onboard core lifecycle."""

    def test_onboard_harness_host_notice(self):
        """Verifies onboarding against Agyis harness repo itself emits an exemption notice."""
        with patch.dict(os.environ, {"AGYIS_OFFLINE": "1"}):
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_onboard(REPO_ROOT)
                self.assertEqual(code, 0)
                self.assertIn("Notice: Workspace is the Agyis harness host repository", mock_out.getvalue())

            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_onboard(REPO_ROOT, json_output=True)
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue().strip())
                self.assertTrue(data["success"])
                self.assertTrue(data["is_harness_host"])
                self.assertIn("Notice: Workspace is the Agyis harness host repository", data["message"])

    def test_onboard_auxiliary_clone_notice(self):
        """Verifies onboarding against an auxiliary clone emits an exemption notice."""
        aux_ws = self._clone_base_repo("repo-2")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(aux_ws)
            self.assertEqual(code, 0)
            self.assertIn("Notice: Workspace is an auxiliary clone", mock_out.getvalue())

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(aux_ws, json_output=True)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertTrue(data["is_auxiliary_clone"])

    def test_onboard_dry_run_zero_mutation(self):
        """Verifies dry-run previews onboarding actions without creating .agents/ or modifying disk."""
        target = self._clone_base_repo("sample-project")
        commit_file(target, ".agent/rules/rule.md", "Legacy rule\n", "Add legacy .agent")
        legacy = target / ".agent"

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, dry_run=True, lang="python", role="cli")
            self.assertEqual(code, 0)
            self.assertIn("[DRY-RUN]", mock_out.getvalue())

        self.assertFalse((target / ".agents").exists())
        self.assertTrue(legacy.exists())

    def test_onboard_live_lifecycle_and_pruning(self):
        """Verifies end-to-end live onboarding: harmonization, pruning, archive, skills, rules."""
        target = self._clone_base_repo("purr-client")
        legacy = target / ".agent"
        (legacy / "workflows").mkdir(parents=True)
        (legacy / "workflows" / "deploy.md").write_text("# Deploy Workflow\n", encoding="utf-8")
        (legacy / "rules").mkdir(parents=True)
        (legacy / "rules" / "custom.md").write_text("# Custom Rule\n", encoding="utf-8")
        git_run(target, "add", ".agent")
        git_run(target, "commit", "-m", "Add legacy .agent")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(
                target,
                lang="python",
                role="backend",
                prune_legacy=True,
                config_dir=self.isolated_cfg,
            )
        self.assertEqual(code, 0)

        self.assertFalse(legacy.exists())
        self.assertTrue((target / ".agents" / "skills" / "deploy" / "SKILL.md").exists())
        self.assertTrue((target / ".agents" / "rules" / "custom.md").exists())
        self.assertTrue((target / "AGENTS.md").exists())
        self.assertIn("<!-- Added by AGYIS-HARNESS -->", (target / "AGENTS.md").read_text(encoding="utf-8"))

        archive_dir = target / ".agents" / "archive"
        self.assertTrue(archive_dir.is_dir())
        tarballs = list(archive_dir.glob("legacy-agent-backup-*.tar.gz"))
        self.assertEqual(len(tarballs), 1)

        skills_dir = target / ".agents" / "skills"
        self.assertTrue((skills_dir / "agyis-stack-standards").exists())
        self.assertTrue((skills_dir / "agyis-test-contracts").exists())
        self.assertTrue((skills_dir / "db-ops").exists())

        pollution = verify_zero_git_pollution(target)
        self.assertEqual(pollution, [])

    def test_onboard_subproject_monorepo(self):
        """Verifies localized onboarding of a subproject inside a monorepo."""
        target = self._clone_base_repo("monorepo")
        commit_file(target, "services/billing/package.json", '{"name": "billing"}\n', "Add services/billing")
        sub = target / "services" / "billing"

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(
                target,
                subproject="services/billing",
                lang="typescript",
                role="frontend",
                config_dir=self.isolated_cfg,
            )
        self.assertEqual(code, 0)

        sub_skills = sub / ".agents" / "skills"
        self.assertTrue((sub_skills / "agyis-stack-standards").exists())
        self.assertTrue((sub_skills / "agyis-test-contracts").exists())
        self.assertFalse((sub_skills / "db-ops").exists())

    def test_onboard_polyglot_comma_separated_lang(self):
        """Verifies onboarding with comma-separated --lang provisions skills for all stacks."""
        target = self._clone_base_repo("polyglot-tauri")
        (target / "package.json").write_text('{"name": "polyglot-app"}\n', encoding="utf-8")
        (target / "src-tauri").mkdir()
        (target / "src-tauri" / "Cargo.toml").write_text('[package]\nname = "src-tauri"\n', encoding="utf-8")
        git_run(target, "add", ".")
        git_run(target, "commit", "-m", "Initial polyglot layout")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(
                target,
                lang="typescript,rust",
                role="desktop_gui",
                config_dir=self.isolated_cfg,
            )
        self.assertEqual(code, 0)

        skills_dir = target / ".agents" / "skills"
        self.assertTrue((skills_dir / "agyis-stack-standards").exists())
        self.assertTrue((skills_dir / "agyis-test-contracts").exists())
        self.assertTrue((skills_dir / "display-ops").exists())


class TestOnboardBranchesAndSafety(_OnboardRepoBase):
    """Hermetic tests for dirty-tree safety patches and branch creation."""

    def test_onboard_dirty_working_tree_aborts_without_allow_dirty(self):
        """Verifies onboarding aborts with exit code 1 if working tree has uncommitted modifications without --allow-dirty."""
        target = self._clone_base_repo("dirty-repo-abort")
        (target / "dirty.txt").write_text("uncommitted content\n", encoding="utf-8")

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err, \
             patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, allow_dirty=False)
            self.assertEqual(code, 1)
            self.assertIn("Working tree has uncommitted changes", mock_err.getvalue())

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, allow_dirty=False, json_output=True)
            self.assertEqual(code, 1)
            data = json.loads(mock_out.getvalue().strip())
            self.assertFalse(data["success"])
            self.assertTrue(data["is_dirty"])
            self.assertIn("Working tree has uncommitted changes", data["error"])

    def test_onboard_dirty_working_tree_proceeds_with_allow_dirty_and_exports_patch(self):
        """Verifies --allow-dirty records pre-onboard diff to .agents/artifacts/pre_onboard_safety.patch."""
        target = self._clone_base_repo("dirty-repo-allow")
        (target / "README.md").write_text("# Test Repo modified\n", encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, allow_dirty=True, json_output=True, config_dir=self.isolated_cfg)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            patch_expected = str(target / ".agents" / "artifacts" / "pre_onboard_safety.patch")
            self.assertEqual(data["safety_patch"], patch_expected)

        patch_file = target / ".agents" / "artifacts" / "pre_onboard_safety.patch"
        compat_patch_file = target / ".agents" / "artifacts" / "wip-safety-pre-onboard.patch"
        self.assertTrue(patch_file.is_file())
        self.assertTrue(compat_patch_file.exists())
        patch_text = patch_file.read_text(encoding="utf-8")
        self.assertIn("+# Test Repo modified", patch_text)

    def test_onboard_dirty_working_tree_dry_run_with_allow_dirty(self):
        """Verifies dry-run reports safety patch path without writing patch to disk."""
        target = self._clone_base_repo("dirty-repo-dry-run")
        (target / "README.md").write_text("# Modified in dry run\n", encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, allow_dirty=True, dry_run=True, json_output=True, config_dir=self.isolated_cfg)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["dry_run"])
            patch_expected = str(target / ".agents" / "artifacts" / "pre_onboard_safety.patch")
            self.assertEqual(data["safety_patch"], patch_expected)

        patch_file = target / ".agents" / "artifacts" / "pre_onboard_safety.patch"
        compat_patch_file = target / ".agents" / "artifacts" / "wip-safety-pre-onboard.patch"
        self.assertFalse(patch_file.exists())
        self.assertFalse(compat_patch_file.exists())

    def test_onboard_create_branch_default_and_custom(self):
        """Verifies --create-branch switches to default chore/agyis-harness-onboarding or custom branch."""
        target_default = self._clone_base_repo("branch-repo-default")
        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target_default, create_branch=True, config_dir=self.isolated_cfg)
        self.assertEqual(code, 0)
        self.assertEqual(git_run(target_default, "branch", "--show-current"), "chore/agyis-harness-onboarding")

        target_custom = self._clone_base_repo("branch-repo-custom")
        with patch("sys.stdout", new_callable=io.StringIO):
            code2 = cmd_onboard(target_custom, create_branch="feat/custom-onboard", config_dir=self.isolated_cfg)
        self.assertEqual(code2, 0)
        self.assertEqual(git_run(target_custom, "branch", "--show-current"), "feat/custom-onboard")

    def test_onboard_create_branch_already_exists(self):
        """Verifies checking out an already-existing branch succeeds cleanly."""
        target = self._clone_base_repo("branch-repo-exists")
        git_run(target, "branch", "chore/agyis-harness-onboarding")
        self.assertEqual(git_run(target, "branch", "--show-current"), "main")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, create_branch=True, config_dir=self.isolated_cfg)
        self.assertEqual(code, 0)
        self.assertEqual(git_run(target, "branch", "--show-current"), "chore/agyis-harness-onboarding")

    def test_cli_onboard_allow_dirty_and_create_branch_flags(self):
        """Verifies CLI argument parsing for --allow-dirty, --create-branch, --purge-caches, and --no-cache-purge."""
        target = self._clone_base_repo("cli-flags-repo")
        (target / "README.md").write_text("# Dirty file\n", encoding="utf-8")

        res_fail = run_cli(["onboard", str(target), "--json"], main_fn=lambda argv: cli_main(argv, prog="agyis"))
        self.assertEqual(res_fail.returncode, 1)
        data_fail = json.loads(res_fail.stdout.strip())
        self.assertFalse(data_fail["success"])
        self.assertTrue(data_fail["is_dirty"])

        res_ok = run_cli(
            [
                "onboard",
                str(target),
                "--allow-dirty",
                "--create-branch",
                "--no-cache-purge",
                "--dry-run",
                "--json",
                "--config-dir",
                str(self.isolated_cfg),
            ],
            main_fn=lambda argv: cli_main(argv, prog="agyis"),
        )
        self.assertEqual(res_ok.returncode, 0)
        data = json.loads(res_ok.stdout.strip())
        self.assertEqual(data["created_branch"], "chore/agyis-harness-onboarding")
        self.assertIn("pre_onboard_safety.patch", data["safety_patch"])
        self.assertEqual(data["purged_caches"], [])
        self.assertEqual(data["caches_purged"], [])

        res_custom = run_cli(
            [
                "onboard",
                str(target),
                "--allow-dirty",
                "--create-branch",
                "feat/custom-branch",
                "--dry-run",
                "--json",
                "--config-dir",
                str(self.isolated_cfg),
            ],
            main_fn=lambda argv: cli_main(argv, prog="agyis"),
        )
        self.assertEqual(res_custom.returncode, 0)
        data_custom = json.loads(res_custom.stdout.strip())
        self.assertEqual(data_custom["created_branch"], "feat/custom-branch")


class TestOnboardCacheAndRollback(unittest.TestCase):
    """Hermetic tests for Track E `.turbo/cache/` purge, exclude, rollback, and runtime hints."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.cfg_dir = self.root / "cfg"
        stub = self.cfg_dir / "plugins" / "stub" / "skills" / "stub-skill"
        stub.mkdir(parents=True)
        (stub / "SKILL.md").write_text("# Stub\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_tracked_turbo_preserves_tracked_files_while_purging_untracked_turbo_cache(self) -> None:
        ws = make_repo(self.root / "turbo-tracked-repo")

        root_turbo = ws / ".turbo"
        (root_turbo / "cache").mkdir(parents=True)
        (root_turbo / "config.json").write_text('{"team":"psl"}\n', encoding="utf-8")
        (root_turbo / "cache" / "artifact.tar.zst").write_text("stale\n", encoding="utf-8")

        app_turbo = ws / "apps" / "web" / ".turbo"
        (app_turbo / "cache").mkdir(parents=True)
        (app_turbo / "turbo-test.log").write_text("tracked log\n", encoding="utf-8")
        (app_turbo / "cache" / "run.json").write_text("{}\n", encoding="utf-8")

        git_run(ws, "add", ".turbo/config.json", "apps/web/.turbo/turbo-test.log")
        git_run(ws, "commit", "-m", "track turbo metadata")

        skipped_dry: list[str] = []
        dry_purged = purge_workspace_build_caches(ws, dry_run=True, skipped_tracked=skipped_dry)
        self.assertEqual(dry_purged, sorted([str(root_turbo / "cache"), str(app_turbo / "cache")]))
        self.assertEqual(sorted(skipped_dry), sorted([str(root_turbo), str(app_turbo)]))
        self.assertTrue((root_turbo / "cache" / "artifact.tar.zst").is_file())

        skipped_live: list[str] = []
        purged = purge_workspace_build_caches(ws, dry_run=False, skipped_tracked=skipped_live)
        self.assertEqual(purged, sorted([str(root_turbo / "cache"), str(app_turbo / "cache")]))
        self.assertFalse((root_turbo / "cache").exists())
        self.assertFalse((app_turbo / "cache").exists())
        self.assertTrue((root_turbo / "config.json").is_file())
        self.assertTrue((app_turbo / "turbo-test.log").is_file())

        st = git_run(ws, "status", "--short")
        self.assertNotIn("D ", st)

    def test_onboard_excludes_turbo_cache_in_git_info_exclude(self) -> None:
        ws = make_repo(self.root / "onboard-turbo-exclude")
        commit_file(ws, "README.md", "# App\n", "init")

        with patch("sys.stdout", new_callable=io.StringIO):
            rc = cmd_onboard(ws, config_dir=self.cfg_dir)
        self.assertEqual(rc, 0)

        exclude_txt = (ws / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn(".turbo/cache/", exclude_txt)
        self.assertIn("**/.turbo/cache/", exclude_txt)

    def test_refresh_verify_fail_closed_rolls_back_clean_tree_without_allow_dirty(self) -> None:
        ws = make_repo(self.root / "rollback-clean-repo")
        (ws / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("# Stale pre-onboard AGENTS\n", encoding="utf-8")
        (ws / "tests").mkdir()
        (ws / "tests" / "test_pass.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        git_run(ws, "add", ".")
        git_run(ws, "commit", "-m", "init")

        commit_file(
            ws,
            "tests/test_pass.py",
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 2)\n",
            "failing test",
        )

        out_buf = io.StringIO()
        with patch("sys.stdout", out_buf):
            rc = cmd_onboard(ws, refresh=True, verify=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc, 1)
        payload = json.loads(out_buf.getvalue())
        self.assertTrue(payload["rolled_back"])
        self.assertIn("AGENTS.md", payload["rolled_back_files"])

        self.assertEqual(git_run(ws, "status", "--short"), "")
        self.assertEqual((ws / "AGENTS.md").read_text(encoding="utf-8"), "# Stale pre-onboard AGENTS\n")
        self.assertFalse((ws / ".agyis" / "test_manifest.json").exists())

    def test_refresh_verify_with_allow_dirty_preserves_updated_files(self) -> None:
        ws = make_repo(self.root / "allow-dirty-repo")
        (ws / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("# Old AGENTS\n", encoding="utf-8")
        (ws / "tests").mkdir()
        (ws / "tests" / "test_fail.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        git_run(ws, "add", ".")
        git_run(ws, "commit", "-m", "init")

        out_buf = io.StringIO()
        with patch("sys.stdout", out_buf):
            rc = cmd_onboard(
                ws, refresh=True, verify=True, allow_dirty=True, json_output=True, config_dir=self.cfg_dir,
            )
        self.assertEqual(rc, 1)
        payload = json.loads(out_buf.getvalue())
        self.assertFalse(payload["rolled_back"])
        self.assertNotEqual((ws / "AGENTS.md").read_text(encoding="utf-8"), "# Old AGENTS\n")

    def test_scoped_runtime_path_hints_surfaced_for_nvm_corepack_and_venv(self) -> None:
        ws = make_repo(self.root / "runtime-hints-repo")
        (ws / ".nvmrc").write_text("22\n", encoding="utf-8")
        (ws / ".venv" / "bin").mkdir(parents=True)
        (ws / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
        (ws / "package.json").write_text(
            json.dumps({"name": "web", "packageManager": "pnpm@10.0.0", "scripts": {"test": "echo fail && exit 1"}}),
            encoding="utf-8",
        )
        git_run(ws, "add", ".")
        git_run(ws, "commit", "-m", "init")

        out_buf = io.StringIO()
        isolated_env = {
            "NVM_DIR": str(self.root / "missing-nvm"),
            "VIRTUAL_ENV": "",
        }
        fake_probe = {
            "binary": "/fake/bin/pnpm",
            "version": "10.6.5",
            "stderr": None,
            "fallback_used": False,
            "workspace_warning": None,
        }
        with patch.dict(os.environ, isolated_env, clear=False), \
             patch("harness.commands.onboard.shutil.which", return_value=None), \
             patch("harness.runtime.engine_checks._probe_cli_version_detail", return_value=fake_probe), \
             patch("sys.stdout", out_buf), \
             patch(
                 "harness.commands.onboard.run_onboard_verification",
                 return_value={"ran": True, "passed": False, "skipped": False, "command": "pnpm test", "exit_code": 1, "error": "node mismatch"},
             ):
            rc = cmd_onboard(ws, verify=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc, 1)
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload["engine_check"]["status"], "OK")
        hints_joined = "\n".join(payload["runtime_path_hints"])
        self.assertIn("nvm scope", hints_joined)
        self.assertIn("corepack scope", hints_joined)
        self.assertIn("venv scope", hints_joined)

    def test_runtime_path_hints_hermetic_without_corepack_or_nvm_on_host(self) -> None:
        ws = self.root / "missing-corepack-host"
        ws.mkdir()
        (ws / ".venv" / "bin").mkdir(parents=True)
        (ws / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")

        isolated_env = {
            "NVM_DIR": str(self.root / "no-such-nvm"),
            "VIRTUAL_ENV": "",
        }
        with patch.dict(os.environ, isolated_env, clear=False), \
             patch("harness.commands.onboard.shutil.which", return_value=None):
            hints_with_pm = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "OK", "package_manager": "pnpm@10.0.0"},
            )
            self.assertTrue(any("corepack scope" in h and "pnpm@10.0.0" in h for h in hints_with_pm))
            self.assertFalse(any("nvm scope" in h for h in hints_with_pm))
            self.assertTrue(any("venv scope" in h for h in hints_with_pm))

            hints_no_pm = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "ERROR", "package_manager": None},
            )
            self.assertFalse(any("corepack scope" in h for h in hints_no_pm))
            self.assertFalse(any("nvm scope" in h for h in hints_no_pm))

        with patch.dict(os.environ, {**isolated_env, "VIRTUAL_ENV": str(ws / ".venv")}, clear=False), \
             patch("harness.commands.onboard.shutil.which", return_value=None):
            hints_active = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "OK", "package_manager": None},
            )
            self.assertEqual(hints_active, [])


class TestOnboardSkillsAndCaches(_OnboardRepoBase):
    """Hermetic tests for onboarding skill selection, legacy pruning, and cache purging."""

    def test_onboard_explicit_skills_flag(self):
        """Verifies --skills provisions only explicitly requested modular skills."""
        target = self._clone_base_repo("explicit-skills-repo")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(
                target,
                skills=["git-worktree-ops", "telemetry-sync"],
                config_dir=self.isolated_cfg,
            )
        self.assertEqual(code, 0)
        skills_dir = target / ".agents" / "skills"
        self.assertTrue((skills_dir / "git-worktree-ops").exists())
        self.assertTrue((skills_dir / "telemetry-sync").exists())
        self.assertFalse((skills_dir / "agyis-stack-standards").exists())

    def test_onboard_explicit_skills_comma_string(self):
        """Verifies explicit skills as comma-separated string."""
        target = self._clone_base_repo("explicit-skills-str")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(
                target,
                skills="git-worktree-ops,telemetry-sync",
                config_dir=self.isolated_cfg,
            )
        self.assertEqual(code, 0)
        skills_dir = target / ".agents" / "skills"
        self.assertTrue((skills_dir / "git-worktree-ops").exists())
        self.assertTrue((skills_dir / "telemetry-sync").exists())

    def test_onboard_default_pruning(self):
        """Verifies legacy .agent/ directory is pruned by default without explicit --prune-legacy."""
        target = self._clone_base_repo("default-prune-repo")
        commit_file(target, ".agent/rules/rule.md", "# Old Rule\n", "add legacy")
        legacy = target / ".agent"

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, config_dir=self.isolated_cfg)
        self.assertEqual(code, 0)
        self.assertFalse(legacy.exists(), "Legacy .agent/ must be pruned by default")

    def test_onboard_no_prune_option(self):
        """Verifies --no-prune preserves legacy .agent/ directory."""
        target = self._clone_base_repo("no-prune-repo")
        commit_file(target, ".agent/rules/rule.md", "# Old Rule\n", "Add legacy .agent")
        legacy = target / ".agent"

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, no_prune=True, config_dir=self.isolated_cfg)
        self.assertEqual(code, 0)
        self.assertTrue(legacy.exists(), "Legacy .agent/ must remain when no_prune=True")

    def test_onboard_cache_purging_lifecycle(self):
        """Verifies .next/ and .turbo/ cache directories are purged while node_modules is preserved."""
        target = self._clone_base_repo("next-app")

        ro_sub = target / ".next" / "ro_sub"
        ro_sub.mkdir(parents=True)
        ro_file = ro_sub / "locked.txt"
        ro_file.write_text("// locked\n", encoding="utf-8")
        os.chmod(ro_file, 0o444)
        os.chmod(ro_sub, 0o555)

        (target / ".next" / "types").mkdir(parents=True)
        (target / ".next" / "types" / "route.d.ts").write_text("// stale\n", encoding="utf-8")
        (target / ".turbo").mkdir(parents=True)
        (target / "apps" / "web" / ".next").mkdir(parents=True)
        (target / "node_modules" / "some-pkg" / ".next").mkdir(parents=True)

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, config_dir=self.isolated_cfg)
        self.assertEqual(code, 0)

        self.assertFalse((target / ".next").exists())
        self.assertFalse((target / ".turbo").exists())
        self.assertFalse((target / "apps" / "web" / ".next").exists())
        self.assertTrue((target / "node_modules" / "some-pkg" / ".next").exists(), "node_modules must never be touched")

    def test_onboard_cache_purging_dry_run(self):
        """Verifies dry-run identifies caches to purge without deleting them from disk."""
        target = self._clone_base_repo("dry-run-cache")
        (target / ".next").mkdir()

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_onboard(target, dry_run=True, json_output=True, config_dir=self.isolated_cfg)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertIn(str(target / ".next"), data["caches_purged"])
        self.assertTrue((target / ".next").exists())

    def test_onboard_single_source_skills_enforced(self):
        """Verifies single-source skill deduplication prunes shadowing workspace skills and preserves unique skills."""
        target = self._clone_base_repo("dedup-repo")

        fake_cfg = self.ws / "fake_cfg"
        plugin_skill_dir = fake_cfg / "plugins" / "psl-agy-harness" / "skills" / "agyis-stack-standards"
        plugin_skill_dir.mkdir(parents=True)
        (plugin_skill_dir / "SKILL.md").write_text("# Plugin Skill\n", encoding="utf-8")

        custom_skill = target / ".agents" / "skills" / "custom-mesh-op"
        custom_skill.mkdir(parents=True)
        (custom_skill / "SKILL.md").write_text("# Custom Skill\n", encoding="utf-8")
        git_run(target, "add", ".")
        git_run(target, "commit", "-m", "Add custom skill")

        with patch("sys.stdout", new_callable=io.StringIO):
            code = cmd_onboard(target, lang="python", config_dir=fake_cfg)
        self.assertEqual(code, 0)

        self.assertFalse((target / ".agents" / "skills" / "agyis-stack-standards").exists())
        self.assertTrue(custom_skill.exists())

    def test_cli_onboard_flags_parsing(self):
        """Verifies CLI argument parsing for --skills, --prune-legacy, --no-prune, and --subproject."""
        target = self._clone_base_repo("cli-args-test")

        res = run_cli(
            [
                "onboard",
                str(target),
                "--skills",
                "git-worktree-ops,telemetry-sync",
                "--no-prune",
                "--dry-run",
                "--json",
                "--config-dir",
                str(self.isolated_cfg),
            ],
            main_fn=lambda argv: cli_main(argv, prog="agyis"),
        )
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout.strip())
        self.assertEqual(data["skills_provisioned"], ["git-worktree-ops", "telemetry-sync"])


if __name__ == "__main__":
    unittest.main()
