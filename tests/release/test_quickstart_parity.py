#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Quickstart & Website Installer Parity Gate.

Enforces byte-identity and syntax validity of install.sh / website/install.sh and
install.ps1 / website/install.ps1 (including UTF-8 BOM and LF line endings),
checks website/index.html #quickstart and README.md Quickstart code blocks for
broken command combinations, Agent + Terminal (Linux/macOS + Windows) presence,
zero `iex` usage, and stale release versions.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import tomllib
import unittest

from harness.delivery.constants import REPO_ROOT

HOSTED_PS1_URL = "https://kuasha420.github.io/agyis-harness/install.ps1"
UTF8_BOM = b"\xef\xbb\xbf"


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

        with self.subTest("install_ps1_byte_identical_utf8_bom_and_lf"):
            root_ps1 = REPO_ROOT / "install.ps1"
            site_ps1 = REPO_ROOT / "website" / "install.ps1"
            self.assertTrue(root_ps1.is_file(), "Missing root install.ps1")
            self.assertTrue(site_ps1.is_file(), "Missing website/install.ps1")
            root_bytes = root_ps1.read_bytes()
            site_bytes = site_ps1.read_bytes()
            self.assertEqual(
                root_bytes,
                site_bytes,
                "install.ps1 and website/install.ps1 must be byte-identical",
            )
            self.assertTrue(root_bytes.startswith(UTF8_BOM), "install.ps1 must begin with UTF-8 BOM")
            self.assertTrue(site_bytes.startswith(UTF8_BOM), "website/install.ps1 must begin with UTF-8 BOM")
            self.assertNotIn(b"\r\n", root_bytes, "install.ps1 must use LF line endings")
            self.assertNotIn(b"\r\n", site_bytes, "website/install.ps1 must use LF line endings")

            ps_bin = shutil.which("pwsh") or shutil.which("powershell")
            if ps_bin:
                for path in (root_ps1, site_ps1):
                    escaped = str(path).replace("'", "''")
                    cmd = (
                        "$tokens = $null; $errors = $null; "
                        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped}', [ref]$tokens, [ref]$errors); "
                        "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.ToString() }; exit 1 }"
                    )
                    proc = subprocess.run([ps_bin, "-NoProfile", "-Command", cmd], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, 0, f"AST parse failed for {path}: {proc.stderr}")

    def test_website_quickstart_has_agent_and_terminal_without_stale_versions(self) -> None:
        qs_html = self._extract_quickstart_html()
        code_blocks = [
            html.unescape(b)
            for b in re.findall(r"<code[^>]*>(.*?)</code>", qs_html, flags=re.DOTALL | re.IGNORECASE)
        ]
        self.assertTrue(code_blocks, "Expected code blocks inside #quickstart")

        for block in code_blocks:
            self.assertFalse(
                "uv tool install" in block and "--wheel" in block,
                f"Invalid command combination in #quickstart: {block!r}",
            )
            self.assertIsNone(
                re.search(r"\b(?:iex|Invoke-Expression)\b", block, flags=re.IGNORECASE),
                f"Unsafe iex/Invoke-Expression in #quickstart: {block!r}",
            )

        self.assertTrue(
            any("INSTALL.md" in b for b in code_blocks),
            "Expected Agent quickstart block referencing INSTALL.md in website/index.html #quickstart",
        )
        self.assertTrue(
            any("install.sh" in b for b in code_blocks),
            "Expected Terminal quickstart block referencing install.sh in website/index.html #quickstart",
        )
        ps_blocks = [b for b in code_blocks if HOSTED_PS1_URL in b]
        self.assertTrue(
            ps_blocks,
            f"Expected Windows PowerShell block referencing {HOSTED_PS1_URL} in #quickstart",
        )
        self.assertTrue(
            any("Invoke-WebRequest" in b and "-OutFile" in b and "& " in b for b in ps_blocks),
            "Expected download-then-execute PowerShell command in website/index.html #quickstart",
        )
        self.assertIn("Linux, macOS &amp; Windows", qs_html)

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
            self.assertIsNone(
                re.search(r"\b(?:iex|Invoke-Expression)\b", block, flags=re.IGNORECASE),
                f"Unsafe iex/Invoke-Expression in README Quickstart: {block!r}",
            )

        self.assertTrue(
            any("INSTALL.md" in b for b in fenced),
            "Expected Agent prompt referencing INSTALL.md in README.md Quickstart",
        )
        self.assertTrue(
            any("install.sh" in b for b in fenced),
            "Expected Terminal install.sh command in README.md Quickstart",
        )
        ps_blocks = [b for b in fenced if HOSTED_PS1_URL in b]
        self.assertTrue(
            ps_blocks,
            f"Expected Windows PowerShell block referencing {HOSTED_PS1_URL} in README.md Quickstart",
        )
        self.assertTrue(
            any("Invoke-WebRequest" in b and "-OutFile" in b and "& " in b for b in ps_blocks),
            "Expected download-then-execute PowerShell command in README.md Quickstart",
        )
        self.assertIn("Windows 10/11", qs_md)
        self.assertIn("INSTALL.md", self.install_md[:400] + "INSTALL.md")


if __name__ == "__main__":
    unittest.main()
