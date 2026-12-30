# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for the native Windows PowerShell installer (install.ps1)."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_PS1 = REPO_ROOT / "install.ps1"
WEBSITE_INSTALL_PS1 = REPO_ROOT / "website" / "install.ps1"
INSTALL_MD = REPO_ROOT / "INSTALL.md"
UTF8_BOM = b"\xef\xbb\xbf"
HOSTED_PS1_URL = "https://kuasha420.github.io/agyis-harness/install.ps1"


def _find_powershell() -> str | None:
    for candidate in ("powershell", "pwsh"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


class TestInstallPs1(unittest.TestCase):
    """Validates install.ps1 contract, safety invariants, AST parsing, and dry-run CLI behavior."""

    def test_script_exists_and_declares_required_params(self) -> None:
        self.assertTrue(INSTALL_PS1.is_file(), f"Missing {INSTALL_PS1}")
        text = INSTALL_PS1.read_text(encoding="utf-8")
        self.assertIn("SPDX-License-Identifier: Apache-2.0", text)
        for param in (
            "$Help",
            "$DryRun",
            "$Dev",
            "$Copy",
            "$Symlink",
            "$AllSurfaces",
            "$Channel",
            "$Version",
            "$Repo",
            "$SkipPath",
            "$Yes",
        ):
            self.assertIn(param, text, f"Missing required parameter {param}")
        self.assertIn(f"# Served at: {HOSTED_PS1_URL}", text)

        with self.subTest("website_mirror_byte_identical_utf8_bom_and_lf"):
            self.assertTrue(WEBSITE_INSTALL_PS1.is_file(), f"Missing {WEBSITE_INSTALL_PS1}")
            root_bytes = INSTALL_PS1.read_bytes()
            site_bytes = WEBSITE_INSTALL_PS1.read_bytes()
            self.assertEqual(root_bytes, site_bytes, "website/install.ps1 must be byte-identical to install.ps1")
            self.assertTrue(root_bytes.startswith(UTF8_BOM), "install.ps1 must preserve UTF-8 BOM")
            self.assertNotIn(b"\r\n", root_bytes, "install.ps1 must use LF line endings")

    def test_safety_and_ps51_compat_invariants(self) -> None:
        text = INSTALL_PS1.read_text(encoding="utf-8")
        code_lines = [
            line for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        code = "\n".join(code_lines)

        # Zero Machine/HKLM PATH edits (zero admin required).
        self.assertNotRegex(code, r"HKLM:|HKEY_LOCAL_MACHINE|LocalMachine")
        self.assertNotRegex(code, r"SetEnvironmentVariable\([^)]*'Machine'")
        self.assertIn("'User'", code)
        self.assertIn("SetEnvironmentVariable", code)

        # Respects AGYIS_SKIP_CONFIG_JSON_WRITE and never hand-edits config.json.
        self.assertIn("AGYIS_SKIP_CONFIG_JSON_WRITE", code)
        self.assertNotRegex(code, r"Set-Content[^\n]*config\.json")
        self.assertNotRegex(code, r"Out-File[^\n]*config\.json")

        # Enforces HTTPS & SHA-256 verification.
        self.assertIn("Assert-HttpsUrl", code)
        self.assertIn("SHA256SUMS.txt", code)
        self.assertIn("Get-FileHash", code)

        # Avoid PS7-only syntax operators (&&, ||, ??).
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            self.assertNotRegex(line, r"\s&&\s", f"PS7-only '&&' found on line {line_no}")
            self.assertNotRegex(line, r"\s\|\|\s", f"PS7-only '||' found on line {line_no}")
            self.assertNotRegex(line, r"\s\?\?\s", f"PS7-only '??' found on line {line_no}")

        # Verify Scoop and winget fallback hints are present.
        self.assertIn("scoop install uv", text)
        self.assertIn("winget install", text)

        with self.subTest("channel_parity_contract"):
            self.assertRegex(text, r"\[ValidateSet\(\s*'stable'\s*,\s*'rc'\s*,\s*'dev'\s*\)\]")
            self.assertIn("[string]$Channel = 'stable'", text)
            self.assertIn("/releases/latest", text)
            self.assertIn("/releases?per_page=30", text)
            self.assertIn(".git@develop", text)
            self.assertIn("Select-VerifiedWheelAssets", text)
            self.assertIn("-Channel <name>", text)
            self.assertIn("channel=dev", text)
            self.assertIn("channel: \" + $Channel", text)
            self.assertIn("fetch latest '\" + $Channel + \"' release", text)
            self.assertNotRegex(code, r"\b(?:iex|Invoke-Expression)\b")

    def test_install_md_documents_windows_section(self) -> None:
        md = INSTALL_MD.read_text(encoding="utf-8")
        self.assertIn("install.ps1", md)
        self.assertIn(HOSTED_PS1_URL, md)
        self.assertIn("Developer Mode", md)
        self.assertIn("-Channel rc", md)
        self.assertIn("-Yes", md)
        self.assertIn("-DryRun", md)
        self.assertIn("-SkipPath", md)
        self.assertIn("-ExecutionPolicy Bypass", md)
        self.assertNotIn("v2.2.0-rc5", md)
        self.assertNotRegex(md, r"\b(?:iex|Invoke-Expression)\b")

    def test_powershell_ast_parse_has_zero_errors(self) -> None:
        ps = _find_powershell()
        if not ps:
            self.skipTest("PowerShell runtime not available on this host")
        escaped = str(INSTALL_PS1).replace("'", "''")
        cmd = (
            "$tokens = $null; $errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped}', [ref]$tokens, [ref]$errors); "
            "if ($errors -and $errors.Count -gt 0) { "
            "$errors | ForEach-Object { Write-Error $_.ToString() }; exit 1 "
            "}"
        )
        proc = subprocess.run(
            [ps, "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Parse errors:\n{proc.stdout}\n{proc.stderr}")

    @unittest.skipUnless(sys.platform == "win32", "install.ps1 CLI execution targets Windows PowerShell")  # agyis: no-smell SM006
    def test_powershell_help_and_dry_run_flags(self) -> None:
        ps = _find_powershell()
        if not ps:
            self.skipTest("PowerShell runtime not available on this host")

        help_proc = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1), "-Help"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(help_proc.returncode, 0, msg=help_proc.stderr)
        for token in ("-DryRun", "-Dev", "-Copy", "-Symlink", "-AllSurfaces", "-Channel", "-Version", "-Repo", "-SkipPath"):
            self.assertIn(token, help_proc.stdout)

        dry_proc = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1), "-DryRun"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(dry_proc.returncode, 0, msg=dry_proc.stderr)
        self.assertIn("mode: copy", dry_proc.stdout)
        self.assertIn("channel: stable", dry_proc.stdout)
        self.assertIn("agyis install --global --copy --all-surfaces", dry_proc.stdout)
        self.assertIn("[dry-run] Done (no changes made).", dry_proc.stdout)

        rc_proc = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1), "-DryRun", "-Channel", "rc"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(rc_proc.returncode, 0, msg=rc_proc.stderr)
        self.assertIn("channel: rc", rc_proc.stdout)
        self.assertIn("latest 'rc' release", rc_proc.stdout)

        chan_dev_proc = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1), "-DryRun", "-Channel", "dev"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(chan_dev_proc.returncode, 0, msg=chan_dev_proc.stderr)
        self.assertIn("channel: dev", chan_dev_proc.stdout)
        self.assertIn(".git@develop", chan_dev_proc.stdout)

        dev_proc = subprocess.run(
            [
                ps, "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(INSTALL_PS1), "-DryRun", "-Dev", "-Symlink", "-SkipPath",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(dev_proc.returncode, 0, msg=dev_proc.stderr)
        self.assertIn("mode: symlink", dev_proc.stdout)
        self.assertIn("--editable", dev_proc.stdout)
        self.assertIn("agyis install --global --symlink --all-surfaces", dev_proc.stdout)
        self.assertIn("Skipping User PATH update (-SkipPath).", dev_proc.stdout)

        conflict_proc = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALL_PS1), "-DryRun", "-Copy", "-Symlink"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertNotEqual(conflict_proc.returncode, 0)
        self.assertIn("Cannot specify both -Copy and -Symlink", conflict_proc.stdout + conflict_proc.stderr)


if __name__ == "__main__":
    unittest.main()
