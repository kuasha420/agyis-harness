#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for sidecars/ staging and local logo bundling in PluginInstaller."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import tempfile
import tomllib
import unittest

from harness.delivery import DISTRIBUTABLE_ITEMS, DeliveryMode, PluginInstaller, REPO_ROOT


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

        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        hatch_targets = pyproject["tool"]["hatch"]["build"]["targets"]
        sdist_include = hatch_targets["sdist"]["only-include"]
        for req_entry in ("sidecars", "themes", "assets"):
            self.assertIn(req_entry, sdist_include)
        force_include = hatch_targets["wheel"]["force-include"]
        self.assertEqual(force_include.get("sidecars"), "harness/sidecars")
        self.assertEqual(force_include.get("themes"), "harness/themes")


if __name__ == "__main__":
    unittest.main()
