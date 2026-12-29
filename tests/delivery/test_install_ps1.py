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
INSTALL_MD = REPO_ROOT / "INSTALL.md"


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
            "$Version",
            "$Repo",
            "$SkipPath",
        ):
            self.assertIn(param, text, f"Missing required parameter {param}")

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

    def test_install_md_documents_windows_section(self) -> None:
        md = INSTALL_MD.read_text(encoding="utf-8")
        self.assertIn("install.ps1", md)
        self.assertIn("Developer Mode", md)
        self.assertIn("-DryRun", md)
        self.assertIn("-SkipPath", md)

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
        for token in ("-DryRun", "-Dev", "-Copy", "-Symlink", "-AllSurfaces", "-Version", "-Repo", "-SkipPath"):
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
        self.assertIn("agyis install --global --copy --all-surfaces", dry_proc.stdout)
        self.assertIn("[dry-run] Done (no changes made).", dry_proc.stdout)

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
