# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification tests for Phase B guided 30s installation UX."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from tests._ci_timing import ci_budget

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
            timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
            def _to_sh_path(path: Path) -> str:
                raw = path.as_posix()
                if sys.platform == "win32" and len(raw) >= 3 and raw[1] == ":" and raw[2] == "/":
                    return f"/{raw[0].lower()}{raw[2:]}"
                return raw

            def _write_stub(path: Path, label: str) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f"#!/bin/sh\nprintf 'SELECTED=%s\\n' '{label}'\n", encoding="utf-8")
                path.chmod(0o755)

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                wheel = tmp_path / "agyis_harness-2.2.0rc5-py3-none-any.whl"
                wheel.write_bytes(b"hermetic-wheel-for-precedence-test")
                digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
                sums = tmp_path / "SHA256SUMS.txt"
                sums.write_text(f"{digest}  {wheel.name}\n", encoding="utf-8")

                uv_bin = tmp_path / "uv tool bin"
                xdg_bin = tmp_path / "xdg bin home"
                fake_home = tmp_path / "home with spaces"
                local_bin = fake_home / ".local" / "bin"
                stale_bin = tmp_path / "stale bin"
                stub_tools = tmp_path / "stub tools"

                _write_stub(stub_tools / "uv", "uv_stub")
                _write_stub(stale_bin / "agyis", "stale_path")
                _write_stub(local_bin / "agyis", "home_local_bin")
                _write_stub(xdg_bin / "agyis", "xdg_bin_home")
                _write_stub(uv_bin / "agyis", "uv_tool_bin")

                dir_shadow_uv = tmp_path / "uv dir shadow"
                (dir_shadow_uv / "agyis").mkdir(parents=True)
                (dir_shadow_uv / "agyis").chmod(0o755)

                base_path = os.environ.get("PATH", "")
                if sys.platform == "win32":
                    sh_path_prefix = f"{_to_sh_path(stub_tools)}:{_to_sh_path(stale_bin)}"
                    env_path = f"{sh_path_prefix}:{base_path}"
                else:
                    env_path = f"{stub_tools}:{stale_bin}:{base_path}"

                def _run_install(uv_tool_dir: Path | None, xdg_dir: Path | None, home_dir: Path) -> str:
                    env = os.environ.copy()
                    env["PATH"] = env_path
                    env["HOME"] = _to_sh_path(home_dir)
                    if uv_tool_dir is not None:
                        env["UV_TOOL_BIN_DIR"] = _to_sh_path(uv_tool_dir)
                    else:
                        env.pop("UV_TOOL_BIN_DIR", None)
                    if xdg_dir is not None:
                        env["XDG_BIN_HOME"] = _to_sh_path(xdg_dir)
                    else:
                        env.pop("XDG_BIN_HOME", None)
                    proc = subprocess.run(
                        [
                            "sh",
                            INSTALL_SH.as_posix(),
                            "--archive",
                            wheel.as_posix(),
                            "--checksums",
                            sums.as_posix(),
                            "--no-surfaces",
                            "--no-doctor",
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=ci_budget(15.0, ci_multiplier=4.0, win_multiplier=4.0),
                    )
                    self.assertEqual(proc.returncode, 0, msg=f"install.sh failed:\n{proc.stdout}\n{proc.stderr}")
                    return proc.stdout

                # 1. UV_TOOL_BIN_DIR beats XDG_BIN_HOME, HOME/.local/bin, and stale PATH shim (with spaces)
                self.assertIn("SELECTED=uv_tool_bin", _run_install(uv_bin, xdg_bin, fake_home))
                # 2. Executable directory named 'agyis' in UV_TOOL_BIN_DIR is rejected and falls through to XDG_BIN_HOME
                self.assertIn("SELECTED=xdg_bin_home", _run_install(dir_shadow_uv, xdg_bin, fake_home))
                # 3. XDG_BIN_HOME unset falls through to HOME/.local/bin
                self.assertIn("SELECTED=home_local_bin", _run_install(dir_shadow_uv, None, fake_home))
                # 4. HOME/.local/bin absent falls through to stale PATH shim
                empty_home = tmp_path / "empty home"
                empty_home.mkdir()
                self.assertIn("SELECTED=stale_path", _run_install(dir_shadow_uv, None, empty_home))

    def test_install_sh_help_and_dry_run(self) -> None:
        help_proc = subprocess.run(
            ["sh", str(INSTALL_SH), "--help"],
            capture_output=True,
            text=True,
            timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
        )
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for flag in ("--channel", "--version", "--archive", "--checksums", "--dry-run", "--no-surfaces", "--no-doctor", "--yes"):
            self.assertIn(flag, help_proc.stdout)

        dry_proc = subprocess.run(
            ["sh", str(INSTALL_SH), "--dry-run", "--channel", "stable"],
            capture_output=True,
            text=True,
            timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
            timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
                timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
                timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
                timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
                timeout=ci_budget(10.0, ci_multiplier=4.0, win_multiplier=4.0),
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
