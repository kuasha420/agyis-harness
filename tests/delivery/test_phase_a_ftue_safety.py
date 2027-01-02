# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic contract tests for Phase A FTUE safety, non-destructive surface merge,
upgrade integrity, persistent rollback history, and PYTHONPATH hygiene.
"""

from __future__ import annotations

import hashlib
import argparse
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

import pytest

from harness.commands.install import cmd_install
from harness.commands.upgrade import _print_upgrade_report
from harness.delivery import upgrade as upgrade_mod
from harness.delivery import upgrade_history, upgrade_notifier, upgrade_release, upgrade_systemd
from harness.delivery.bin_launcher import _build_launcher_content, is_agyis_launcher_file
from harness.delivery.constants import DeliveryMode, DeliveryResult, get_default_plugin_dir
from harness.delivery.installer import PluginInstaller
from harness.delivery.surface_merge import _backup_surface_file, _deep_merge_json_dicts, _make_backup_path, _write_json_file
from harness.delivery.surfaces import sync_surfaces_impl
from harness.delivery.upgrade import run_upgrade, upgrade_dev_checkout
from harness.delivery.upgrade_dev import detect_dev_symlink_checkout
from harness.delivery.upgrade_history import get_upgrade_history_path, read_upgrade_history
from harness.gui.systemd import render_watchtower_unit
from harness.utils.context import get_config_dir
from harness.utils.pythonpath import resolve_harness_root, with_harness_pythonpath
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_git_repo(repo_dir: Path, branch: str = "develop") -> None:
    subprocess.run(["git", "init", "-b", branch, str(repo_dir)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test User"], check=True, capture_output=True)
    (repo_dir / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\n', encoding="utf-8")
    (repo_dir / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], check=True, capture_output=True)


class TestSurfaceNonDestructiveMerge(unittest.TestCase):
    def test_mcp_hooks_and_agents_md_backed_up_and_merged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            surf = root / "antigravity"
            cfg.mkdir()
            surf.mkdir()

            # Pre-populate canonical with an existing entry
            canon_mcp = cfg / "mcp_config.json"
            canon_mcp.write_text(json.dumps({"mcpServers": {"canon": {"command": "canon-bin"}}}), encoding="utf-8")
            canon_hooks = cfg / "hooks.json"
            canon_hooks.write_text(json.dumps({"hooks": {"canonHook": {"cmd": "echo canon"}}}), encoding="utf-8")
            canon_agents = cfg / "AGENTS.md"
            canon_agents.write_text("# Global Agent Rules\n", encoding="utf-8")

            # Pre-populate surface with user regular files
            surf_mcp = surf / "mcp_config.json"
            surf_mcp.write_text(json.dumps({"mcpServers": {"userSrv": {"command": "my-mcp"}}}), encoding="utf-8")
            surf_hooks = surf / "hooks.json"
            surf_hooks.write_text(json.dumps({"hooks": {"userHook": {"cmd": "echo user"}}}), encoding="utf-8")
            surf_agents = surf / "AGENTS.md"
            surf_agents.write_text("Always use strict types.\n", encoding="utf-8")

            results = sync_surfaces_impl([surf], cfg, dry_run=False)
            by_item = {r["item"]: r for r in results}

            # All three items symlinked, backed up, and marked merged
            for name in ("mcp_config.json", "hooks.json", "AGENTS.md"):
                self.assertTrue((surf / name).is_symlink(), f"{name} should be symlinked")
                self.assertEqual(by_item[name]["status"], "linked")
                self.assertTrue(by_item[name].get("merged"), f"{name} should report merged=True")
                bak = Path(by_item[name]["backup"])
                self.assertTrue(bak.is_file(), f"Backup missing for {name}: {bak}")
                self.assertIn(".pre-agyis.", bak.name)

            # Canonical MCP preserves both canon and userSrv with 0600 perms
            merged_mcp = json.loads(canon_mcp.read_text(encoding="utf-8"))
            self.assertIn("canon", merged_mcp["mcpServers"])
            self.assertIn("userSrv", merged_mcp["mcpServers"])
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(canon_mcp.stat().st_mode), 0o600)
                mcp_bak = Path(by_item["mcp_config.json"]["backup"])
                self.assertEqual(stat.S_IMODE(mcp_bak.stat().st_mode), 0o600)

            # Canonical hooks preserves both
            merged_hooks = json.loads(canon_hooks.read_text(encoding="utf-8"))
            self.assertIn("canonHook", merged_hooks["hooks"])
            self.assertIn("userHook", merged_hooks["hooks"])

            # Canonical AGENTS.md contains migrated user rules once
            merged_agents = canon_agents.read_text(encoding="utf-8")
            self.assertIn("Always use strict types.", merged_agents)
            self.assertIn("Migrated from pre-existing", merged_agents)

    def test_invalid_surface_json_preserves_file_and_canonical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            surf = root / "antigravity"
            cfg.mkdir()
            surf.mkdir()

            canon_mcp = cfg / "mcp_config.json"
            original_canon = json.dumps({"mcpServers": {"keep": {"command": "ok"}}})
            canon_mcp.write_text(original_canon, encoding="utf-8")

            surf_mcp = surf / "mcp_config.json"
            surf_mcp.write_text("{not valid json", encoding="utf-8")

            results = sync_surfaces_impl([surf], cfg, dry_run=False)
            mcp_res = next(r for r in results if r["item"] == "mcp_config.json")

            self.assertEqual(mcp_res["status"], "skipped_parse_error")
            self.assertFalse(surf_mcp.is_symlink(), "Corrupt surface file must not be replaced")
            self.assertTrue(surf_mcp.is_file())
            self.assertTrue(Path(mcp_res["backup"]).is_file())
            self.assertEqual(canon_mcp.read_text(encoding="utf-8"), original_canon)

    def test_deep_merge_appends_unique_list_items_and_writes_0600_securely(self) -> None:
        canonical = {"hooks": {"PreToolUse": [{"matcher": ".*", "cmd": "a"}]}}
        existing = {
            "hooks": {
                "PreToolUse": [
                    {"matcher": ".*", "cmd": "a"},
                    {"matcher": "bash", "cmd": "b"},
                ]
            }
        }
        merged = _deep_merge_json_dicts(canonical, existing)
        self.assertEqual(
            merged["hooks"]["PreToolUse"],
            [
                {"matcher": ".*", "cmd": "a"},
                {"matcher": "bash", "cmd": "b"},
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "mcp_config.json"
            src.write_text(json.dumps({"mcpServers": {"s": {"command": "x"}}}), encoding="utf-8")
            os.chmod(src, 0o644)

            old_umask = os.umask(0o000)
            try:
                bak = _backup_surface_file(src, mode=0o600)
                out = root / "written.json"
                _write_json_file(out, {"ok": True}, mode=0o600)
            finally:
                os.umask(old_umask)

            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)

            # Mutant #1 (surface_merge.py:31): _make_backup_path returns bare ts name when free, .1 suffix on collision
            from datetime import datetime, timezone
            fixed_dt = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
            with patch("harness.delivery.surface_merge.datetime") as mock_dt:
                mock_dt.now.return_value = fixed_dt
                first_bak = _make_backup_path(src)
                self.assertEqual(first_bak.name, "mcp_config.json.pre-agyis.20261228T120000Z.bak")
                first_bak.write_text("{}", encoding="utf-8")
                second_bak = _make_backup_path(src)
                self.assertEqual(second_bak.name, "mcp_config.json.pre-agyis.20261228T120000Z.1.bak")

            # Mutant #5 (surfaces.py:282): fresh surface without pre-existing mcp_config.json reports merged != True
            fresh_cfg = root / "fresh_cfg"
            fresh_surf = root / "fresh_surf"
            fresh_cfg.mkdir()
            fresh_surf.mkdir()
            (fresh_cfg / "mcp_config.json").write_text("{}", encoding="utf-8")
            fresh_results = sync_surfaces_impl([fresh_surf], fresh_cfg, dry_run=False)
            fresh_mcp = next(r for r in fresh_results if r["item"] == "mcp_config.json")
            self.assertIsNot(fresh_mcp.get("merged"), True)


class TestInstallAndUninstallSafety(unittest.TestCase):
    def test_wheel_flag_on_packaged_wheel_falls_back_to_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_result = DeliveryResult(
                success=True,
                mode=DeliveryMode.COPY.value,
                target_dir=root / "plugin",
                source_dir=root / "site-packages",
                items_installed=["harness"],
                message="Copied ok",
            )
            args = argparse.Namespace(
                workspace=None,
                bin_dir=str(root / "bin"),
                source_dir=None,
                symlink=False,
                wheel=True,
                copy=False,
                global_install=False,
                target=str(root / "plugin"),
                all_surfaces=False,
                dry_run=False,
                rea=False,
                no_restart=True,
                json=True,
            )
            buf = io.StringIO()
            with (
                patch("harness.commands.install.is_packaged_wheel_install", return_value=True),
                patch.object(PluginInstaller, "install", return_value=fake_result) as mock_install,
                patch("sys.stdout", buf),
            ):
                rc = cmd_install(args)

            self.assertEqual(rc, 0)
            mock_install.assert_called_once()
            self.assertEqual(mock_install.call_args.kwargs["mode"], DeliveryMode.COPY)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["success"])
            self.assertIn("falling back from --wheel to --copy", payload.get("notice", ""))

    def test_install_text_output_shows_reload_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_result = DeliveryResult(
                success=True,
                mode=DeliveryMode.COPY.value,
                target_dir=root / "plugin",
                source_dir=root / "src",
                items_installed=["harness"],
                message="Installed ok",
            )
            args = argparse.Namespace(
                workspace=None,
                bin_dir=str(root / "bin"),
                source_dir=None,
                symlink=False,
                wheel=False,
                copy=True,
                global_install=False,
                target=str(root / "plugin"),
                all_surfaces=False,
                dry_run=False,
                rea=False,
                no_restart=True,
                json=False,
            )
            buf = io.StringIO()
            with (
                patch.object(PluginInstaller, "install", return_value=fake_result),
                patch("sys.stdout", buf),
            ):
                rc = cmd_install(args)
            self.assertEqual(rc, 0)
            self.assertIn("Reload Antigravity Desktop", buf.getvalue())

    def test_get_default_plugin_dir_respects_dynamic_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "fake_home"
            with patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False):
                os.environ.pop("AGYIS_PLUGINS_DIR", None)
                self.assertEqual(
                    get_default_plugin_dir(),
                    fake_home / ".gemini" / "config" / "plugins" / "agyis-harness",
                )

    def test_uninstall_only_removes_agyis_launchers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            aux_dir = root / "aux_bin"
            bin_dir.mkdir()
            aux_dir.mkdir()

            agyis_launcher = bin_dir / "agyis"
            agyis_launcher.write_text("#!/usr/bin/env python3\nfrom harness.cli import main\n", encoding="utf-8")
            unrelated_launcher = aux_dir / "agyis"
            unrelated_launcher.write_text("#!/bin/sh\necho unrelated binary\n", encoding="utf-8")

            self.assertTrue(is_agyis_launcher_file(agyis_launcher))
            self.assertFalse(is_agyis_launcher_file(unrelated_launcher))

            legacy_psl = bin_dir / "psl"
            legacy_psl.write_text("#!/usr/bin/env python3\n# agyis legacy launcher\nfrom harness.cli import main\n", encoding="utf-8")
            foreign_psl = aux_dir / "psl"
            foreign_psl.write_text("#!/bin/sh\necho libpsl\n", encoding="utf-8")

            self.assertTrue(is_agyis_launcher_file(legacy_psl))
            self.assertFalse(is_agyis_launcher_file(foreign_psl))

            installer = PluginInstaller(
                source_dir=REPO_ROOT,
                default_target_dir=root / "plugins" / "agyis-harness",
                bin_dir=bin_dir,
                aux_bin_dirs=[aux_dir],
                config_dir=root / "config",
                surfaces=[],
            )
            installer.uninstall(dry_run=False, clean_surfaces=False)
            self.assertFalse(agyis_launcher.exists(), "Agyis launcher should be removed")
            self.assertTrue(unrelated_launcher.exists(), "Unrelated launcher must NOT be removed")
            self.assertFalse(legacy_psl.exists(), "Legacy Agyis psl launcher should be removed")
            self.assertTrue(foreign_psl.exists(), "Unrelated psl binary (e.g., libpsl) must NOT be removed")


class TestUpgradeHardeningAndHistory(unittest.TestCase):
    def test_upgrade_dev_checkout_always_includes_dirty_and_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _init_git_repo(repo, branch="develop")

            res_check = upgrade_dev_checkout(repo, check=True)
            self.assertIs(res_check["dirty"], False)
            self.assertEqual(res_check["branch"], "develop")

            res_dry = upgrade_dev_checkout(repo, dry_run=True)
            self.assertIs(res_dry["dirty"], False)
            self.assertEqual(res_dry["branch"], "develop")

            res_same = upgrade_dev_checkout(repo)
            self.assertIs(res_same["dirty"], False)
            self.assertEqual(res_same["branch"], "develop")

    def test_upgrade_dev_checkout_warns_on_merged_feature_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin = root / "origin.git"
            subprocess.run(["git", "init", "--bare", "-b", "develop", str(origin)], check=True, capture_output=True)
            repo = root / "repo"
            _init_git_repo(repo, branch="develop")
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(origin)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "push", "-u", "origin", "develop"], check=True, capture_output=True)

            # Create a feature branch merged at origin/develop with no upstream
            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/old-topic"], check=True, capture_output=True)
            res = upgrade_dev_checkout(repo, check=True)
            self.assertEqual(res["branch"], "feat/old-topic")
            self.assertIn("branch_warning", res)
            self.assertEqual(res["recommended_command"], "git checkout develop && git pull")

    def test_run_upgrade_warns_when_channel_passed_on_dev_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _init_git_repo(repo, branch="develop")
            plugin_link = root / "agyis-harness"
            symlink_or_skip(self, plugin_link, repo)

            res = run_upgrade(check=True, channel="stable", plugin_dir=plugin_link)
            self.assertEqual(res["mode"], "dev_symlink")
            self.assertIn("channel_warning", res)
            self.assertIn("stable", res["channel_warning"])

            # Mutant #2 (upgrade_dev.py:39): detect_dev_symlink_checkout honors explicit plugin_dir
            self.assertEqual(detect_dev_symlink_checkout(plugin_dir=plugin_link), repo.resolve())

    def test_upgrade_report_displays_branch_and_reload_guidance(self) -> None:
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            _print_upgrade_report({
                "success": True,
                "mode": "dev_symlink",
                "status": "upgraded",
                "checkout_dir": "/tmp/fake-repo",
                "branch": "develop",
                "dirty": False,
                "message": "Updated checkout",
            })
        out = buf.getvalue()
        self.assertIn("branch=develop, dirty=False", out)
        self.assertIn("Reload Antigravity Desktop", out)

    def test_upgrade_history_uses_persistent_data_dir_with_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "xdg_data"
            state_dir = root / "tmp_state"
            data_dir.mkdir()
            state_dir.mkdir()

            with patch.dict(
                os.environ,
                {"AGYIS_DATA_DIR": str(data_dir), "AGYIS_HARNESS_STATE_DIR": str(state_dir)},
                clear=False,
            ):
                self.assertEqual(get_upgrade_history_path(), data_dir.resolve() / "upgrade_history.json")
                legacy_file = state_dir / "upgrade_history.json"
                legacy_file.write_text(json.dumps([{"action": "upgrade", "mode": "release", "from_version": "1.0.0"}]), encoding="utf-8")
                loaded = read_upgrade_history()
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded[0]["from_version"], "1.0.0")


class TestPythonpathAndContextHygiene(unittest.TestCase):
    def test_with_harness_pythonpath_is_idempotent(self) -> None:
        root = resolve_harness_root()
        env1 = with_harness_pythonpath({"PYTHONPATH": "/custom/a"})
        parts1 = env1["PYTHONPATH"].split(os.pathsep)
        self.assertEqual(parts1[0], str(root))
        self.assertIn("/custom/a", parts1)

        env2 = with_harness_pythonpath(env1)
        parts2 = env2["PYTHONPATH"].split(os.pathsep)
        self.assertEqual(parts2.count(str(root)), 1)

    def test_watchtower_unit_adds_pythonpath_only_for_python_fallback(self) -> None:
        unit_py = render_watchtower_unit(port=40624, python_bin="/usr/bin/python3")
        self.assertTrue(
            "Environment=PYTHONPATH=" in unit_py or 'Environment="PYTHONPATH=' in unit_py,
            unit_py,
        )

        unit_bin = render_watchtower_unit(port=40624, agyis_bin="/usr/local/bin/agyis")
        self.assertNotIn("Environment=PYTHONPATH=", unit_bin)
        self.assertNotIn('Environment="PYTHONPATH=', unit_bin)

    def test_bin_launcher_sets_pythonpath_env(self) -> None:
        content = _build_launcher_content("/opt/plugin", "/opt/source")
        self.assertIn("os.environ['PYTHONPATH']", content)

    def test_hooks_json_commands_prefix_pythonpath(self) -> None:
        hooks_path = REPO_ROOT / "harness" / "hooks" / "hooks.json"
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        cmds: list[str] = []
        for group in data.values():
            for entries in group.values():
                for entry in entries:
                    if isinstance(entry, dict) and "command" in entry:
                        cmds.append(entry["command"])
                    for hook in entry.get("hooks", []):
                        if isinstance(hook, dict) and "command" in hook:
                            cmds.append(hook["command"])
        self.assertGreaterEqual(len(cmds), 5)
        for cmd in cmds:
            self.assertTrue(
                cmd.startswith('PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" '),
                f"Expected PYTHONPATH prefix on hook command, got: {cmd}",
            )

    def test_agyis_gemini_config_dir_takes_precedence_over_agyis_config_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gemini_dir = Path(tmp) / "gemini_cfg"
            legacy_dir = Path(tmp) / "legacy_cfg"
            with patch.dict(
                os.environ,
                {"AGYIS_GEMINI_CONFIG_DIR": str(gemini_dir), "AGYIS_CONFIG_DIR": str(legacy_dir)},
                clear=False,
            ):
                self.assertEqual(get_config_dir(), gemini_dir.resolve())

            with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(legacy_dir)}, clear=False):
                os.environ.pop("AGYIS_GEMINI_CONFIG_DIR", None)
                self.assertEqual(get_config_dir(), legacy_dir.resolve())

            # Mutant #4 (installer.py:76): PluginInstaller respects AGYIS_GEMINI_CONFIG_DIR or AGYIS_CONFIG_DIR individually
            with patch.dict(os.environ, {"AGYIS_GEMINI_CONFIG_DIR": str(gemini_dir)}, clear=False):
                os.environ.pop("AGYIS_CONFIG_DIR", None)
                inst_gemini = PluginInstaller(source_dir=REPO_ROOT)
                self.assertEqual(inst_gemini.config_dir, gemini_dir.resolve())
                self.assertTrue(inst_gemini._config_dir_explicit)

            with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(legacy_dir)}, clear=False):
                os.environ.pop("AGYIS_GEMINI_CONFIG_DIR", None)
                inst_legacy = PluginInstaller(source_dir=REPO_ROOT)
                self.assertEqual(inst_legacy.config_dir, legacy_dir.resolve())
                self.assertTrue(inst_legacy._config_dir_explicit)


def _run_git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


class TestUpgradeDeliveryAndSystemdFixes(unittest.TestCase):
    """Hermetic regression suite for delivery, upgrade, installer, and systemd fixes."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.home = self.root / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_dir = self.root / "gemini" / "config"
        (self.cfg_dir / "plugins").mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "USERPROFILE": str(self.home),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_PLUGINS_DIR": str(self.cfg_dir / "plugins" / "agyis-harness"),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_NO_UPDATE_CHECK": "",
                "UV_TOOL_BIN_DIR": "",
                "XDG_BIN_HOME": "",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmpdir.cleanup()

    def test_p1_ci_1_prefers_uv_tool_bin_over_stale_path(self) -> None:
        stale_dir = self.root / "stale_bin"
        stale_dir.mkdir()
        stale_agyis = stale_dir / "agyis"
        stale_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        stale_agyis.chmod(0o755)

        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        fresh_agyis = local_bin / "agyis"
        fresh_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        fresh_agyis.chmod(0o755)

        with patch("shutil.which", return_value=str(stale_agyis)):
            self.assertEqual(upgrade_mod._resolve_agyis_binary(), str(fresh_agyis))
            svc = upgrade_systemd.generate_upgrade_service()
            from harness.utils.systemd import quote_systemd_token

            self.assertIn(f"ExecStart={quote_systemd_token(str(fresh_agyis))} upgrade --auto --plugins", svc)

        custom_uv_bin = self.root / "custom_uv_bin"
        custom_uv_bin.mkdir()
        uv_agyis = custom_uv_bin / "agyis"
        uv_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        uv_agyis.chmod(0o755)
        with patch.dict(os.environ, {"UV_TOOL_BIN_DIR": str(custom_uv_bin)}, clear=False), \
             patch("shutil.which", return_value=str(stale_agyis)):
            self.assertEqual(upgrade_mod._resolve_agyis_binary(), str(uv_agyis))

    def _init_dev_repo_with_bare(self, name: str = "dev") -> tuple[Path, Path, Path]:
        bare = self.root / f"{name}_bare.git"
        checkout = self.root / f"{name}_checkout"
        subprocess.run(["git", "init", "--bare", "-b", "develop", str(bare)], capture_output=True, check=True)
        subprocess.run(["git", "clone", str(bare), str(checkout)], capture_output=True, check=True)
        (checkout / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        _run_git(checkout, "add", "pyproject.toml")
        _run_git(checkout, "commit", "-m", "c1")
        _run_git(checkout, "push", "-u", "origin", "develop")
        plugin_link = self.cfg_dir / "plugins" / "agyis-harness"
        if plugin_link.exists() or plugin_link.is_symlink():
            plugin_link.unlink()
        symlink_or_skip(self, plugin_link, checkout)
        return bare, checkout, plugin_link

    def test_p1_ci_2_up_to_date_noop_and_cache_preservation(self) -> None:
        _, checkout, plugin_link = self._init_dev_repo_with_bare("noop")
        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            installed_version="2.0.0",
            latest_version="9.9.9",
            channel="stable",
            update_available=True,
            tag="v9.9.9",
        )

        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart") as mock_sync:
            res = upgrade_mod.run_upgrade(plugin_dir=plugin_link, state_dir=self.state_dir, no_restart=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["status"], "up_to_date")
        self.assertEqual(res["from_ref"], res["to_ref"])
        mock_sync.assert_not_called()
        self.assertEqual(upgrade_history.read_upgrade_history(state_dir=self.state_dir), [])
        cached = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertEqual(cached["latest_version"], "9.9.9")
        self.assertTrue(cached["update_available"])

    def test_p1_ci_2_branch_restore_and_no_rollback_loop(self) -> None:
        bare, checkout, plugin_link = self._init_dev_repo_with_bare("rb")
        ref1 = _run_git(checkout, "rev-parse", "HEAD")

        pusher = self.root / "pusher"
        subprocess.run(["git", "clone", str(bare), str(pusher)], capture_output=True, check=True)
        (pusher / "CHANGELOG.md").write_text("v2\n", encoding="utf-8")
        _run_git(pusher, "add", "CHANGELOG.md")
        _run_git(pusher, "commit", "-m", "c2")
        _run_git(pusher, "push", "origin", "develop")

        fake_deliv = MagicMock(success=True, surfaces_synced=[])
        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart", return_value=(fake_deliv, {"exit_code": 0})):
            up_res = upgrade_mod.run_upgrade(plugin_dir=plugin_link, state_dir=self.state_dir, no_restart=True)
        self.assertEqual(up_res["status"], "upgraded")
        self.assertEqual(up_res["branch"], "develop")
        ref2 = _run_git(checkout, "rev-parse", "HEAD")
        self.assertNotEqual(ref1, ref2)

        with patch("harness.delivery.upgrade._sync_dev_checkout_and_restart", return_value=(fake_deliv, {"exit_code": 0})):
            rb_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir, no_restart=True)
        self.assertTrue(rb_res["success"])
        self.assertEqual(rb_res["status"], "rolled_back")
        self.assertEqual(rb_res["branch"], "develop")
        self.assertEqual(_run_git(checkout, "rev-parse", "HEAD"), ref1)
        self.assertEqual(_run_git(checkout, "symbolic-ref", "--short", "HEAD"), "develop")

        self.assertIsNone(upgrade_history.get_latest_rollback_target(state_dir=self.state_dir))
        rb_again = upgrade_mod.rollback_upgrade(state_dir=self.state_dir, no_restart=True)
        self.assertFalse(rb_again["success"])
        self.assertEqual(rb_again["status"], "no_rollback_target")

    def test_p1_ci_2_fail_closed_on_nonzero_git_status(self) -> None:
        _, checkout, _ = self._init_dev_repo_with_bare("failclosed")
        err_proc = subprocess.CompletedProcess(["git", "status", "--porcelain"], 128, stdout="", stderr="fatal: bad index")
        with patch("subprocess.run", return_value=err_proc):
            up_res = upgrade_mod.upgrade_dev_checkout(checkout)
        self.assertFalse(up_res["success"])
        self.assertEqual(up_res["status"], "error")

        upgrade_history.record_upgrade_event(
            {
                "action": "upgrade",
                "mode": "dev_symlink",
                "checkout_dir": str(checkout),
                "from_ref": "a" * 40,
                "to_ref": "b" * 40,
            },
            state_dir=self.state_dir,
        )
        with patch("harness.delivery.upgrade_history._git_head_sha", return_value="b" * 40), \
             patch("subprocess.run", return_value=err_proc):
            rb_res = upgrade_mod.rollback_upgrade(state_dir=self.state_dir)
        self.assertFalse(rb_res["success"])
        self.assertEqual(rb_res["status"], "error")

    def test_p1_ci_4_transient_error_preserves_cache_and_uses_short_backoff(self) -> None:
        self.assertGreaterEqual(upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS, 900)
        self.assertLessEqual(upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS, 3600)

        upgrade_notifier.write_update_check_cache(
            state_dir=self.state_dir,
            checked_at=time.time() - 90000,
            installed_version=upgrade_mod.__version__,
            latest_version="9.9.9",
            channel="stable",
            update_available=True,
            tag="v9.9.9",
        )
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("dns timeout")):
            notice = upgrade_notifier.check_for_update_cached(
                state_dir=self.state_dir, allow_network=True, force=False
            )
        self.assertIsNotNone(notice)
        self.assertEqual(notice["latest_version"], "9.9.9")
        self.assertTrue(notice["update_available"])

        raw = json.loads((self.state_dir / "update_check.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["latest_version"], "9.9.9")
        self.assertEqual(raw["tag"], "v9.9.9")
        self.assertTrue(raw["update_available"])
        self.assertIn("dns timeout", raw["error"])

        with patch("urllib.request.urlopen", side_effect=AssertionError("backoff should skip network")):
            cached = upgrade_notifier.check_for_update_cached(state_dir=self.state_dir, allow_network=True)
        self.assertIsNotNone(cached)

        raw["checked_at"] = time.time() - (upgrade_notifier.ERROR_BACKOFF_TTL_SECONDS + 30)
        (self.state_dir / "update_check.json").write_text(json.dumps(raw), encoding="utf-8")
        releases = [{"tag_name": "v10.0.0", "prerelease": False, "draft": False}]
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False
        fake_resp.read.return_value = json.dumps(releases).encode("utf-8")
        with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
            refreshed = upgrade_notifier.check_for_update_cached(state_dir=self.state_dir, allow_network=True)
        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(refreshed["latest_version"], "10.0.0")

    def test_p2_ci_1_systemd_broken_symlinks_and_return_codes(self) -> None:
        sdir = self.root / "systemd" / "user"
        sdir.mkdir(parents=True)
        timer = sdir / upgrade_systemd.TIMER_NAME
        service = sdir / upgrade_systemd.SERVICE_NAME
        symlink_or_skip(self, timer, self.root / "missing.timer")
        symlink_or_skip(self, service, self.root / "missing.service")

        with patch("shutil.which", return_value="/usr/bin/systemctl"):
            with patch("sys.stdout", new_callable=io.StringIO) as out_st:
                rc_st = upgrade_systemd.manage_upgrade_service("status", systemd_dir=sdir, json_output=True)
            self.assertEqual(rc_st, 1)
            self.assertEqual(json.loads(out_st.getvalue())["status"], "broken_symlink")

            with patch("sys.stdout", new_callable=io.StringIO):
                rc_start = upgrade_systemd.manage_upgrade_service("start", systemd_dir=sdir, json_output=True)
            self.assertEqual(rc_start, 1)

            def fail_reload(cmd, *args, **kwargs):
                if "daemon-reload" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Failed to connect to bus")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with patch("subprocess.run", side_effect=fail_reload), \
                 patch("sys.stderr", new_callable=io.StringIO):
                rc_fail = upgrade_systemd.manage_upgrade_service("uninstall", systemd_dir=sdir, json_output=False)
            self.assertEqual(rc_fail, 1)
            self.assertFalse(timer.is_symlink())
            self.assertFalse(service.is_symlink())

            with patch("subprocess.run", return_value=subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="")), \
                 patch("sys.stderr", new_callable=io.StringIO) as err_buf:
                rc_empty = upgrade_systemd.manage_upgrade_service("uninstall", systemd_dir=sdir, json_output=False)
            self.assertEqual(rc_empty, 1)
            self.assertIn("exit 1", err_buf.getvalue())

    def test_p2_ci_6_explicit_warning_logging_on_delivery_and_installer_errors(self) -> None:
        fake_agyis = self.root / "agyis_bin"
        fake_agyis.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_agyis.chmod(0o755)

        with patch("subprocess.run", return_value=subprocess.CompletedProcess([str(fake_agyis)], 0, stdout="{bad json", stderr="")), \
             patch("harness.runtime.doctor.run_doctor", return_value={"summary": {"ok": 1, "missing": 0, "outdated": 0}}):
            with self.assertLogs("harness.delivery.upgrade", level="WARNING") as logs_doc:
                doc = upgrade_mod._run_post_upgrade_doctor(str(fake_agyis))
            self.assertEqual(doc["exit_code"], 0)
            self.assertTrue(any("doctor --json" in m for m in logs_doc.output))

        with patch("harness.delivery.upgrade.record_upgrade_event", side_effect=OSError("disk full")):
            with self.assertLogs("harness.delivery.upgrade", level="WARNING") as logs_hist:
                upgrade_mod._record_upgrade_history_from_result(
                    {"status": "upgraded", "success": True, "mode": "release"}, state_dir=self.state_dir
                )
            self.assertTrue(any("disk full" in m for m in logs_hist.output))

        installer = PluginInstaller(source_dir=self.root, config_dir=self.cfg_dir)
        (self.cfg_dir / "config.json").write_text("{bad json", encoding="utf-8")
        with self.assertLogs("harness.delivery.installer", level="WARNING") as logs_en:
            installer._enable_in_config()
        self.assertTrue(any("Failed to enable plugin" in m for m in logs_en.output))

        with self.assertLogs("harness.delivery.installer", level="WARNING") as logs_rm:
            installer._remove_from_config()
        self.assertTrue(any("Failed to remove plugin" in m for m in logs_rm.output))

        with (
            patch("harness.delivery.upgrade_systemd.shutil.which", return_value=None),
            patch("harness.utils.launchd.is_launchd_available", return_value=True),
            patch("harness.utils.launchd_services.manage_upgrade_launchd_service", return_value=0) as mock_ld,
        ):
            self.assertEqual(upgrade_systemd.manage_upgrade_service("status", systemd_dir=None), 0)
            mock_ld.assert_called_once()
            mock_ld.reset_mock()
            with patch("sys.stderr", new_callable=io.StringIO):
                rc_custom = upgrade_systemd.manage_upgrade_service("status", systemd_dir=self.root / "sd")
            self.assertNotEqual(rc_custom, 0)
            mock_ld.assert_not_called()

    def test_p2_ci_8_https_url_guard_and_release_yml_prerelease_regex(self) -> None:
        bad_sums = {
            "tag_name": "v2.0.1",
            "assets": [
                {"name": "agyis_harness-2.0.1-py3-none-any.whl", "browser_download_url": "https://example.test/a.whl"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "http://example.test/SHA256SUMS.txt"},
            ],
        }
        with patch("urllib.request.urlopen", side_effect=AssertionError("must not fetch non-HTTPS")):
            with self.assertRaises(RuntimeError) as ctx1:
                upgrade_release.download_and_verify_wheel(bad_sums, self.root)
        self.assertIn("non-HTTPS", str(ctx1.exception))

        bad_whl = {
            "tag_name": "v2.0.1",
            "assets": [
                {"name": "agyis_harness-2.0.1-py3-none-any.whl", "browser_download_url": "file:///tmp/evil.whl"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.test/SHA256SUMS.txt"},
            ],
        }
        fake_sums = hashlib.sha256(b"x").hexdigest() + "  agyis_harness-2.0.1-py3-none-any.whl\n"
        with patch("harness.delivery.upgrade_release._github_get_bytes", return_value=fake_sums.encode("utf-8")):
            with self.assertRaises(RuntimeError) as ctx2:
                upgrade_release.download_and_verify_wheel(bad_whl, self.root)
        self.assertIn("non-HTTPS", str(ctx2.exception))

        wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        m = re.search(r'\[\[ "\$TAG" =~ (\^[^\s]+) \]\]', wf_text)
        self.assertIsNotNone(m, "Anchored prerelease regex missing from release.yml")
        pattern = re.compile(m.group(1))
        self.assertIsNone(pattern.match("v2.0.1"))
        self.assertIsNone(pattern.match("v2.0.1+src1"))
        self.assertIsNone(pattern.match("v2.0.1+devbuild"))
        for pre_tag in ("v2.0.1-rc0", "v2.0.1rc1", "v2.0.1-alpha.1", "v2.0.1-beta2", "v2.0.1-dev0"):
            self.assertIsNotNone(pattern.match(pre_tag), f"Expected prerelease match for {pre_tag}")


if __name__ == "__main__":
    unittest.main()
