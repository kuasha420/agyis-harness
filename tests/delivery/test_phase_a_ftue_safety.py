# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic contract tests for Phase A FTUE safety, non-destructive surface merge,
upgrade integrity, persistent rollback history, and PYTHONPATH hygiene.
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.commands.install import cmd_install
from harness.commands.upgrade import _print_upgrade_report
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
            plugin_link.symlink_to(repo)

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


if __name__ == "__main__":
    unittest.main()
