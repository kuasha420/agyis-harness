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
        self.plugin_db.symlink_to(self.canonical)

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
            ("s-shared", "2026-12-01T10:00:00Z", "2026-12-01T10:10:00Z", 10, 500, "model-a", "local", None, 0),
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
            ("s-shared", "2026-12-01T09:55:00Z", "2026-12-01T10:30:00Z", 25, 1200, "remote-user", "laptop", "parent-1", 1),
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
        self.assertEqual(shared, ("2026-12-01T09:55:00Z", "2026-12-01T10:30:00Z", 25, 1200, "local", "laptop", "parent-1", 1))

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
            div_db.symlink_to(canon)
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


if __name__ == "__main__":
    unittest.main()
