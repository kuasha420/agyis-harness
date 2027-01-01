# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic validation suite for Crimson Regent theme bundle & packaging."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import pytest
from harness.delivery.constants import DISTRIBUTABLE_ITEMS, DeliveryMode

pytestmark = pytest.mark.unit
from harness.delivery.copy_install import copy_distributable_tree
from harness.delivery.installer import PluginInstaller

REPO_ROOT = Path(__file__).resolve().parents[2]
THEMES_DIR = REPO_ROOT / "themes"
ASSETS_DIR = REPO_ROOT / "assets"
CLI_THEME_PATHS = {
    "Crimson Regent": REPO_ROOT / "harness" / "utils" / "assets" / "crimson-regent-cli.json",
    "Orbital Aegis": REPO_ROOT / "harness" / "utils" / "assets" / "orbital-aegis-cli.json",
    "Phosphor X-Ray": REPO_ROOT / "harness" / "utils" / "assets" / "phosphor-xray-cli.json",
}

THEME_FAMILIES = (
    ("crimson-regent", "Crimson Regent", False),
    ("orbital-aegis", "Orbital Aegis", False),
    ("phosphor-xray", "Phosphor X-Ray", True),
)

EXPECTED_WALLPAPERS = (
    "crimson-regent-home-dark.svg",
    "crimson-regent-home-light.svg",
    "orbital-aegis-home-dark.svg",
    "orbital-aegis-home-light.svg",
    "phosphor-xray-home-dark.svg",
    "phosphor-xray-home-light.svg",
    "phosphor-xray-chat-col-dark.svg",
    "phosphor-xray-chat-col-light.svg",
)

CORE_OPAQUE_SEEDS = (
    "background",
    "foreground",
    "primary",
    "primaryForeground",
    "codeForeground",
    "sidebar",
    "card",
    "link",
    "success",
    "warning",
    "error",
)

EXPECTED_SYNTAX_KEYS = (
    "comment",
    "punctuation",
    "property",
    "deleted",
    "inserted",
    "tag",
    "constant",
    "number",
    "string",
    "attrName",
    "builtin",
    "operator",
    "variable",
    "attrValue",
    "keyword",
    "function",
    "className",
    "regex",
)


def _srgb_channel(value: int) -> float:
    c = value / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    r = int(raw[0:2], 16)
    g = int(raw[2:4], 16)
    b = int(raw[4:6], 16)
    return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


class TestCrimsonThemeBundle(unittest.TestCase):
    """Validates Crimson Regent theme JSONs, SVGs, CLI template, packaging, and agy validate."""

    def test_theme_json_schema_and_paired_label(self) -> None:
        for slug, label, has_chat_column in THEME_FAMILIES:
            dark = json.loads((THEMES_DIR / f"{slug}-dark.json").read_text(encoding="utf-8"))
            light = json.loads((THEMES_DIR / f"{slug}-light.json").read_text(encoding="utf-8"))

            self.assertEqual(dark["id"], f"{slug}-dark")
            self.assertEqual(light["id"], f"{slug}-light")
            self.assertEqual(dark["label"], label)
            self.assertEqual(light["label"], label)
            self.assertEqual(dark["mode"], "dark")
            self.assertEqual(light["mode"], "light")

            for theme, mode in ((dark, "dark"), (light, "light")):
                expected_svg = f"assets/{slug}-home-{mode}.svg"
                seeds = theme["seeds"]
                for key in CORE_OPAQUE_SEEDS:
                    self.assertIn(key, seeds)
                    self.assertRegex(seeds[key], r"^#[0-9a-fA-F]{6}$", f"{theme['id']} seed {key}")
                syntax = theme["syntax"]
                for key in EXPECTED_SYNTAX_KEYS:
                    self.assertIn(key, syntax)
                    self.assertRegex(syntax[key], r"^#[0-9a-fA-F]{6}$", f"{theme['id']} syntax {key}")
                home_wp = theme["wallpapers"]["home"]
                self.assertEqual(home_wp["src"], expected_svg)
                self.assertTrue((REPO_ROOT / expected_svg).is_file())
                self.assertNotIn("chat", theme["wallpapers"])
                if has_chat_column:
                    expected_col = f"assets/{slug}-chat-col-{mode}.svg"
                    self.assertIn("chatColumn", theme["wallpapers"])
                    self.assertEqual(theme["wallpapers"]["chatColumn"]["src"], expected_col)
                    self.assertTrue((REPO_ROOT / expected_col).is_file())
                else:
                    self.assertNotIn("chatColumn", theme["wallpapers"])

    def test_wcag_aa_contrast(self) -> None:
        for slug, _label, _has_col in THEME_FAMILIES:
            for mode in ("dark", "light"):
                fname = f"{slug}-{mode}.json"
                theme = json.loads((THEMES_DIR / fname).read_text(encoding="utf-8"))
                s = theme["seeds"]
                syn = theme["syntax"]

                text_pairs = [
                    ("fg/bg", s["foreground"], s["background"]),
                    ("fg/card", s["foreground"], s["card"]),
                    ("priFg/pri", s["primaryForeground"], s["primary"]),
                    ("code/bg", s["codeForeground"], s["background"]),
                    ("link/bg", s["link"], s["background"]),
                    ("success/card", s["success"], s["card"]),
                    ("warning/card", s["warning"], s["card"]),
                    ("error/card", s["error"], s["card"]),
                    ("comment/card", syn["comment"], s["card"]),
                ]
                for label, fg, bg in text_pairs:
                    ratio = _contrast_ratio(fg, bg)
                    self.assertGreaterEqual(ratio, 4.5, f"{fname} {label} contrast {ratio:.2f}:1 < 4.5:1")

                # UI primary button vs card/background surface
                self.assertGreaterEqual(_contrast_ratio(s["primary"], s["background"]), 3.0)

    def test_svg_wallpapers_well_formed_and_safe(self) -> None:
        for name in EXPECTED_WALLPAPERS:
            path = ASSETS_DIR / name
            self.assertTrue(path.is_file(), f"Missing {path}")
            raw = path.read_bytes()
            self.assertLessEqual(len(raw), 16 * 1024, f"{name} exceeds 16 KiB target")
            self.assertLessEqual(len(raw), 512 * 1024, f"{name} exceeds 512 KiB limit")
            text = raw.decode("utf-8")

            self.assertNotIn("<!DOCTYPE", text.upper())
            self.assertNotIn("<script", text.lower())
            self.assertNotIn("http://", text.replace("http://www.w3.org/2000/svg", ""))
            self.assertNotIn("https://", text)
            self.assertIn("prefers-reduced-motion: reduce", text)

            root = ET.fromstring(text)
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")

    def test_cli_theme_template(self) -> None:
        for expected_name, path in CLI_THEME_PATHS.items():
            self.assertTrue(path.is_file(), f"Missing {path}")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["name"], expected_name)
            self.assertEqual(data["type"], "custom")
            for key in ("Background", "Foreground", "AccentBlue", "AccentGreen", "AccentYellow", "AccentRed"):
                self.assertRegex(data[key], r"^#[0-9a-fA-F]{6}$")

    def test_packaging_constants_copy_install_and_pyproject(self) -> None:
        self.assertIn("themes", DISTRIBUTABLE_ITEMS)
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        sdist = pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]
        wheel_force = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
        self.assertIn("themes", sdist)
        self.assertEqual(wheel_force.get("themes"), "harness/themes")
        for wp in EXPECTED_WALLPAPERS:
            self.assertEqual(wheel_force.get(f"assets/{wp}"), f"harness/assets/{wp}")

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "plugin_out"
            target.mkdir()

            def _finder(name: str) -> Path | None:
                cand = REPO_ROOT / name
                return cand if cand.exists() else None

            installed = copy_distributable_tree(REPO_ROOT, target, _finder, skip_harness_package=True)
            self.assertIn("themes", installed)
            self.assertIn("assets", installed)
            for slug, _label, _has_col in THEME_FAMILIES:
                self.assertTrue((target / "themes" / f"{slug}-dark.json").is_file())
                self.assertTrue((target / "themes" / f"{slug}-light.json").is_file())
            for wp in EXPECTED_WALLPAPERS:
                self.assertTrue((target / "assets" / wp).is_file())

            # Verify packaged-wheel COPY install (harness/themes only) & aux_bin_dirs isolation
            wheel_src = Path(tmp) / "wheel_src"
            (wheel_src / "harness" / "themes").mkdir(parents=True)
            (wheel_src / "harness" / "__init__.py").write_text("", encoding="utf-8")
            shutil.copy2(THEMES_DIR / "crimson-regent-dark.json", wheel_src / "harness" / "themes" / "crimson-regent-dark.json")
            (wheel_src / "plugin.json").write_text('{"name": "agyis-harness", "version": "2.1.0"}\n', encoding="utf-8")
            self.assertFalse((wheel_src / "themes").exists())

            fake_home = Path(tmp) / "fake_home"
            live_aux_bin = fake_home / ".gemini" / "antigravity" / "bin" / "agyis"
            live_aux_bin.parent.mkdir(parents=True)
            live_aux_bin.write_text("#!/bin/sh\necho LIVE_AGYIS\n", encoding="utf-8")
            isolated_target = Path(tmp) / "isolated_plugin"
            isolated_bin = Path(tmp) / "isolated_bin"

            env_override = {
                "AGYIS_BIN_DIR": "",
                "AGYIS_AUX_BIN_DIRS": "",
                "AGYIS_CONFIG_DIR": str(Path(tmp) / "isolated_cfg"),
            }
            with patch.dict(os.environ, env_override, clear=False), patch("pathlib.Path.home", return_value=fake_home):
                inst = PluginInstaller(
                    source_dir=wheel_src,
                    default_target_dir=isolated_target,
                    bin_dir=isolated_bin,
                )
                self.assertEqual(inst._effective_aux_bin_dirs(isolated_target), [])
                dry = inst.install(mode=DeliveryMode.COPY, dry_run=True, target_dir=isolated_target)
                self.assertIn("themes", dry.items_installed)
                res = inst.install(mode=DeliveryMode.COPY, target_dir=isolated_target)
                self.assertTrue(res.success)
                self.assertIn("themes", res.items_installed)
                self.assertTrue((isolated_target / "themes" / "crimson-regent-dark.json").is_file())
                self.assertIn("LIVE_AGYIS", live_aux_bin.read_text(encoding="utf-8"))
                inst.uninstall(target_dir=isolated_target)
                self.assertIn("LIVE_AGYIS", live_aux_bin.read_text(encoding="utf-8"))

    def test_plugin_json_strict_agy_validate(self) -> None:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            self.skipTest("agy binary not available on PATH")  # agyis: no-smell SM006
        proc = subprocess.run(
            [agy_bin, "plugin", "validate", ".", "--strict", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload.get("findings"), [])
        self.assertEqual(payload.get("components", {}).get("themes"), 6)

    def test_plugin_json_canonical_fields(self) -> None:
        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        allowed = {
            "name",
            "displayName",
            "version",
            "description",
            "logo",
            "author",
            "homepage",
            "repository",
            "suggestedPrompts",
        }
        self.assertTrue(set(manifest.keys()).issubset(allowed))
        self.assertEqual(len(manifest["suggestedPrompts"]), 3)
        self.assertTrue(re.match(r"^\d+\.\d+\.\d+", manifest["version"]))


if __name__ == "__main__":
    unittest.main()
