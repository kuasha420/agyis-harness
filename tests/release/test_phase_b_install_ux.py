# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification tests for Phase B guided 30s installation UX."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "install.sh"
WEBSITE_INSTALL_SH = REPO_ROOT / "website" / "install.sh"
INSTALL_MD = REPO_ROOT / "INSTALL.md"
WEBSITE_INDEX = REPO_ROOT / "website" / "index.html"
README_MD = REPO_ROOT / "README.md"
PACKAGE_JSON = REPO_ROOT / "package.json"

AGENT_PROMPT = (
    "Install and set up Agyis Harness from "
    "https://github.com/kuasha420/agyis-harness following INSTALL.md."
)


class TestPhaseBInstallUX(unittest.TestCase):
    """Black-box contract tests for install.sh, website mirror, INSTALL.md, and docs."""

    def test_install_sh_syntax_and_website_mirror(self) -> None:
        self.assertTrue(INSTALL_SH.is_file(), "install.sh must exist at repo root")
        self.assertTrue(WEBSITE_INSTALL_SH.is_file(), "website/install.sh mirror must exist")

        proc = subprocess.run(
            ["sh", "-n", str(INSTALL_SH)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"sh -n failed: {proc.stderr}")

        self.assertEqual(
            INSTALL_SH.read_bytes(),
            WEBSITE_INSTALL_SH.read_bytes(),
            "website/install.sh must be byte-identical to install.sh",
        )

        # Ensure strictly POSIX shebang
        script_text = INSTALL_SH.read_text(encoding="utf-8")
        first_line = script_text.splitlines()[0]
        self.assertEqual(first_line, "#!/bin/sh")

        with self.subTest("prefer_uv_local_bin_over_stale_path_shim"):
            local_pos = script_text.find('elif [ -x "${HOME}/.local/bin/agyis" ]; then')
            cmd_pos = script_text.find('AGYIS_BIN="$(command -v agyis || true)"')
            self.assertNotEqual(local_pos, -1, "install.sh must check ${HOME}/.local/bin/agyis")
            self.assertNotEqual(cmd_pos, -1, "install.sh must retain command -v fallback")
            self.assertLess(local_pos, cmd_pos, "install.sh must prefer ~/.local/bin/agyis over stale PATH shims")

    def test_install_sh_help_and_dry_run(self) -> None:
        help_proc = subprocess.run(
            ["sh", str(INSTALL_SH), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for flag in ("--channel", "--version", "--archive", "--checksums", "--dry-run", "--no-surfaces", "--no-doctor", "--yes"):
            self.assertIn(flag, help_proc.stdout)

        dry_proc = subprocess.run(
            ["sh", str(INSTALL_SH), "--dry-run", "--channel", "stable"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(dry_proc.returncode, 0, dry_proc.stderr)
        self.assertIn("[dry-run]", dry_proc.stdout)
        self.assertIn("SHA256SUMS.txt", dry_proc.stdout)
        self.assertIn("uv tool install --force --python >=3.12", dry_proc.stdout)
        self.assertIn("install --global --all-surfaces", dry_proc.stdout)

        dry_dev = subprocess.run(
            ["sh", str(INSTALL_SH), "--dry-run", "--channel", "dev", "--no-surfaces", "--no-doctor"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(dry_dev.returncode, 0, dry_dev.stderr)
        self.assertIn("@develop", dry_dev.stdout)
        self.assertNotIn("--all-surfaces", dry_dev.stdout)
        self.assertNotIn("agyis doctor", dry_dev.stdout)

    def test_install_sh_rejects_missing_or_tampered_sha256_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wheel = tmp_path / "agyis_harness-2.2.0rc5-py3-none-any.whl"
            wheel.write_bytes(b"fake-wheel-payload-for-checksum-verification")
            good_digest = hashlib.sha256(wheel.read_bytes()).hexdigest()

            # 1. --archive without --checksums must fail closed
            no_sums = subprocess.run(
                ["sh", str(INSTALL_SH), "--dry-run", "--archive", str(wheel)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(no_sums.returncode, 0)
            self.assertIn("--checksums", no_sums.stderr)

            # 2. Tampered checksum must fail closed
            bad_sums = tmp_path / "SHA256SUMS.txt"
            bad_sums.write_text(f"{'0' * 64}  {wheel.name}\n", encoding="utf-8")
            tampered = subprocess.run(
                ["sh", INSTALL_SH.as_posix(), "--dry-run", "--archive", wheel.as_posix(), "--checksums", bad_sums.as_posix()],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(tampered.returncode, 0)
            self.assertIn("SHA-256 mismatch", tampered.stderr)

            # 3. Missing entry in SHA256SUMS.txt must fail closed
            missing_sums = tmp_path / "MISSING_SUMS.txt"
            missing_sums.write_text(f"{good_digest}  other_package-1.0.0-py3-none-any.whl\n", encoding="utf-8")
            missing = subprocess.run(
                ["sh", INSTALL_SH.as_posix(), "--dry-run", "--archive", wheel.as_posix(), "--checksums", missing_sums.as_posix()],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("Missing SHA-256 entry", missing.stderr)

            # 4. Valid SHA256SUMS.txt passes verification in --dry-run mode
            ok_sums = tmp_path / "OK_SUMS.txt"
            ok_sums.write_text(f"{good_digest}  {wheel.name}\n", encoding="utf-8")
            valid = subprocess.run(
                ["sh", INSTALL_SH.as_posix(), "--dry-run", "--archive", wheel.as_posix(), "--checksums", ok_sums.as_posix()],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertIn("Verified SHA-256", valid.stdout)

    def test_install_md_contract_completeness(self) -> None:
        self.assertTrue(INSTALL_MD.is_file(), "INSTALL.md must exist at repo root")
        text = INSTALL_MD.read_text(encoding="utf-8")
        for token in (
            AGENT_PROMPT,
            "install.sh",
            "agyis install --global --all-surfaces",
            "agyis doctor --json",
            "agyis onboard .",
            "agyis sync --service install",
            "agyis fleet onboard",
            "Reload Antigravity Desktop",
            "agyis uninstall",
            "uv tool uninstall agyis-harness",
        ):
            self.assertIn(token, text, f"INSTALL.md missing required token: {token}")

    def test_website_and_readme_quickstart_contract(self) -> None:
        site_html = WEBSITE_INDEX.read_text(encoding="utf-8")
        readme = README_MD.read_text(encoding="utf-8")

        # Agent & Terminal quickstart tabs and commands present on website
        self.assertIn('id="qs-tab-agent"', site_html)
        self.assertIn('id="qs-tab-terminal"', site_html)
        self.assertIn('aria-selected="true" focusgroupstart>Agent</button>', site_html)
        self.assertIn(AGENT_PROMPT, site_html)
        self.assertIn("https://kuasha420.github.io/agyis-harness/install.sh", site_html)
        self.assertNotIn("v2.2.0-rc2", site_html)

        # Ensure broken uv tool install + --wheel combo is gone from quickstart blocks
        broken_combo = re.compile(r"uv tool install[^\n]*\n[^\n]*--wheel")
        self.assertIsNone(broken_combo.search(site_html), "website/index.html contains broken uv tool install + --wheel combo")
        self.assertIsNone(broken_combo.search(readme), "README.md contains broken uv tool install + --wheel combo")

        # README quickstart has both options, platform table, and reload note
        self.assertIn(AGENT_PROMPT, readme)
        self.assertIn("https://kuasha420.github.io/agyis-harness/install.sh", readme)
        self.assertIn("Platform & Requirements", readme)
        self.assertIn("Reload Antigravity Desktop", readme)
        self.assertIn("com.agyis.upgrade", readme)

        # package.json ci:site points to tests/release/test_website_routes_and_sync.py
        pkg_text = PACKAGE_JSON.read_text(encoding="utf-8")
        self.assertIn("tests/release/test_website_routes_and_sync.py", pkg_text)


if __name__ == "__main__":
    unittest.main()
