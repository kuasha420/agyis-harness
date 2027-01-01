#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit and integration tests for PSL Harness Delivery & Plugin Installer (ADR-030).

Validates:
- DeliveryMode.SYMLINK and DeliveryMode.COPY installations
- File packaging filters (ADR-014 Product vs. Project Bifurcation)
- Path safety guards against deleting REPO_ROOT
- Dry-run modes and idempotent re-installations
- Safe uninstallation without collateral damage
- CoexistenceEngine 3-layer resource precedence (Layer 3 > Layer 2 > Layer 1)
- Zero Git Pollution verification
- CLI subcommands `psl install` and `psl uninstall`
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

import pytest
import argparse
from harness.cli import main
from harness.commands.init import cmd_init
from harness.delivery.surfaces import sync_surfaces_impl
from harness.delivery.upgrade import parse_semver_version
from harness.delivery import (
    DISTRIBUTABLE_ITEMS,
    GIT_EXCLUDE_PATTERNS,
    REPO_ROOT,
    SYNC_SURFACE_ITEMS,
    CoexistenceEngine,
    DeliveryMode,
    DeliveryResult,
    PluginInstaller,
    configure_git_exclude,
    enforce_single_source_skills,
    find_workspace_root,
    install_workspace,
    sync_surfaces,
    adapt_spdx_license,
    detect_repository_license,
    extract_command_descriptions,
)
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.integration


class TestPluginDelivery(unittest.TestCase):
    """Test suite for core PluginInstaller and CoexistenceEngine."""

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

    def test_symlink_installation_and_validation(self) -> None:
        """Symlink installation creates valid link to source and passes is_installed."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )

        result = installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(result.success)
        self.assertEqual(result.mode, "symlink")
        self.assertTrue(self.target_dir.is_symlink())
        self.assertEqual(self.target_dir.resolve(), REPO_ROOT.resolve())
        for item in ("plugin.json", "assets", "harness", "matrix.json", "hooks.json", "skills", "rules"):
            self.assertIn(item, result.items_installed)
        self.assertNotIn("agents", result.items_installed)
        self.assertTrue((self.target_dir / "assets" / "logo.svg").is_file())
        self.assertTrue((self.target_dir / "harness" / "gui" / "assets" / "hud.js").is_file())
        self.assertTrue((self.target_dir / "skills" / "cockpit-director" / "SKILL.md").is_file())
        self.assertFalse((self.target_dir / "agents").exists())

        # Validation
        self.assertTrue(installer.is_installed(self.target_dir))
        info = installer.get_install_info(self.target_dir)
        self.assertTrue(info["installed"])
        self.assertEqual(info["mode"], "symlink")
        self.assertIn("plugin.json", info["items"])

    def test_copy_installation_and_file_integrity(self) -> None:
        """Copy installation packages distributable files and passes integrity checks."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )

        result = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(result.success)
        self.assertEqual(result.mode, "copy")
        self.assertFalse(self.target_dir.is_symlink())
        self.assertTrue(self.target_dir.is_dir())
        self.assertIn("assets", DISTRIBUTABLE_ITEMS)
        self.assertIn("assets", result.items_installed)

        # Distributables present
        self.assertTrue((self.target_dir / "plugin.json").is_file())
        self.assertTrue((self.target_dir / "assets" / "logo.svg").is_file())
        self.assertTrue((self.target_dir / "harness").is_dir())
        self.assertTrue((self.target_dir / "harness" / "gui" / "assets" / "hud.js").is_file())
        self.assertTrue((self.target_dir / "matrix.json").is_file())
        self.assertTrue((self.target_dir / "hooks.json").is_file())
        self.assertTrue((self.target_dir / "skills" / "cockpit-director" / "SKILL.md").is_file())
        self.assertFalse((self.target_dir / "agents").exists())
        self.assertTrue((self.target_dir / "rules" / "AGENTS.md").is_file())

        import tomllib
        from harness import __version__

        pyproject_version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        plugin_version = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]

        self.assertTrue(installer.is_installed(self.target_dir))
        info = installer.get_install_info(self.target_dir)
        self.assertTrue(info["installed"])
        self.assertEqual(info["mode"], "copy")
        self.assertEqual(info["version"], __version__)
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+(?:-(?:rc|dev)\d+)?$")
        self.assertEqual(__version__, pyproject_version)
        self.assertEqual(__version__, plugin_version)

    def test_wheel_extracted_source_fallback_and_full_assets(self) -> None:
        """PluginInstaller resolves assets/plugin.json from harness/ fallback and delivers full assets in wheel mode."""
        import zipfile

        # 1. Wheel-extracted site-packages layout (only harness/ exists at source_dir root)
        wheel_site = self.isolated_base / "wheel_site"
        for rel in (
            "harness/__init__.py",
            "harness/plugin.json",
            "harness/assets/logo.svg",
            "harness/gui/assets/hud.js",
            "harness/hooks/hooks.json",
            "harness/runtime/matrix.json",
            "harness/subagents/roles.py",
            "harness/skills/cockpit-director/SKILL.md",
            "harness/rules/GLOBAL_AGENTS.md",
        ):
            dst = wheel_site / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if rel == "harness/plugin.json":
                dst.write_text((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"), encoding="utf-8")
            elif rel == "harness/assets/logo.svg":
                dst.write_text((REPO_ROOT / "assets" / "logo.svg").read_text(encoding="utf-8"), encoding="utf-8")
            else:
                dst.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")

        copy_target = self.isolated_base / "copy_from_wheel_site"
        (copy_target / "agents").mkdir(parents=True)
        (copy_target / "agents" / "agyis_builder.md").write_text("# stale", encoding="utf-8")
        fallback_installer = PluginInstaller(
            source_dir=wheel_site,
            default_target_dir=copy_target,
            bin_dir=self.bin_dir,
        )
        res_copy = fallback_installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(res_copy.success)
        self.assertIn("assets", res_copy.items_installed)
        self.assertIn("plugin.json", res_copy.items_installed)
        self.assertTrue((copy_target / "assets" / "logo.svg").is_file())
        self.assertTrue((copy_target / "plugin.json").is_file())
        self.assertTrue((copy_target / "harness" / "gui" / "assets" / "hud.js").is_file())
        self.assertTrue((copy_target / "hooks.json").is_file())
        self.assertTrue((copy_target / "matrix.json").is_file())
        self.assertFalse((copy_target / "agents").exists())
        self.assertTrue((copy_target / "skills" / "cockpit-director" / "SKILL.md").is_file())
        self.assertTrue((copy_target / "rules" / "AGENTS.md").is_file())
        self.assertIn(
            "Empirical Verification & Clean-Room Testing",
            (copy_target / "rules" / "AGENTS.md").read_text(encoding="utf-8"),
        )

        # 2. DeliveryMode.WHEEL from REPO_ROOT delivers full assets and prunes stale custom .md agents
        fake_wheel = self.isolated_base / "agyis_harness-1.0.0rc9-py3-none-any.whl"
        with zipfile.ZipFile(fake_wheel, "w") as zf:
            zf.writestr("harness/__init__.py", (REPO_ROOT / "harness" / "__init__.py").read_text(encoding="utf-8"))
            zf.writestr(
                "harness/gui/assets/hud.js",
                (REPO_ROOT / "harness" / "gui" / "assets" / "hud.js").read_text(encoding="utf-8"),
            )
            zf.writestr("harness/plugin.json", (REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
            zf.writestr("harness/assets/logo.svg", (REPO_ROOT / "assets" / "logo.svg").read_text(encoding="utf-8"))
            zf.writestr("agyis_harness-1.0.0rc9.dist-info/METADATA", "Name: agyis-harness\n")

        wheel_target = self.isolated_base / "wheel_target"
        (wheel_target / "agents").mkdir(parents=True)
        (wheel_target / "agents" / "agyis_builder.md").write_text("# stale", encoding="utf-8")
        wheel_installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=wheel_target,
            bin_dir=self.bin_dir,
        )
        with patch.object(wheel_installer, "_build_frozen_wheel", return_value=fake_wheel):
            res_wheel = wheel_installer.install(mode=DeliveryMode.WHEEL)
        self.assertTrue(res_wheel.success)
        self.assertIn("assets", res_wheel.items_installed)
        self.assertTrue((wheel_target / "assets" / "logo.svg").is_file())
        self.assertTrue((wheel_target / "plugin.json").is_file())
        self.assertTrue((wheel_target / "harness" / "gui" / "assets" / "hud.js").is_file())
        self.assertTrue((wheel_target / "harness" / "plugin.json").is_file())
        self.assertTrue((wheel_target / "harness" / "assets" / "logo.svg").is_file())
        self.assertTrue((wheel_target / "hooks.json").is_file())
        self.assertTrue((wheel_target / "matrix.json").is_file())
        self.assertFalse((wheel_target / "agents").exists())
        self.assertTrue((wheel_target / "skills" / "cockpit-director" / "SKILL.md").is_file())
        self.assertTrue((wheel_target / "rules" / "AGENTS.md").is_file())
        self.assertFalse((wheel_target / "rules" / "GLOBAL_AGENTS.md").exists())

    def test_dry_run_mode(self) -> None:
        """Dry-run mode does not mutate disk for install or uninstall."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )

        # 1. Install dry-run
        res_inst = installer.install(mode=DeliveryMode.COPY, dry_run=True)
        self.assertTrue(res_inst.success)
        self.assertFalse(self.target_dir.exists())
        self.assertFalse(installer.is_installed(self.target_dir))

        # 2. Actual install
        installer.install(mode=DeliveryMode.COPY, dry_run=False)
        self.assertTrue(self.target_dir.exists())

        # 3. Uninstall dry-run
        res_un = installer.uninstall(dry_run=True)
        self.assertTrue(res_un.success)
        self.assertTrue(self.target_dir.exists())

    def test_idempotent_reinstallation(self) -> None:
        """Repeated install calls overwrite cleanly and succeed idempotently."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )

        # Symlink then symlink
        r1 = installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(r1.success)
        r2 = installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(r2.success)
        self.assertTrue(self.target_dir.is_symlink())

        # Copy over symlink
        r3 = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(r3.success)
        self.assertFalse(self.target_dir.is_symlink())
        self.assertTrue(self.target_dir.is_dir())

        # Copy over copy
        r4 = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(r4.success)
        self.assertTrue(installer.is_installed(self.target_dir))

    def test_uninstall_symlink_and_copy(self) -> None:
        """Uninstall cleans destination without collateral damage to source repo."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )

        # 1. Symlink uninstall
        installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(self.target_dir.is_symlink())
        res_un_sym = installer.uninstall()
        self.assertTrue(res_un_sym.success)
        self.assertFalse(self.target_dir.exists())
        self.assertTrue(REPO_ROOT.exists(), "Source REPO_ROOT must never be touched")

        # 2. Copy uninstall
        installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(self.target_dir.is_dir())
        res_un_copy = installer.uninstall()
        self.assertTrue(res_un_copy.success)
        self.assertFalse(self.target_dir.exists())
        self.assertTrue(REPO_ROOT.exists(), "Source REPO_ROOT must never be touched")

    def test_path_safety_guard_rejects_repo_root_or_parent(self) -> None:
        """Targeting REPO_ROOT or an ancestor raises ValueError to prevent deletion."""
        # 1. Target equals source root
        with self.assertRaises(ValueError):
            PluginInstaller(source_dir=REPO_ROOT, default_target_dir=REPO_ROOT)

        # 2. Target contains source root (parent directory)
        with self.assertRaises(ValueError):
            PluginInstaller(source_dir=REPO_ROOT, default_target_dir=REPO_ROOT.parent)

        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        with self.assertRaises(ValueError):
            installer.install(target_dir=REPO_ROOT)

        with self.assertRaises(ValueError):
            installer.uninstall(target_dir=REPO_ROOT)

        # build_frozen_wheel falls back to pip wheel on pyenv shim error, skips fallback on uv success
        import subprocess
        from harness.delivery.copy_install import build_frozen_wheel

        with tempfile.TemporaryDirectory() as td:
            src_d = Path(td) / "src"
            out_d = Path(td) / "out"
            src_d.mkdir()
            out_d.mkdir()
            (src_d / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
            (out_d / "demo-1.0.0-py3-none-any.whl").write_bytes(b"whl")
            with (
                patch("harness.delivery.copy_install.find_uv_binary", return_value="/fake/uv"),
                patch(
                    "harness.delivery.copy_install.subprocess.run",
                    side_effect=[
                        subprocess.CompletedProcess([], 1, stdout="", stderr="pyenv: uv: command not found"),
                        subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                    ],
                ) as mock_sub,
            ):
                build_frozen_wheel(src_d, out_d)
                self.assertEqual(mock_sub.call_count, 2)
                self.assertEqual(mock_sub.call_args_list[1].args[0][1:3], ["-m", "pip"])

            with (
                patch("harness.delivery.copy_install.find_uv_binary", return_value="/fake/uv"),
                patch(
                    "harness.delivery.copy_install.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""),
                ) as mock_sub_ok,
            ):
                build_frozen_wheel(src_d, out_d)
                self.assertEqual(mock_sub_ok.call_count, 1)

    def test_product_vs_project_exclusions(self) -> None:
        """Project files (pipeline/, tests/, data/, docs/) are strictly excluded from package."""
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        installer.install(mode=DeliveryMode.COPY)

        # Excluded directories must NOT exist in copied package
        for excluded in ("pipeline", "tests", "data", "docs", "scratch", ".git"):
            self.assertFalse(
                (self.target_dir / excluded).exists(),
                f"Project artifact '{excluded}' should NOT be packaged into plugin",
            )

        # Pycache files must be pruned
        pyc_matches = list((self.target_dir / "harness").rglob("*.pyc"))
        self.assertEqual(len(pyc_matches), 0, "No .pyc files should be copied into package")

    def test_coexistence_precedence_hierarchy(self) -> None:
        """Resource resolution adheres strictly to Layer 3 (Workspace) > Layer 2 (User) > Layer 1 (Plugin)."""
        ws_dir = self.isolated_base / "workspace"
        user_dir = self.isolated_base / "user"
        plugin_dir = self.isolated_base / "plugin"

        ws_dir.mkdir(parents=True)
        user_dir.mkdir(parents=True)
        plugin_dir.mkdir(parents=True)

        engine = CoexistenceEngine(
            workspace_root=ws_dir,
            user_dir=user_dir,
            plugin_dir=plugin_dir,
        )

        # 1. Only in Layer 1 (Plugin)
        p_agent = plugin_dir / "harness" / "agents" / "specialist.md"
        p_agent.parent.mkdir(parents=True, exist_ok=True)
        p_agent.write_text("layer 1", encoding="utf-8")

        res1 = engine.resolve_resource("agent", "specialist")
        self.assertTrue(res1["found"])
        self.assertEqual(res1["layer"], 1)
        self.assertEqual(res1["layer_name"], "plugin")
        self.assertEqual(res1["path"], p_agent)

        # 2. Override in Layer 2 (User)
        u_agent = user_dir / "agents" / "specialist.md"
        u_agent.parent.mkdir(parents=True, exist_ok=True)
        u_agent.write_text("layer 2", encoding="utf-8")

        res2 = engine.resolve_resource("agent", "specialist")
        self.assertTrue(res2["found"])
        self.assertEqual(res2["layer"], 2)
        self.assertEqual(res2["layer_name"], "user")
        self.assertEqual(res2["path"], u_agent)

        # 3. Override in Layer 3 (Workspace)
        w_agent = ws_dir / ".agents" / "agents" / "specialist.md"
        w_agent.parent.mkdir(parents=True, exist_ok=True)
        w_agent.write_text("layer 3", encoding="utf-8")

        res3 = engine.resolve_resource("agent", "specialist")
        self.assertTrue(res3["found"])
        self.assertEqual(res3["layer"], 3)
        self.assertEqual(res3["layer_name"], "workspace")
        self.assertEqual(res3["path"], w_agent)

        # 4. Non-existent resource
        res4 = engine.resolve_resource("agent", "non_existent")
        self.assertFalse(res4["found"])
        self.assertIsNone(res4["layer"])

    def test_zero_git_pollution_verification(self) -> None:
        """verify_zero_git_pollution catches runtime debris and passes clean workspaces."""
        ws_dir = self.isolated_base / "pollute_test"
        ws_dir.mkdir()

        engine = CoexistenceEngine(workspace_root=ws_dir)

        # Clean workspace
        self.assertEqual(engine.verify_zero_git_pollution(ws_dir), [])

        # Polluted workspace with forbidden debris
        (ws_dir / "telemetry.db").touch()
        (ws_dir / "verification_state_test.json").touch()
        (ws_dir / "debris.pyc").touch()

        pollution = engine.verify_zero_git_pollution(ws_dir)
        self.assertIn("telemetry.db", pollution)
        self.assertIn("verification_state_test.json", pollution)
        self.assertIn("debris.pyc", pollution)

    def test_cli_install_and_uninstall_commands(self) -> None:
        """CLI `psl install` and `psl uninstall` work cleanly with JSON and flags."""
        # 1. CLI dry-run install
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["install", "--target", str(self.target_dir), "--dry-run", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertEqual(data["mode"], "symlink")
            self.assertFalse(self.target_dir.exists())

        # 1b. CLI --global flag works cleanly
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["install", "--global", "--target", str(self.target_dir), "--dry-run", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])

        # 2. CLI copy install
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["install", "--target", str(self.target_dir), "--copy", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertEqual(data["mode"], "copy")
            self.assertTrue(self.target_dir.is_dir())

        # 3. CLI uninstall
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["uninstall", "--target", str(self.target_dir), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertTrue(data["success"])
            self.assertFalse(self.target_dir.exists())

    def test_install_creates_global_bin(self) -> None:
        """Plugin installation creates executable agyis launcher in bin_dir (no psl shim), removed on uninstall."""
        import stat
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            bin_dir=self.bin_dir,
        )

        res = installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(res.success)
        agyis_bin = self.bin_dir / "agyis"
        psl_bin = self.bin_dir / "psl"
        self.assertEqual(installer._install_bin(self.target_dir), agyis_bin)
        self.assertTrue(agyis_bin.is_file())
        self.assertFalse(psl_bin.exists())
        if os.name != "nt":
            file_mode_agyis = stat.S_IMODE(agyis_bin.stat().st_mode)
            self.assertEqual(file_mode_agyis & 0o755, 0o755)

        agyis_content = agyis_bin.read_text(encoding="utf-8")
        self.assertIn("from harness.cli import main", agyis_content)
        self.assertIn("sys.exit(main())", agyis_content)

        # Uninstall removes agyis launcher and any genuine legacy Agyis psl shim
        psl_bin.write_text("#!/usr/bin/env python3\n# legacy agyis-harness psl launcher\nfrom harness.cli import main\n", encoding="utf-8")
        res_un = installer.uninstall()
        self.assertTrue(res_un.success)
        self.assertFalse(agyis_bin.exists())
        self.assertFalse(psl_bin.exists())

    def test_copy_over_wheel_prunes_stale_wheel_and_deleted_entries(self) -> None:
        """DeliveryMode.COPY over a prior WHEEL install prunes dist/, *.dist-info/, and deleted entries (Issue #119)."""
        import zipfile

        fake_src = self.isolated_base / "fake_src_repo"
        (fake_src / "harness").mkdir(parents=True)
        (fake_src / "harness" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
        (fake_src / "assets").mkdir()
        (fake_src / "assets" / "logo.svg").write_text("<svg/>\n", encoding="utf-8")
        (fake_src / "skills" / "demo-skill").mkdir(parents=True)
        (fake_src / "skills" / "demo-skill" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
        (fake_src / "agents").mkdir()
        (fake_src / "agents" / "demo_agent.md").write_text("# Agent\n", encoding="utf-8")
        (fake_src / "rules").mkdir()
        (fake_src / "rules" / "GLOBAL_AGENTS.md").write_text("# Global Rules\n", encoding="utf-8")
        (fake_src / "plugin.json").write_text('{"name": "agyis-harness", "version": "1.0.0"}\n', encoding="utf-8")
        (fake_src / "matrix.json").write_text('{"matrix": true}\n', encoding="utf-8")
        (fake_src / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")

        fake_wheel = self.isolated_base / "agyis_harness-1.0.0-py3-none-any.whl"
        with zipfile.ZipFile(fake_wheel, "w") as zf:
            zf.writestr("harness/__init__.py", '__version__ = "1.0.0"\n')
            zf.writestr("agyis_harness-1.0.0.dist-info/METADATA", "Name: agyis-harness\n")

        installer = PluginInstaller(
            source_dir=fake_src,
            default_target_dir=self.target_dir,
            bin_dir=self.bin_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        with patch.object(installer, "_build_frozen_wheel", return_value=fake_wheel):
            wheel_res = installer.install(mode=DeliveryMode.WHEEL)
        self.assertTrue(wheel_res.success)
        self.assertTrue((self.target_dir / "dist" / fake_wheel.name).is_file())
        self.assertTrue((self.target_dir / "agyis_harness-1.0.0.dist-info" / "METADATA").is_file())
        self.assertEqual(installer.get_install_info(self.target_dir)["mode"], "wheel")

        # Simulate obsolete entries and a file deleted from source_dir in a newer release
        (self.target_dir / "obsolete_dir").mkdir()
        (self.target_dir / "obsolete_dir" / "legacy.txt").write_text("stale", encoding="utf-8")
        (self.target_dir / "deleted_top.txt").write_text("stale", encoding="utf-8")
        (fake_src / "matrix.json").unlink()

        copy_res = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(copy_res.success)
        self.assertEqual(copy_res.mode, "copy")
        self.assertFalse((self.target_dir / "dist").exists())
        self.assertEqual(list(self.target_dir.glob("*.dist-info")), [])
        self.assertFalse((self.target_dir / "obsolete_dir").exists())
        self.assertFalse((self.target_dir / "deleted_top.txt").exists())
        self.assertFalse((self.target_dir / "matrix.json").exists())
        self.assertTrue((self.target_dir / "harness" / "__init__.py").is_file())
        self.assertTrue((self.target_dir / "plugin.json").is_file())
        self.assertTrue((self.target_dir / "rules" / "AGENTS.md").is_file())
        self.assertEqual(installer.get_install_info(self.target_dir)["mode"], "copy")

    def test_copy_unlinks_destination_symlinks_without_mutating_targets(self) -> None:
        """DeliveryMode.COPY unlinks symlinks at harness/skills/agents/rules/stale entries safely (Issue #119)."""
        canary_dir = self.isolated_base / "canary_target"
        canary_dir.mkdir(parents=True)
        (canary_dir / "keep.txt").write_text("do not delete", encoding="utf-8")

        self.target_dir.mkdir(parents=True)
        for name in ("harness", "skills", "agents", "rules"):
            symlink_or_skip(self, self.target_dir / name, canary_dir)
        canary_file = canary_dir / "keep_mcp.json"
        canary_file.write_text('{"keep": true}', encoding="utf-8")
        symlink_or_skip(self, self.target_dir / "mcp_config.json", canary_file)
        symlink_or_skip(self, self.target_dir / "dangling_stale", self.isolated_base / "missing_target")

        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=self.target_dir,
            bin_dir=self.bin_dir,
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        res = installer.install(mode=DeliveryMode.COPY, all_surfaces=True)
        self.assertTrue(res.success)
        for name in ("harness", "skills", "rules"):
            dst = self.target_dir / name
            self.assertFalse(dst.is_symlink(), f"{name} symlink should be unlinked")
            self.assertTrue(dst.is_dir())
        self.assertFalse((self.target_dir / "mcp_config.json").is_symlink())
        self.assertTrue((self.target_dir / "mcp_config.json").is_file())
        self.assertEqual(canary_file.read_text(encoding="utf-8"), '{"keep": true}')
        self.assertFalse((self.target_dir / "agents").is_symlink())
        self.assertFalse((self.target_dir / "agents").exists())
        self.assertFalse((self.target_dir / "dangling_stale").is_symlink())
        self.assertEqual((canary_dir / "keep.txt").read_text(encoding="utf-8"), "do not delete")

        # Verify canonical mcp_config.json created with 0o600, tightened from 0o644, and untouched on dry_run
        canonical_mcp = self.config_dir / "mcp_config.json"
        self.assertTrue(canonical_mcp.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o600)
            os.chmod(canonical_mcp, 0o644)
            sync_surfaces_impl(self.surfaces, self.config_dir, dry_run=True)
            self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o644)
            sync_surfaces_impl(self.surfaces, self.config_dir, dry_run=False)
            self.assertEqual(stat.S_IMODE(os.stat(canonical_mcp).st_mode), 0o600)
        else:
            sync_surfaces_impl(self.surfaces, self.config_dir, dry_run=True)
            sync_surfaces_impl(self.surfaces, self.config_dir, dry_run=False)

        # Verify copy_distributable_tree handles missing mcp_config.json cleanly
        from harness.delivery.copy_install import copy_distributable_tree
        no_mcp_dir = self.isolated_base / "no_mcp_dst"
        no_mcp_dir.mkdir(parents=True, exist_ok=True)
        no_mcp_items = copy_distributable_tree(
            REPO_ROOT,
            no_mcp_dir,
            lambda item: None if item == "mcp_config.json" else installer._find_distributable_item(item),
            skip_harness_package=True,
        )
        self.assertNotIn("mcp_config.json", no_mcp_items)

        # Verify SYMLINK mode fails cleanly on packaged wheel and creates root symlinks on source checkout
        wheel_src = self.isolated_base / "wheel_pkg_src"
        (wheel_src / "harness").mkdir(parents=True, exist_ok=True)
        (wheel_src / "harness" / "plugin.json").write_text('{"name": "agyis-harness"}\n', encoding="utf-8")
        wheel_inst = PluginInstaller(
            source_dir=wheel_src,
            default_target_dir=self.isolated_base / "wheel_sym_target",
            config_dir=self.isolated_base / "wheel_sym_cfg",
            surfaces=[self.isolated_base / "wheel_sym_surface"],
            bin_dir=self.isolated_base / "wheel_sym_bin",
            aux_bin_dirs=[],
        )
        wheel_sym_res = wheel_inst.install(mode=DeliveryMode.SYMLINK)
        self.assertFalse(wheel_sym_res.success)
        self.assertIn("use --copy", wheel_sym_res.message)

        checkout_src = self.isolated_base / "checkout_sym_src"
        for sub in ("gui", "hooks", "runtime", "skills", "rules"):
            (checkout_src / "harness" / sub).mkdir(parents=True, exist_ok=True)
        (checkout_src / "pyproject.toml").write_text('[project]\nname="agyis-harness"\n', encoding="utf-8")
        (checkout_src / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
        (checkout_src / "harness" / "gui" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
        (checkout_src / "harness" / "hooks" / "hooks.json").write_text('{"hooks":{}}\n', encoding="utf-8")
        (checkout_src / "harness" / "runtime" / "matrix.json").write_text('{}\n', encoding="utf-8")
        sym_inst = PluginInstaller(
            source_dir=checkout_src,
            default_target_dir=self.isolated_base / "checkout_sym_cfg" / "plugins" / "agyis-harness",
            config_dir=self.isolated_base / "checkout_sym_cfg",
            surfaces=[self.isolated_base / "checkout_sym_surface"],
            bin_dir=self.isolated_base / "checkout_sym_bin",
            aux_bin_dirs=[],
        )
        sym_res = sym_inst.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(sym_res.success)
        self.assertTrue((checkout_src / "mcp_config.json").is_symlink())
        self.assertTrue((checkout_src / "hooks.json").is_symlink())

    def test_parse_semver_version_handles_rc_and_empty(self) -> None:
        """parse_semver_version parses pre-release tuples and returns None for empty strings."""
        parsed = parse_semver_version("2.0.0-rc1")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed[0], (2, 0, 0))
        self.assertTrue(parsed[2])
        self.assertEqual(parsed[3], "rc")
        self.assertIsNone(parse_semver_version(""))

        # Phase 4 delivery helpers: OSError guard, _git_rev_parse_head, history/notifier/systemd paths
        import subprocess
        from harness.delivery.constants import is_agyis_source_checkout
        from harness.delivery.upgrade import _git_rev_parse_head
        from harness.delivery.upgrade_history import get_upgrade_history_path
        from harness.delivery.upgrade_notifier import is_update_check_disabled
        from harness.delivery.upgrade_systemd import get_upgrade_systemd_dir

        with patch.object(Path, "resolve", side_effect=OSError("bad path")):
            self.assertFalse(is_agyis_source_checkout(Path("/nonexistent")))

        git_repo = self.isolated_base / "git_rev_repo"
        git_repo.mkdir()
        subprocess.run(["git", "-C", str(git_repo), "init"], capture_output=True, check=True)
        (git_repo / "README.md").write_text("hi\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(git_repo), "add", "."], capture_output=True, check=True)
        env_git = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@t"}
        subprocess.run(["git", "-C", str(git_repo), "commit", "-m", "init"], capture_output=True, env=env_git, check=True)
        sha = subprocess.run(["git", "-C", str(git_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(_git_rev_parse_head(git_repo), sha)

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.isolated_base / "st"), "XDG_CONFIG_HOME": str(self.isolated_base / "xdg")}, clear=False):
            self.assertEqual(get_upgrade_history_path(), self.isolated_base / "st" / "upgrade_history.json")
            self.assertEqual(get_upgrade_history_path(self.isolated_base / "alt"), self.isolated_base / "alt" / "upgrade_history.json")
            self.assertEqual(get_upgrade_systemd_dir(), self.isolated_base / "xdg" / "systemd" / "user")
            self.assertEqual(get_upgrade_systemd_dir(self.isolated_base / "sd"), self.isolated_base / "sd")
            os.environ["AGYIS_NO_UPDATE_CHECK"] = "1"
            self.assertTrue(is_update_check_disabled())
            os.environ["AGYIS_NO_UPDATE_CHECK"] = "0"
            self.assertFalse(is_update_check_disabled())


def _build_synthetic_plugin_source(root: Path, *, include_sidecars: bool = True, wheel_fallback: bool = False) -> None:
    """Creates a minimal self-contained plugin source checkout or wheel-extracted root."""
    root.mkdir(parents=True, exist_ok=True)
    if wheel_fallback:
        base = root / "harness"
    else:
        base = root
        (root / "pyproject.toml").write_text('[project]\nname = "agyis-harness"\nversion = "2.2.0"\n', encoding="utf-8")
        (root / "harness").mkdir(parents=True, exist_ok=True)
        (root / "harness" / "__init__.py").write_text('__version__ = "2.2.0"\n', encoding="utf-8")
        (root / "harness" / "cli.py").write_text("def main():\n    return 0\n", encoding="utf-8")

    (base / "assets").mkdir(parents=True, exist_ok=True)
    (base / "assets" / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>\n', encoding="utf-8")
    (base / "plugin.json").write_text(
        json.dumps({"name": "agyis-harness", "version": "2.2.0", "logo": "assets/logo.svg"}, indent=2),
        encoding="utf-8",
    )
    (root / "harness" / "skills" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "harness" / "skills" / "demo" / "SKILL.md").write_text("# demo\n", encoding="utf-8")
    (root / "harness" / "rules").mkdir(parents=True, exist_ok=True)
    (root / "harness" / "rules" / "GLOBAL_AGENTS.md").write_text("# global\n", encoding="utf-8")
    (root / "harness" / "hooks").mkdir(parents=True, exist_ok=True)
    (root / "harness" / "hooks" / "hooks.json").write_text("{}\n", encoding="utf-8")
    (root / "harness" / "runtime").mkdir(parents=True, exist_ok=True)
    (root / "harness" / "runtime" / "matrix.json").write_text("{}\n", encoding="utf-8")
    (root / "harness" / "gui").mkdir(parents=True, exist_ok=True)
    (root / "harness" / "gui" / "mcp_config.json").write_text("{}\n", encoding="utf-8")

    if include_sidecars:
        sc_dir = (root / "harness" / "sidecars" if wheel_fallback else root / "sidecars") / "fleet_board"
        sc_dir.mkdir(parents=True, exist_ok=True)
        (sc_dir / "sidecar.json").write_text(
            json.dumps({"command": "python3", "args": ["launcher.py"], "has_web_ui": True}, indent=2),
            encoding="utf-8",
        )
        launcher = sc_dir / "launcher.py"
        launcher.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
        os.chmod(launcher, 0o755)
        pycache = sc_dir / "__pycache__"
        pycache.mkdir(exist_ok=True)
        (pycache / "launcher.cpython-314.pyc").write_bytes(b"\x00\x01")


class TestSidecarDeliveryStaging(unittest.TestCase):
    """Validates copy/symlink/fallback sidecars/ staging and absence fail-open behavior."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.bin_dir = self.base / "bin"
        self.config_dir = self.base / "gemini" / "config"
        self.surfaces = [self.base / "gemini" / "antigravity"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sidecars_in_distributable_constants_and_copy_staging_preserves_mode(self) -> None:
        self.assertIn("sidecars", DISTRIBUTABLE_ITEMS)
        src = self.base / "src_with_sidecars"
        _build_synthetic_plugin_source(src, include_sidecars=True)
        target = self.config_dir / "plugins" / "agyis-harness"

        installer = PluginInstaller(
            source_dir=src,
            default_target_dir=target,
            bin_dir=self.bin_dir,
            aux_bin_dirs=[],
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        dry = installer.install(mode=DeliveryMode.COPY, dry_run=True)
        self.assertTrue(dry.success)
        self.assertIn("sidecars", dry.items_installed)

        res = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(res.success)
        self.assertIn("sidecars", res.items_installed)
        staged_json = target / "sidecars" / "fleet_board" / "sidecar.json"
        staged_launcher = target / "sidecars" / "fleet_board" / "launcher.py"
        self.assertTrue(staged_json.is_file())
        self.assertTrue(staged_launcher.is_file())
        self.assertFalse((target / "sidecars" / "fleet_board" / "__pycache__").exists())
        if os.name != "nt":
            mode = stat.S_IMODE(staged_launcher.stat().st_mode)
            self.assertTrue(bool(mode & stat.S_IXUSR), f"Expected executable bit preserved, got {oct(mode)}")
        self.assertTrue((target / "assets" / "logo.svg").is_file())

    def test_copy_install_fails_open_cleanly_when_sidecars_absent_and_prunes_stale(self) -> None:
        src = self.base / "src_no_sidecars"
        _build_synthetic_plugin_source(src, include_sidecars=False)
        target = self.config_dir / "plugins" / "agyis-harness"
        stale = target / "sidecars" / "old_sidecar"
        stale.mkdir(parents=True, exist_ok=True)
        (stale / "sidecar.json").write_text("{}", encoding="utf-8")

        installer = PluginInstaller(
            source_dir=src,
            default_target_dir=target,
            bin_dir=self.bin_dir,
            aux_bin_dirs=[],
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        res = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(res.success)
        self.assertNotIn("sidecars", res.items_installed)
        self.assertFalse((target / "sidecars").exists())

    def test_symlink_and_wheel_fallback_sidecars_staging(self) -> None:
        # 1. Symlink mode against source checkout with sidecars/
        src_sym = self.base / "src_symlink"
        _build_synthetic_plugin_source(src_sym, include_sidecars=True)
        sym_target = self.config_dir / "plugins" / "agyis-harness-sym"
        sym_installer = PluginInstaller(
            source_dir=src_sym,
            default_target_dir=sym_target,
            bin_dir=self.bin_dir,
            aux_bin_dirs=[],
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        res_sym = sym_installer.install(mode=DeliveryMode.SYMLINK)
        self.assertTrue(res_sym.success)
        self.assertIn("sidecars", res_sym.items_installed)
        self.assertTrue(sym_target.is_symlink())
        self.assertTrue((sym_target / "sidecars" / "fleet_board" / "sidecar.json").is_file())

        # 2. Wheel-extracted harness/sidecars fallback in COPY mode
        src_whl = self.base / "wheel_site"
        _build_synthetic_plugin_source(src_whl, include_sidecars=True, wheel_fallback=True)
        whl_target = self.config_dir / "plugins" / "agyis-harness-whl"
        whl_installer = PluginInstaller(
            source_dir=src_whl,
            default_target_dir=whl_target,
            bin_dir=self.bin_dir,
            aux_bin_dirs=[],
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        res_whl = whl_installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(res_whl.success)
        self.assertIn("sidecars", res_whl.items_installed)
        self.assertTrue((whl_target / "sidecars" / "fleet_board" / "sidecar.json").is_file())

    def test_repo_root_copy_install_resolves_local_logo_and_succeeds(self) -> None:
        target = self.config_dir / "plugins" / "agyis-harness-repo"
        installer = PluginInstaller(
            source_dir=REPO_ROOT,
            default_target_dir=target,
            bin_dir=self.bin_dir,
            aux_bin_dirs=[],
            config_dir=self.config_dir,
            surfaces=self.surfaces,
        )
        res = installer.install(mode=DeliveryMode.COPY)
        self.assertTrue(res.success)
        self.assertIn("sidecars", res.items_installed)
        self.assertTrue((target / "sidecars" / "fleet_board" / "sidecar.json").is_file())
        self.assertTrue((target / "sidecars" / "fleet_board" / "launcher.py").is_file())
        manifest = json.loads((target / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("logo"), "assets/logo.svg")
        self.assertTrue((target / manifest["logo"]).is_file())


if __name__ == "__main__":
    unittest.main()
