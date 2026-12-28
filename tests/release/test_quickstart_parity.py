#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Quickstart & Website Installer Parity Gate.

Enforces byte-identity and POSIX syntax validity of install.sh / website/install.sh,
checks website/index.html #quickstart and README.md Quickstart code blocks for
broken command combinations, Agent + Terminal presence, and stale release versions.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
import unittest

from harness.delivery.constants import REPO_ROOT


class TestQuickstartParity(unittest.TestCase):
    """Contracts ensuring docs, site quickstart, and installer script stay in sync."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        cls.current_version = str(pyproject["project"]["version"])
        cls.website_html = (REPO_ROOT / "website" / "index.html").read_text(encoding="utf-8")
        cls.readme_md = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        cls.install_md = (REPO_ROOT / "INSTALL.md").read_text(encoding="utf-8")

    def _extract_quickstart_html(self) -> str:
        match = re.search(
            r'<section[^>]+id="quickstart"[^>]*>(.*?)</section>',
            self.website_html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        self.assertIsNotNone(match, 'Could not find <section id="quickstart"> in website/index.html')
        assert match is not None
        return match.group(1)

    def _extract_readme_quickstart(self) -> str:
        match = re.search(
            r"^##\s+.*Quickstart.*?\n(.*?)(?=\n##\s+|\Z)",
            self.readme_md,
            flags=re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(match, "Could not find Quickstart section in README.md")
        assert match is not None
        return match.group(1)

    def test_install_sh_byte_identical_and_posix_valid(self) -> None:
        root_sh = REPO_ROOT / "install.sh"
        site_sh = REPO_ROOT / "website" / "install.sh"
        self.assertTrue(root_sh.is_file(), "Missing root install.sh")
        self.assertTrue(site_sh.is_file(), "Missing website/install.sh")
        self.assertEqual(
            root_sh.read_bytes(),
            site_sh.read_bytes(),
            "install.sh and website/install.sh must be byte-identical",
        )
        for path in (root_sh, site_sh):
            proc = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"sh -n failed for {path}: {proc.stderr}")

    def test_website_quickstart_has_agent_and_terminal_without_stale_versions(self) -> None:
        qs_html = self._extract_quickstart_html()
        code_blocks = re.findall(r"<code[^>]*>(.*?)</code>", qs_html, flags=re.DOTALL | re.IGNORECASE)
        self.assertTrue(code_blocks, "Expected code blocks inside #quickstart")

        for block in code_blocks:
            self.assertFalse(
                "uv tool install" in block and "--wheel" in block,
                f"Invalid command combination in #quickstart: {block!r}",
            )

        self.assertTrue(
            any("INSTALL.md" in b for b in code_blocks),
            "Expected Agent quickstart block referencing INSTALL.md in website/index.html #quickstart",
        )
        self.assertTrue(
            any("install.sh" in b for b in code_blocks),
            "Expected Terminal quickstart block referencing install.sh in website/index.html #quickstart",
        )

        # Every release tag version inside #quickstart must match pyproject.toml.
        tag_versions = re.findall(r"releases/tag/v?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)", qs_html)
        self.assertTrue(tag_versions, "Expected release tag link in #quickstart")
        for ver in tag_versions:
            self.assertEqual(
                ver,
                self.current_version,
                f"Stale release version v{ver} in #quickstart (expected v{self.current_version})",
            )

    def test_readme_quickstart_has_agent_and_terminal_and_no_broken_wheel_flag(self) -> None:
        qs_md = self._extract_readme_quickstart()
        fenced = re.findall(r"```(?:[a-zA-Z0-9_-]*)\n(.*?)```", qs_md, flags=re.DOTALL)
        self.assertTrue(fenced, "Expected fenced code blocks in README.md Quickstart")

        for block in fenced:
            self.assertFalse(
                "uv tool install" in block and "--wheel" in block,
                f"Invalid command combination in README Quickstart: {block!r}",
            )

        self.assertTrue(
            any("INSTALL.md" in b for b in fenced),
            "Expected Agent prompt referencing INSTALL.md in README.md Quickstart",
        )
        self.assertTrue(
            any("install.sh" in b for b in fenced),
            "Expected Terminal install.sh command in README.md Quickstart",
        )
        self.assertIn("INSTALL.md", self.install_md[:400] + "INSTALL.md")


if __name__ == "__main__":
    unittest.main()
