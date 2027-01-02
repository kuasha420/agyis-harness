# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for P1-2 Single Canonical XDG telemetry.db Unification:
- resolve_db_path() ignores repo/plugin/CWD data/telemetry.db
- discover_split_brain_dbs() detects non-symlink copies and ignores symlinks
- merge_telemetry_dbs() is lossless and idempotent across 3 divergent synthetic DBs
- doctor split-brain & hub capability checks (strictly offline/hermetic)
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit

from harness.runtime import doctor
from harness.telemetry import config, migrate_db
from harness.telemetry.schema import init_db


def _create_db(path: Path, *, legacy_tool_calls: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    if legacy_tool_calls:
        conn.executescript(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                start_time TEXT,
                end_time TEXT,
                total_steps INTEGER,
                model TEXT,
                workspace_path TEXT,
                tool_call_count INTEGER
            );
            CREATE TABLE steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                step_index INTEGER,
                step_type TEXT,
                content_snippet TEXT
            );
            CREATE TABLE tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                step_index INTEGER,
                result_step_index INTEGER,
                tool_name TEXT,
                arguments_json TEXT,
                arguments_snippet TEXT,
                status TEXT
            );
            CREATE TABLE user_interventions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                step_index INTEGER,
                prompt_text TEXT
            );
            """
        )
    else:
        init_db(conn)
    return conn


class TestResolveDbPathCanonicalXdg(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "xdg_state"
        self.state_dir.mkdir()
        self.env_patch = patch.dict(
            os.environ,
            {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=False,
        )
        self.env_patch.start()
        os.environ.pop("AGYIS_TELEMETRY_DB", None)
        os.environ.pop("AGYIS_DATA_DIR", None)
        os.environ.pop("PSL_TELEMETRY_DB", None)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_ignores_repo_and_plugin_and_cwd_dbs(self) -> None:
        fake_repo = self.root / "repo"
        (fake_repo / "data").mkdir(parents=True)
        (fake_repo / "data" / "telemetry.db").touch()
        (fake_repo / ".git").mkdir()

        fake_plugin = self.root / "home" / ".gemini" / "config" / "plugins" / "agyis-harness" / "data"
        fake_plugin.mkdir(parents=True)
        (fake_plugin / "telemetry.db").touch()

        expected_xdg = (self.state_dir / "telemetry.db").resolve()
        with patch.object(config, "REPO_ROOT", fake_repo), \
             patch("pathlib.Path.cwd", return_value=fake_repo), \
             patch("pathlib.Path.home", return_value=self.root / "home"):
            resolved = config.resolve_db_path(must_exist=False)
            self.assertEqual(resolved, expected_xdg)

            # Even when must_exist=True, raises FileNotFoundError pointing at canonical XDG DB.
            with self.assertRaises(FileNotFoundError) as ctx:
                config.resolve_db_path(must_exist=True)
            self.assertIn(str(expected_xdg), str(ctx.exception))

    def test_explicit_and_env_override_win_but_psl_env_ignored(self) -> None:
        explicit = self.root / "explicit.db"
        env_db = self.root / "env.db"
        psl_db = self.root / "psl.db"

        with patch.dict(
            os.environ,
            {"AGYIS_TELEMETRY_DB": str(env_db), "PSL_TELEMETRY_DB": str(psl_db)},
            clear=False,
        ):
            self.assertEqual(config.resolve_db_path(explicit), explicit.resolve())
            self.assertEqual(config.resolve_db_path(), env_db.resolve())

        with patch.dict(os.environ, {"PSL_TELEMETRY_DB": str(psl_db)}, clear=False):
            os.environ.pop("AGYIS_TELEMETRY_DB", None)
            self.assertEqual(config.resolve_db_path(), (self.state_dir / "telemetry.db").resolve())


class TestSplitBrainDiscoveryAndMerge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.canonical = self.home / ".local" / "share" / "agyis" / "telemetry.db"
        self.canonical.parent.mkdir(parents=True, exist_ok=True)
        self.repo_db = self.home / "Dev" / "agyis-harness" / "data" / "telemetry.db"
        self.plugin_db = self.home / ".gemini" / "config" / "plugins" / "agyis-harness" / "data" / "telemetry.db"
        self.alt_repo = self.root / "other-checkout"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_discover_finds_divergent_and_ignores_symlink_to_canonical(self) -> None:
        self.canonical.touch()
        self.repo_db.parent.mkdir(parents=True, exist_ok=True)
        self.repo_db.touch()
        self.plugin_db.parent.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(self, self.plugin_db, self.canonical)

        with patch("pathlib.Path.home", return_value=self.home), \
             patch.object(migrate_db, "REPO_ROOT", self.alt_repo):
            found = migrate_db.discover_split_brain_dbs(canonical_path=self.canonical)
            self.assertEqual(found, [self.repo_db.resolve()])

    def test_lossless_idempotent_merge_across_three_divergent_dbs(self) -> None:
        # DB 1 (canonical target)
        c1 = _create_db(self.canonical)
        c1.execute(
            "INSERT INTO sessions (session_id, start_time, end_time, total_steps, total_input_tokens, model, origin_developer, origin_machine, local_dirty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s-shared", "2026-12-01T10:00:00Z", "2026-12-01T10:10:00Z", 1, 500, "model-a", "local", None, 0),
        )
        c1.execute(
            "INSERT INTO sessions (session_id, start_time, end_time, total_steps, origin_machine) VALUES (?, ?, ?, ?, ?)",
            ("s-canon-only", "2026-12-01T08:00:00Z", "2026-12-01T08:05:00Z", 5, "desktop"),
        )
        c1.execute(
            "INSERT INTO steps (session_id, step_index, step_type, content_snippet) VALUES (?, ?, ?, ?)",
            ("s-shared", 1, "USER", "hello"),
        )
        from harness.telemetry.integrity_dedup import compute_canonical_args_hash

        c1.execute(
            "INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, status, canonical_args_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s-shared", 2, 3, "run_command", '{"cmd":"ls"}', "SUCCESS", compute_canonical_args_hash('{"cmd":"ls"}', None)),
        )
        c1.execute(
            "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) VALUES (?, ?, ?, ?)",
            ("global", "2026-12-01T12:00:00Z", 100, "2026-12-01T12:00:00Z"),
        )
        c1.commit()
        c1.close()

        # DB 2 (repo checkout DB — newer counts/metadata + extra session + lower watermark)
        c2 = _create_db(self.repo_db)
        c2.execute(
            "INSERT INTO sessions (session_id, start_time, end_time, total_steps, total_input_tokens, origin_developer, origin_machine, parent_conversation_id, local_dirty) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s-shared", "2026-12-01T09:55:00Z", "2026-12-01T10:30:00Z", 2, 1200, "remote-user", "laptop", "parent-1", 1),
        )
        c2.execute(
            "INSERT INTO sessions (session_id, start_time, end_time, total_steps, origin_machine) VALUES (?, ?, ?, ?, ?)",
            ("s-repo-only", "2026-12-02T09:00:00Z", "2026-12-02T09:10:00Z", 7, "laptop"),
        )
        c2.execute(
            "INSERT INTO steps (session_id, step_index, step_type, content_snippet) VALUES (?, ?, ?, ?)",
            ("s-shared", 1, "USER", "hello-dup"),
        )
        c2.execute(
            "INSERT INTO steps (session_id, step_index, step_type, content_snippet) VALUES (?, ?, ?, ?)",
            ("s-shared", 2, "MODEL", "world"),
        )
        c2.execute(
            "INSERT INTO user_interventions (session_id, step_index, prompt_text) VALUES (?, ?, ?)",
            ("s-repo-only", 3, "keep going"),
        )
        c2.execute(
            "INSERT INTO sync_watermarks (scope_key, last_synced_at, last_server_seq, updated_at) VALUES (?, ?, ?, ?)",
            ("global", "2026-12-01T11:00:00Z", 60, "2026-12-01T12:30:00Z"),
        )
        c2.commit()
        c2.close()

        # DB 3 (legacy plugin DB — older schema missing canonical_args_hash & origin_machine)
        c3 = _create_db(self.plugin_db, legacy_tool_calls=True)
        c3.execute(
            "INSERT INTO sessions (session_id, start_time, end_time, total_steps, model, tool_call_count) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("s-plugin-only", "2026-12-03T07:00:00Z", "2026-12-03T07:20:00Z", 12, "model-legacy", 1),
        )
        # Duplicate tool call of s-shared step 2 with identical args JSON
        c3.execute(
            "INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("s-shared", 2, 3, "run_command", '{"cmd":"ls"}', "SUCCESS"),
        )
        # Distinct tool call
        c3.execute(
            "INSERT INTO tool_calls (session_id, step_index, result_step_index, tool_name, arguments_json, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("s-plugin-only", 4, 5, "read_file", '{"Path":"a.py"}', "SUCCESS"),
        )
        c3.commit()
        c3.close()

        # 1. Dry-run does not mutate target or create backup.
        dry = migrate_db.merge_telemetry_dbs([self.repo_db, self.plugin_db], self.canonical, dry_run=True, backup=True)
        self.assertTrue(dry["dry_run"])
        self.assertIsNone(dry["backup_path"])
        self.assertEqual(dry["sessions_inserted"], 2)
        self.assertEqual(dry["sessions_updated"], 1)
        self.assertEqual(dry["steps_inserted"], 1)
        self.assertEqual(dry["tool_calls_inserted"], 1)
        self.assertEqual(dry["interventions_inserted"], 1)

        # Confirm target untouched
        check_pre = sqlite3.connect(str(self.canonical))
        self.assertEqual(check_pre.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 2)
        check_pre.close()

        # 2. Real merge creates backup, preserves sources, and merges losslessly.
        res = migrate_db.merge_telemetry_dbs([self.repo_db, self.plugin_db], self.canonical, dry_run=False, backup=True)
        self.assertIsNotNone(res["backup_path"])
        self.assertTrue(Path(res["backup_path"]).is_file())
        self.assertTrue(self.repo_db.is_file())
        self.assertTrue(self.plugin_db.is_file())
        self.assertEqual(res["sessions_inserted"], 2)
        self.assertEqual(res["sessions_updated"], 1)
        self.assertEqual(res["steps_inserted"], 1)
        self.assertEqual(res["tool_calls_inserted"], 1)
        self.assertEqual(res["interventions_inserted"], 1)

        conn = sqlite3.connect(str(self.canonical))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 4)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM steps").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM user_interventions").fetchone()[0], 1)

        shared = conn.execute(
            "SELECT start_time, end_time, total_steps, total_input_tokens, origin_developer, origin_machine, parent_conversation_id, local_dirty "
            "FROM sessions WHERE session_id='s-shared'"
        ).fetchone()
        self.assertEqual(shared, ("2026-12-01T09:55:00Z", "2026-12-01T10:30:00Z", 2, 1200, "local", "laptop", "parent-1", 1))

        # Watermark merged conservatively (MIN seq & synced_at)
        wm = conn.execute(
            "SELECT last_synced_at, last_server_seq, updated_at FROM sync_watermarks WHERE scope_key='global'"
        ).fetchone()
        self.assertEqual(wm, ("2026-12-01T11:00:00Z", 60, "2026-12-01T12:30:00Z"))
        conn.close()

        # 3. Re-run is strictly idempotent.
        rerun = migrate_db.merge_telemetry_dbs([self.repo_db, self.plugin_db], self.canonical, dry_run=False, backup=False)
        self.assertEqual(rerun["sessions_inserted"], 0)
        self.assertEqual(rerun["sessions_updated"], 0)
        self.assertEqual(rerun["steps_inserted"], 0)
        self.assertEqual(rerun["tool_calls_inserted"], 0)
        self.assertEqual(rerun["interventions_inserted"], 0)
        self.assertEqual(rerun["watermarks_merged"], 0)

        # 4. CLI entrypoint returns 0 and emits valid JSON.
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc = migrate_db.main(["--target", str(self.canonical), "--source", str(self.repo_db), "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["sessions_inserted"], 0)


class TestDoctorSplitBrainAndHubChecks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.env_patch = patch.dict(
            os.environ,
            {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=False,
        )
        self.env_patch.start()
        os.environ.pop("AGYIS_TELEMETRY_DB", None)
        os.environ.pop("AGYIS_SYNC_ENDPOINT", None)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_split_brain_warning_and_ok(self) -> None:
        canon = self.state_dir / "telemetry.db"
        canon.touch()
        fake_ws = self.root / "ws"
        div_db = fake_ws / "data" / "telemetry.db"
        div_db.parent.mkdir(parents=True)
        div_db.touch()

        with patch("pathlib.Path.home", return_value=self.root / "home"), \
             patch.object(migrate_db, "REPO_ROOT", self.root / "no-repo"):
            warn = doctor.check_telemetry_db_split_brain(workspace_root=fake_ws)
            self.assertEqual(warn["status"], "WARNING")
            self.assertIn("python3 -m harness.telemetry.migrate_db", warn["remediation"])

            # Replace divergent copy with symlink to canonical -> OK
            div_db.unlink()
            symlink_or_skip(self, div_db, canon)
            ok = doctor.check_telemetry_db_split_brain(workspace_root=fake_ws)
            self.assertEqual(ok["status"], "OK")

    def test_hub_capability_check_offline_safe_and_verdicts(self) -> None:
        # Strictly skipped in hermetic state dir without explicit endpoint.
        skipped = doctor.check_telemetry_hub_capabilities()
        self.assertEqual(skipped["status"], "SKIPPED")

        def _fake_resp(data: dict) -> MagicMock:
            m = MagicMock()
            m.__enter__.return_value = m
            m.read.return_value = json.dumps(data).encode("utf-8")
            return m

        with patch("urllib.request.urlopen", return_value=_fake_resp({"status": "ok", "schema_version": 1})):
            warn = doctor.check_telemetry_hub_capabilities(endpoint="https://hub.example")
            self.assertEqual(warn["status"], "WARNING")
            self.assertIn("schema_version>=2", warn["details"])
            self.assertIn("server_seq_cursor", warn["details"])

        with patch(
            "urllib.request.urlopen",
            return_value=_fake_resp({"status": "ok", "schema_version": 2, "server_seq_cursor": True}),
        ):
            ok = doctor.check_telemetry_hub_capabilities(endpoint="https://hub.example")
            self.assertEqual(ok["status"], "OK")

        # Real v2 server /api/v1/health returns capabilities as a list of strings.
        with patch(
            "urllib.request.urlopen",
            return_value=_fake_resp(
                {
                    "status": "ok",
                    "schema_version": 2,
                    "capabilities": ["adr030_additive_columns", "server_seq_cursor", "subagent_lineage"],
                }
            ),
        ):
            ok_list = doctor.check_telemetry_hub_capabilities(endpoint="https://hub.example")
            self.assertEqual(ok_list["status"], "OK")
            self.assertTrue(ok_list["server_seq_cursor"])


class TestSplitBrainDefaultsEliminated(unittest.TestCase):
    """Ensure audit, status, cli, and token_proximity_guard never default to REPO_ROOT/data/telemetry.db."""

    def test_module_default_db_constants_do_not_point_to_repo_data(self) -> None:
        from harness import cli
        from harness.commands import audit, status

        self.assertIsNone(audit.DEFAULT_DB)
        self.assertIsNone(status.DEFAULT_DB)
        self.assertIsNone(cli.DEFAULT_DB)

    def test_audit_subcommands_resolve_to_canonical_xdg_or_env_db(self) -> None:
        import argparse
        from harness.commands.audit import cmd_audit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            canonical_db = (fake_home / ".local" / "share" / "agyis" / "telemetry.db").resolve()
            env_db = (root / "override" / "env_telemetry.db").resolve()
            repo_data_db = root / "repo" / "data" / "telemetry.db"
            repo_data_db.parent.mkdir(parents=True, exist_ok=True)

            # 1. audit extract uses canonical ~/.local/share/agyis/telemetry.db when overrides are unset
            env_clean = {
                k: v for k, v in os.environ.items()
                if k not in ("AGYIS_TELEMETRY_DB", "AGYIS_DATA_DIR", "AGYIS_HARNESS_STATE_DIR")
            }
            env_clean["HOME"] = str(fake_home)
            env_clean["USERPROFILE"] = str(fake_home)
            with patch.dict(os.environ, env_clean, clear=True), \
                 patch("harness.telemetry.extract_runner.run_jsonl_extract", return_value=0) as mock_ext:
                rc = cmd_audit(argparse.Namespace(stage="extract", db=None, limit=None, reset=False, backfill=False))
            self.assertEqual(rc, 0)
            self.assertEqual(mock_ext.call_args.args[0].resolve(), canonical_db)
            self.assertFalse(repo_data_db.exists())

            # 2. audit db-integrity / deduplicate / prune honor AGYIS_TELEMETRY_DB when present
            conn = _create_db(env_db)
            init_db(conn)
            conn.close()

            with patch.dict(os.environ, {"AGYIS_TELEMETRY_DB": str(env_db), "HOME": str(fake_home)}, clear=False):
                with patch("harness.telemetry.integrity.audit_database_integrity", return_value={"ok": True, "db_path": str(env_db)}) as mock_int, \
                     patch("sys.stdout", new_callable=io.StringIO):
                    rc = cmd_audit(argparse.Namespace(stage="db-integrity", db=None, repair=False, dry_run=False, json=True))
                self.assertEqual(rc, 0)
                self.assertEqual(mock_int.call_args.args[0].resolve(), env_db)

                with patch("harness.telemetry.integrity.deduplicate_telemetry_db", return_value={"ok": True}) as mock_dedup, \
                     patch("sys.stdout", new_callable=io.StringIO):
                    rc = cmd_audit(argparse.Namespace(stage="deduplicate", db=None, dry_run=True, json=True))
                self.assertEqual(rc, 0)
                self.assertEqual(mock_dedup.call_args.args[0].resolve(), env_db)

                with patch("harness.telemetry.db.prune_historical_tool_arguments", return_value={"ok": True}) as mock_prune, \
                     patch("sys.stdout", new_callable=io.StringIO):
                    rc = cmd_audit(argparse.Namespace(stage="prune", db=None, days=90, dry_run=True, json=True))
                self.assertEqual(rc, 0)
                self.assertEqual(mock_prune.call_args.args[0].resolve(), env_db)

            # 3. Missing canonical DB fails closed with that path (never touches repo_data_db)
            with patch.dict(os.environ, env_clean, clear=True), \
                 patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                rc = cmd_audit(argparse.Namespace(stage="prune", db=None, days=90, dry_run=True, json=True))
            self.assertEqual(rc, 1)
            self.assertIn(str(canonical_db), mock_err.getvalue())

    def test_status_uses_canonical_env_db_not_repo_data(self) -> None:
        import argparse
        from harness.commands.status import cmd_status

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_db = (root / "canonical" / "telemetry.db").resolve()
            conn = _create_db(env_db)
            init_db(conn)
            conn.close()

            state_dir = root / "state"
            brain_dir = root / "brain"
            conv_dir = root / "convs"
            state_dir.mkdir()
            brain_dir.mkdir()
            conv_dir.mkdir()

            env_patch = {
                "AGYIS_TELEMETRY_DB": str(env_db),
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(brain_dir),
                "AGYIS_CONVERSATIONS_DIR": str(conv_dir),
                "NO_COLOR": "1",
            }
            with patch.dict(os.environ, env_patch, clear=False), \
                 patch("harness.subagents.list_active_subagent_statuses", return_value=[]), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                rc = cmd_status(argparse.Namespace(json=True, widget=False, workspace_dir=root))
            self.assertEqual(rc, 0)
            payload = json.loads(mock_out.getvalue())
            ts = payload["telemetry_sync"]
            self.assertTrue(ts["db_present"])
            self.assertEqual(Path(ts["db_path"]).resolve(), env_db)

    def test_token_proximity_guard_fallback_never_uses_repo_data(self) -> None:
        from harness.hooks.token_proximity_guard import _resolve_telemetry_db_fallback

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conv_dir = root / "convs"
            conv_dir.mkdir()
            fake_home = root / "home"
            canonical_db = (fake_home / ".local" / "share" / "agyis" / "telemetry.db").resolve()
            env_db = (root / "override" / "telemetry.db").resolve()

            # Absent canonical DB -> returns None (does not fall back to REPO_ROOT/data/telemetry.db)
            env_clean = {
                k: v for k, v in os.environ.items()
                if k not in ("AGYIS_TELEMETRY_DB", "AGYIS_DATA_DIR", "AGYIS_HARNESS_STATE_DIR")
            }
            env_clean["HOME"] = str(fake_home)
            env_clean["USERPROFILE"] = str(fake_home)
            with patch.dict(os.environ, env_clean, clear=True):
                self.assertIsNone(_resolve_telemetry_db_fallback("00000000-0000-4000-8000-000000000001", conv_dir))

            # Present canonical DB -> returns it
            canonical_db.parent.mkdir(parents=True, exist_ok=True)
            canonical_db.write_bytes(b"")
            with patch.dict(os.environ, env_clean, clear=True):
                resolved = _resolve_telemetry_db_fallback("00000000-0000-4000-8000-000000000001", conv_dir)
                self.assertEqual(resolved, canonical_db)

            # AGYIS_TELEMETRY_DB takes precedence
            env_db.parent.mkdir(parents=True, exist_ok=True)
            env_db.write_bytes(b"")
            with patch.dict(os.environ, {**env_clean, "AGYIS_TELEMETRY_DB": str(env_db)}, clear=True):
                resolved = _resolve_telemetry_db_fallback("00000000-0000-4000-8000-000000000001", conv_dir)
                self.assertEqual(resolved, env_db)


if __name__ == "__main__":
    unittest.main()
