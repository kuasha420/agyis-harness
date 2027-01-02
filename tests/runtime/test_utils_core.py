# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for pure-stdlib harness/utils/{context,state,theme,sqlite,git}.py."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.utils import context, git, sqlite as sqlite_util, state, theme

import pytest
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestUtilsContext(unittest.TestCase):
    """Tests for get_config_dir and get_active_app_data_dir precedence."""

    def test_get_config_dir_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            explicit = tmp_p / "explicit"
            env_agyis = tmp_p / "env_agyis"
            env_psl = tmp_p / "env_psl"
            plugins_nested = tmp_p / "cfg_root" / "plugins" / "agyis-harness"
            plugins_flat = tmp_p / "flat_root" / "myplugins"

            with patch.dict(
                os.environ,
                {
                    "AGYIS_CONFIG_DIR": str(env_agyis),
                    "PSL_CONFIG_DIR": str(env_psl),
                    "AGYIS_PLUGINS_DIR": str(plugins_nested),
                },
                clear=False,
            ):
                self.assertEqual(context.get_config_dir(explicit), explicit.resolve())
                self.assertEqual(context.get_config_dir(), env_agyis.resolve())

            with patch.dict(
                os.environ,
                {"AGYIS_CONFIG_DIR": "", "PSL_CONFIG_DIR": str(env_psl)},
                clear=False,
            ):
                self.assertNotEqual(context.get_config_dir(), env_psl.resolve())

            with patch.dict(
                os.environ,
                {
                    "AGYIS_CONFIG_DIR": "",
                    "AGYIS_PLUGINS_DIR": str(plugins_nested),
                },
                clear=False,
            ):
                self.assertEqual(
                    context.get_config_dir(respect_plugins_env=True),
                    (tmp_p / "cfg_root").resolve(),
                )
                self.assertEqual(
                    context.get_config_dir(respect_plugins_env=False),
                    (Path.home() / ".gemini" / "config").resolve(),
                )

            with patch.dict(
                os.environ,
                {
                    "AGYIS_CONFIG_DIR": "",
                    "AGYIS_PLUGINS_DIR": str(plugins_flat),
                },
                clear=False,
            ):
                self.assertEqual(
                    context.get_config_dir(respect_plugins_env=True),
                    (tmp_p / "flat_root" / "config").resolve(),
                )

    def test_get_active_app_data_dir_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            brain_dir = tmp_p / "app_root" / "brain"
            with patch.dict(
                os.environ,
                {"ANTIGRAVITY_APP_DATA_DIR": "", "ANTIGRAVITY_BRAIN_DIR": str(brain_dir)},
                clear=False,
            ):
                self.assertEqual(context.get_active_app_data_dir(check_brain_env=True), brain_dir.parent)
                self.assertEqual(
                    context.get_active_app_data_dir(check_brain_env=False, fallback_cli=False),
                    Path.home() / ".gemini" / "antigravity",
                )


class TestUtilsState(unittest.TestCase):
    """Tests for atomic_write_bytes/text/json and utc_now_iso."""

    def test_atomic_write_bytes_mode_preserve_and_symlink_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            target = tmp_p / "secret.json"
            state.atomic_write_json(
                target,
                {"a": 1},
                indent=2,
                trailing_newline=True,
                mode=0o600,
            )
            if os.name != "nt":
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertTrue(target.read_text(encoding="utf-8").endswith("\n"))
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1})

            target.chmod(0o640)
            state.atomic_write_text(target, "updated", preserve_mode=True)
            if os.name != "nt":
                self.assertEqual(target.stat().st_mode & 0o777, 0o640)
            self.assertEqual(target.read_text(encoding="utf-8"), "updated")

            link = tmp_p / "link.txt"
            symlink_or_skip(self, link, target)
            with self.assertRaises(OSError):
                state.atomic_write_bytes(link, b"nope", reject_symlink=True)
            self.assertEqual(target.read_text(encoding="utf-8"), "updated")

    def test_utc_now_iso(self):
        full = state.utc_now_iso()
        trimmed = state.utc_now_iso(strip_microseconds=True)
        self.assertTrue(full.endswith("Z"))
        self.assertTrue(trimmed.endswith("Z"))
        self.assertNotIn(".", trimmed)


class TestUtilsTheme(unittest.TestCase):
    """Tests for fg_escape and emit_cli_error."""

    def test_fg_escape_bare_sequences(self):
        tc = theme.fg_escape("fail", truecolor=True)
        c256 = theme.fg_escape("fail", truecolor=False)
        self.assertEqual(tc, "\033[38;2;255;107;107m")
        self.assertEqual(c256, "\033[38;5;203m")
        self.assertNotIn("1;", tc)

    def test_emit_cli_error_json_and_text(self):
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with patch("sys.stdout", out_buf):
            theme.emit_cli_error("boom", is_json=True, code=42)
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload, {"success": False, "status": "error", "error": "boom", "code": 42})

        out_buf2 = io.StringIO()
        with patch("sys.stdout", out_buf2):
            theme.emit_cli_error("bad", is_json=True, status=None)
        self.assertEqual(json.loads(out_buf2.getvalue()), {"success": False, "error": "bad"})

        with patch("sys.stderr", err_buf):
            theme.emit_cli_error("oops", is_json=False, prefix_error=True)
        self.assertIn("Error: oops", theme.strip_ansi(err_buf.getvalue()))


class TestUtilsSqlite(unittest.TestCase):
    """Tests for get_db_connection and open_readonly_sqlite."""

    def test_write_and_readonly_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            conn = sqlite_util.get_db_connection(db_path, row_factory=True)
            try:
                conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
                conn.execute("INSERT INTO t (id, name) VALUES (1, 'ok')")
                conn.commit()
            finally:
                conn.close()

            ro = sqlite_util.open_readonly_sqlite(db_path, timeout=0.5, row_factory=False)
            try:
                row = ro.execute("SELECT name FROM t WHERE id = 1").fetchone()
                self.assertEqual(row, ("ok",))
                with self.assertRaises(sqlite3.OperationalError):
                    ro.execute("INSERT INTO t (id, name) VALUES (2, 'fail')")
            finally:
                ro.close()

            # Real -wal TOCTOU race reproduction and non-synthetic immutable URI semantics
            resolved_db = db_path.resolve()
            resolved_wal = Path(f"{resolved_db}-wal")
            real_stat = Path.stat
            real_access = os.access
            real_connect = sqlite3.connect
            seen_uris: list[str] = []

            def _record_connect(target, *args, **kwargs):
                seen_uris.append(str(target))
                return real_connect(target, *args, **kwargs)

            def _fake_ro_access(path, mode, *args, **kwargs):
                if Path(path) == resolved_db and mode == os.W_OK:
                    return False
                return real_access(path, mode, *args, **kwargs)

            # 1) Real -wal file exists when exists() runs, then disappears before stat() completes
            resolved_wal.write_bytes(b"wal")
            wal_unlinked = False

            def _toctou_wal_stat(self_path: Path, *args, **kwargs):
                nonlocal wal_unlinked
                if self_path == resolved_wal and not wal_unlinked:
                    wal_unlinked = True
                    resolved_wal.unlink(missing_ok=True)
                    raise FileNotFoundError(2, "No such file or directory", str(self_path))
                return real_stat(self_path, *args, **kwargs)

            with (
                patch.object(Path, "stat", _toctou_wal_stat),
                patch("os.access", side_effect=_fake_ro_access),
                patch("sqlite3.connect", side_effect=_record_connect),
            ):
                ro_toctou = sqlite_util.get_db_connection(db_path, read_only=True, row_factory=False)
                try:
                    self.assertEqual(ro_toctou.execute("SELECT name FROM t WHERE id = 1").fetchone(), ("ok",))
                finally:
                    ro_toctou.close()
            self.assertTrue(wal_unlinked)
            self.assertTrue(seen_uris[-1].endswith("?mode=ro&immutable=1"))

            # 2) Real 0-byte -wal file + unwritable DB (mode 0o644, os.access W_OK=False) -> immutable=1
            resolved_wal.write_bytes(b"")
            try:
                with (
                    patch("os.access", side_effect=_fake_ro_access),
                    patch("sqlite3.connect", side_effect=_record_connect),
                ):
                    ro_empty = sqlite_util.get_db_connection(db_path, read_only=True, row_factory=False)
                    try:
                        self.assertEqual(ro_empty.execute("SELECT name FROM t WHERE id = 1").fetchone(), ("ok",))
                    finally:
                        ro_empty.close()
                self.assertTrue(seen_uris[-1].endswith("?mode=ro&immutable=1"))
            finally:
                resolved_wal.unlink(missing_ok=True)

            # 3) Real non-empty -wal file from an open WAL writer + unwritable DB -> MUST NOT set immutable=1
            writer = sqlite_util.get_db_connection(db_path, row_factory=False)
            try:
                writer.execute("INSERT INTO t (id, name) VALUES (2, 'wal')")
                writer.commit()
                self.assertTrue(resolved_wal.exists())
                self.assertGreater(resolved_wal.stat().st_size, 0)
                with (
                    patch("os.access", side_effect=_fake_ro_access),
                    patch("sqlite3.connect", side_effect=_record_connect),
                ):
                    ro_wal = sqlite_util.get_db_connection(db_path, read_only=True, row_factory=False)
                    try:
                        self.assertEqual(ro_wal.execute("SELECT name FROM t WHERE id = 2").fetchone(), ("wal",))
                    finally:
                        ro_wal.close()
                self.assertTrue(seen_uris[-1].endswith("?mode=ro"))
            finally:
                writer.close()

            # 4) Missing DB path where resolved.stat() raises FileNotFoundError -> OperationalError (not FileNotFoundError)
            missing_db = Path(tmp) / "missing.db"
            with self.assertRaises(sqlite3.OperationalError):
                sqlite_util.get_db_connection(missing_db, read_only=True, row_factory=False)


class TestUtilsGit(unittest.TestCase):
    """Tests for find_git_root, run_git, and run_git_stdout."""

    def test_find_git_root_and_dummy_completed_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / ".git").mkdir()
            nested = root / "a" / "b"
            nested.mkdir(parents=True)
            self.assertEqual(git.find_git_root(nested), root)

        class _DummyCompleted:
            stdout = "  main \n"

        with patch("subprocess.run", return_value=_DummyCompleted()):
            self.assertEqual(git.run_git_stdout(["branch", "--show-current"]), "main")

        with patch("subprocess.run", side_effect=subprocess.SubprocessError("fail")):
            self.assertIsNone(git.run_git(["status"]))
            self.assertIsNone(git.run_git_stdout(["status"]))


if __name__ == "__main__":
    unittest.main()
