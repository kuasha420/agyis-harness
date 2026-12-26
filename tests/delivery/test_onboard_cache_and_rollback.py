# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for Track E empirical 20-repo onboard edge fixes:
1. Untracked `.turbo/cache/` purged cleanly even when `.turbo/` contains tracked files
2. `.turbo/cache/` excluded in `.git/info/exclude` during `agyis onboard`
3. Fail-closed rollback of managed files on clean `--refresh --verify` failure
   without `--allow-dirty`, while preserving files when `--allow-dirty` is set
4. Scoped runtime path hints (`nvm`, `corepack`, `.venv`) surfaced in diagnostics
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.commands.onboard import _collect_scoped_runtime_path_hints, cmd_onboard
from harness.delivery.cache import purge_workspace_build_caches


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True)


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
        ws = self.root / "turbo-tracked-repo"
        ws.mkdir()
        _init_git_repo(ws)

        root_turbo = ws / ".turbo"
        (root_turbo / "cache").mkdir(parents=True)
        (root_turbo / "config.json").write_text('{"team":"psl"}\n', encoding="utf-8")
        (root_turbo / "cache" / "artifact.tar.zst").write_text("stale\n", encoding="utf-8")

        app_turbo = ws / "apps" / "web" / ".turbo"
        (app_turbo / "cache").mkdir(parents=True)
        (app_turbo / "turbo-test.log").write_text("tracked log\n", encoding="utf-8")
        (app_turbo / "cache" / "run.json").write_text("{}\n", encoding="utf-8")

        subprocess.run(
            ["git", "add", ".turbo/config.json", "apps/web/.turbo/turbo-test.log"],
            cwd=ws,
            check=True,
        )
        subprocess.run(["git", "commit", "-m", "track turbo metadata"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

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

        st = subprocess.run(["git", "status", "--short"], cwd=ws, capture_output=True, text=True, check=True)
        self.assertNotIn("D ", st.stdout)

    def test_onboard_excludes_turbo_cache_in_git_info_exclude(self) -> None:
        ws = self.root / "onboard-turbo-exclude"
        ws.mkdir()
        _init_git_repo(ws)
        (ws / "README.md").write_text("# App\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

        with patch("sys.stdout", new_callable=io.StringIO):
            rc = cmd_onboard(ws, config_dir=self.cfg_dir)
        self.assertEqual(rc, 0)

        exclude_txt = (ws / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn(".turbo/cache/", exclude_txt)
        self.assertIn("**/.turbo/cache/", exclude_txt)

    def test_refresh_verify_fail_closed_rolls_back_clean_tree_without_allow_dirty(self) -> None:
        ws = self.root / "rollback-clean-repo"
        ws.mkdir()
        _init_git_repo(ws)
        (ws / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("# Stale pre-onboard AGENTS\n", encoding="utf-8")
        (ws / "tests").mkdir()
        (ws / "tests" / "test_pass.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

        # Introduce failing test as a committed state (clean working tree)
        (ws / "tests" / "test_pass.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 2)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "tests/test_pass.py"], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-m", "failing test"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

        out_buf = io.StringIO()
        with patch("sys.stdout", out_buf):
            rc = cmd_onboard(ws, refresh=True, verify=True, json_output=True, config_dir=self.cfg_dir)
        self.assertEqual(rc, 1)
        payload = json.loads(out_buf.getvalue())
        self.assertTrue(payload["rolled_back"])
        self.assertIn("AGENTS.md", payload["rolled_back_files"])

        # Working tree must remain completely clean (AGENTS.md restored to HEAD, no unstaged .agents/)
        st = subprocess.run(["git", "status", "--short"], cwd=ws, capture_output=True, text=True, check=True)
        self.assertEqual(st.stdout.strip(), "")
        self.assertEqual((ws / "AGENTS.md").read_text(encoding="utf-8"), "# Stale pre-onboard AGENTS\n")
        self.assertFalse((ws / ".agyis" / "test_manifest.json").exists())

    def test_refresh_verify_with_allow_dirty_preserves_updated_files(self) -> None:
        ws = self.root / "allow-dirty-repo"
        ws.mkdir()
        _init_git_repo(ws)
        (ws / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        (ws / "AGENTS.md").write_text("# Old AGENTS\n", encoding="utf-8")
        (ws / "tests").mkdir()
        (ws / "tests" / "test_fail.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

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
        ws = self.root / "runtime-hints-repo"
        ws.mkdir()
        _init_git_repo(ws)
        (ws / ".nvmrc").write_text("22\n", encoding="utf-8")
        (ws / ".venv" / "bin").mkdir(parents=True)
        (ws / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
        (ws / "package.json").write_text(
            json.dumps({"name": "web", "packageManager": "pnpm@10.0.0", "scripts": {"test": "echo fail && exit 1"}}),
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, stdout=subprocess.DEVNULL)

        out_buf = io.StringIO()
        isolated_env = {
            "NVM_DIR": str(self.root / "missing-nvm"),
            "VIRTUAL_ENV": "",
        }
        # Hermetic even when host has pnpm satisfying packageManager (status=OK) and lacks corepack/nvm.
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
            # Declared packageManager emits corepack hint even when corepack binary is absent and engine status is OK.
            hints_with_pm = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "OK", "package_manager": "pnpm@10.0.0"},
            )
            self.assertTrue(any("corepack scope" in h and "pnpm@10.0.0" in h for h in hints_with_pm))
            self.assertFalse(any("nvm scope" in h for h in hints_with_pm))
            self.assertTrue(any("venv scope" in h for h in hints_with_pm))

            # Absent packageManager emits no corepack hint; missing NVM_DIR suppresses nvm hint even on ERROR.
            hints_no_pm = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "ERROR", "package_manager": None},
            )
            self.assertFalse(any("corepack scope" in h for h in hints_no_pm))
            self.assertFalse(any("nvm scope" in h for h in hints_no_pm))

        # Active VIRTUAL_ENV suppresses venv hint.
        with patch.dict(os.environ, {**isolated_env, "VIRTUAL_ENV": str(ws / ".venv")}, clear=False), \
             patch("harness.commands.onboard.shutil.which", return_value=None):
            hints_active = _collect_scoped_runtime_path_hints(
                ws, ws, {"status": "OK", "package_manager": None},
            )
            self.assertEqual(hints_active, [])


if __name__ == "__main__":
    unittest.main()
