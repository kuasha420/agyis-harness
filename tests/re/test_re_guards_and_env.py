# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness.re.guards, harness.re.env, and harness.utils.systemd."""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.re.env import (
    build_rea_subprocess_env,
    format_rea_shell_env_prefix,
    resolve_ghidra_project_vars,
)
from harness.re.guards import (
    LARGE_BINARY_THRESHOLD_BYTES,
    check_large_binary_preanalysis,
    dir_has_gpr,
    has_preanalyzed_gpr,
)
from harness.utils.systemd import (
    format_systemd_env,
    get_user_systemd_dir,
    is_transient_working_dir,
    quote_systemd_token,
    run_user_systemctl,
)

pytestmark = pytest.mark.unit


class TestReGuards(unittest.TestCase):
    def test_dir_has_gpr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(dir_has_gpr(None))
            self.assertFalse(dir_has_gpr(root / "missing"))
            ghidra_dir = root / "ghidra"
            ghidra_dir.mkdir()
            self.assertFalse(dir_has_gpr(ghidra_dir))
            (ghidra_dir / "sample.gpr").write_text("", encoding="utf-8")
            self.assertTrue(dir_has_gpr(ghidra_dir))

    def test_large_binary_preanalysis_without_and_with_gpr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            dr = ws / ".dirtyroom"
            bin_dir = dr / "binaries"
            bin_dir.mkdir(parents=True)
            big_bin = bin_dir / "huge.bin"
            with open(big_bin, "wb") as f:
                f.truncate(11 * 1024 * 1024)

            with patch.dict(os.environ, {"REA_GHIDRA_PROJECT_DIR": ""}, clear=False):
                msg = check_large_binary_preanalysis(
                    big_bin,
                    dirtyroom_root=dr,
                    workspace_dir=ws,
                    check_db=False,
                )
                self.assertIsNotNone(msg)
                self.assertIn("huge.bin", msg or "")
                self.assertIn("preanalyze", msg or "")

                ghidra_dir = dr / "ghidra"
                ghidra_dir.mkdir()
                (ghidra_dir / "huge.gpr").write_text("", encoding="utf-8")
                self.assertTrue(has_preanalyzed_gpr(big_bin, dirtyroom_root=dr, workspace_dir=ws, check_db=False))
                self.assertIsNone(
                    check_large_binary_preanalysis(
                        big_bin,
                        dirtyroom_root=dr,
                        workspace_dir=ws,
                        check_db=False,
                    )
                )

    def test_has_preanalyzed_gpr_via_env_file_and_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            dr = ws / "dirtyroom"
            dr.mkdir()
            ext_ghidra = ws / "ext_ghidra"
            ext_ghidra.mkdir()
            (ext_ghidra / "target.gpr").write_text("", encoding="utf-8")
            (dr / "dirtyroom.env").write_text(f'REA_GHIDRA_PROJECT_DIR="{ext_ghidra}"\n', encoding="utf-8")

            other_bin = ws / "other" / "target.exe"
            other_bin.parent.mkdir()
            other_bin.write_bytes(b"\x00")

            with patch.dict(os.environ, {"REA_GHIDRA_PROJECT_DIR": ""}, clear=False):
                self.assertTrue(has_preanalyzed_gpr(other_bin, dirtyroom_root=dr, workspace_dir=ws, check_db=False))

                sym_dir = dr / "symbols"
                sym_dir.mkdir()
                db_path = sym_dir / "dirtyroom.db"
                with closing(sqlite3.connect(str(db_path))) as conn, conn:
                    conn.execute("CREATE TABLE binaries (name TEXT)")
                    conn.execute("INSERT INTO binaries (name) VALUES (?)", ("mystery.bin",))
                    conn.commit()
                (ext_ghidra / "target.gpr").unlink()
                (ext_ghidra / "unrelated.gpr").write_text("", encoding="utf-8")
                mystery_bin = ws / "other" / "mystery.bin"
                mystery_bin.write_bytes(b"\x00")
                self.assertTrue(has_preanalyzed_gpr(mystery_bin, dirtyroom_root=dr, workspace_dir=ws, check_db=True))
                self.assertEqual(LARGE_BINARY_THRESHOLD_BYTES, 10 * 1024 * 1024)


class TestReEnv(unittest.TestCase):
    def test_resolve_and_build_rea_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dr = Path(tmp) / "dirtyroom"
            ghidra_dir = dr / "ghidra"
            ghidra_dir.mkdir(parents=True)
            gpr = ghidra_dir / "app.gpr"
            gpr.write_text("", encoding="utf-8")

            proj_vars = resolve_ghidra_project_vars(dr)
            self.assertEqual(proj_vars["REA_GHIDRA_PROJECT_DIR"], str(ghidra_dir))
            self.assertEqual(proj_vars["REA_GHIDRA_PROJECT_NAME"], "app")
            self.assertEqual(proj_vars["REA_GHIDRA_PROJECT_PATH"], str(gpr))

            env = build_rea_subprocess_env(
                dr,
                base_env={"REA_GHIDRA_PROGRAM_NAME": "stale.bin"},
                clear_program_name=True,
                include_mcp_schema_profiles=True,
            )
            self.assertNotIn("REA_GHIDRA_PROGRAM_NAME", env)
            self.assertEqual(env["AGYIS_DIRTYROOM"], str(dr))
            self.assertEqual(env["REA_GHIDRA_DIRECT_MOUNT"], "1")
            self.assertEqual(env["REA_MCP_INPUT_SCHEMA_PROFILE"], "full")
            self.assertEqual(env["REA_MCP_OUTPUT_SCHEMA_PROFILE"], "off")

            prefix = format_rea_shell_env_prefix(dr)
            self.assertIsNotNone(prefix)
            self.assertIn("REA_GHIDRA_PROJECT_NAME=app", prefix or "")
            self.assertIn("REA_GHIDRA_DIRECT_MOUNT=1", prefix or "")
            self.assertIsNone(format_rea_shell_env_prefix(None))


class TestSystemdHelpers(unittest.TestCase):
    def test_user_systemd_dir_and_formatting(self) -> None:
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg_cfg"}, clear=False):
            self.assertEqual(get_user_systemd_dir(), Path("/tmp/xdg_cfg/systemd/user"))
        self.assertEqual(get_user_systemd_dir("/custom/units"), Path("/custom/units"))

        self.assertEqual(quote_systemd_token(""), '""')
        self.assertEqual(quote_systemd_token("/usr/bin/agyis"), "/usr/bin/agyis")
        self.assertEqual(quote_systemd_token("/path with space/bin"), '"/path with space/bin"')
        self.assertEqual(format_systemd_env("FOO", "100% ok"), 'Environment="FOO=100%% ok"')

    def test_is_transient_working_dir(self) -> None:
        self.assertTrue(is_transient_working_dir(Path("/tmp/build")))
        self.assertTrue(is_transient_working_dir(Path("/home/u/.gemini/config/plugins/agyis")))
        self.assertTrue(is_transient_working_dir(Path("/home/u/repo/.venv/lib/site-packages")))
        self.assertFalse(is_transient_working_dir(Path("/home/u/Dev/agyis-harness")))

    def test_run_user_systemctl_missing_and_invocation(self) -> None:
        with patch("harness.utils.systemd.shutil.which", return_value=None):
            with self.assertRaises(FileNotFoundError):
                run_user_systemctl(["status"])

        fake_proc = subprocess.CompletedProcess(["systemctl", "--user", "daemon-reload"], 0, "", "")
        with (
            patch("harness.utils.systemd.shutil.which", return_value="/usr/bin/systemctl"),
            patch("harness.utils.systemd.subprocess.run", return_value=fake_proc) as mock_run,
        ):
            res = run_user_systemctl(["daemon-reload"], timeout=5.0)
            self.assertEqual(res.returncode, 0)
            mock_run.assert_called_once_with(
                ["systemctl", "--user", "daemon-reload"],
                capture_output=True,
                text=True,
                timeout=5.0,
            )


if __name__ == "__main__":
    unittest.main()
