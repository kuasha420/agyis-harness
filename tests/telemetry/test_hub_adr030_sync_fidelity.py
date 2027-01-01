# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic round-trip tests for ADR-030 Hub v2 schema, subagent lineage, --backfill, and capability probing."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import warnings

from harness.cli_parsers_core import _register_sync_parser
from harness.commands.sync import cmd_sync
from harness.telemetry.db import get_db_connection
from harness.telemetry.schema import ensure_sync_columns as ensure_client_schema
from harness.telemetry.sync.client import probe_hub_capabilities
from harness.telemetry.sync.coordinator import sync_telemetry
from harness.telemetry.sync.pull import pull_remote_sessions
from harness.telemetry.sync.push import push_local_sessions
import server
from server.storage import Storage
from server.storage_queries import _session_upsert_sql

try:
    from starlette.exceptions import StarletteDeprecationWarning

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r".*httpx.*starlette\.testclient.*httpx2.*",
            category=StarletteDeprecationWarning,
        )
        from starlette.testclient import TestClient

    from server import auth as server_auth
    from server.app import create_app

    HAS_STARLETTE = True
except ImportError:
    HAS_STARLETTE = False


class _DirectStorageUrlopenAdapter:
    """100% stdlib urllib adapter routing hub HTTP calls directly into server.storage.Storage."""

    def __init__(self, storage: Storage):
        self.storage = storage

    def _resolve_user(self, headers: dict[str, str]) -> str:
        auth_hdr = ""
        for k, v in headers.items():
            if k.lower() == "authorization":
                auth_hdr = v
                break
        token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
        if token == "tok-alice":
            return "alice"
        if token == "tok-bob":
            return "bob"
        raise urllib.error.HTTPError(
            "http://127.0.0.1:8080", 401, "Unauthorized", {}, io.BytesIO(b'{"error":"Unauthorized"}')
        )

    def __call__(self, req, timeout=None, **_kwargs):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        headers = dict(req.header_items()) if hasattr(req, "header_items") else {}
        data = req.data if hasattr(req, "data") else None

        if path == "/api/v1/health":
            body = json.dumps({
                "status": "ok",
                "version": server.__version__,
                "schema_version": server.SCHEMA_VERSION,
                "capabilities": list(server.CAPABILITIES),
                "database": "connected" if self.storage.ping() else "disconnected",
            }).encode("utf-8")
        elif path == "/api/v1/auth/verify":
            user = self._resolve_user(headers)
            body = json.dumps({"status": "ok", "authenticated": True, "username": user}).encode("utf-8")
        elif path == "/api/v1/sync/push" and method == "POST":
            user = self._resolve_user(headers)
            payload = json.loads((data or b"{}").decode("utf-8"))
            res = self.storage.upsert_batch(
                sessions=payload.get("sessions", []),
                steps=payload.get("steps", []),
                tool_calls=payload.get("tool_calls", []),
                user_interventions=payload.get("user_interventions", []),
                requesting_user=user,
            )
            body = json.dumps({"status": "success", "details": res}).encode("utf-8")
        elif path == "/api/v1/sync/pull":
            user = self._resolve_user(headers)
            after_seq_raw = (qs.get("after_seq") or [None])[0]
            after_seq = int(after_seq_raw) if after_seq_raw is not None else None
            since = (qs.get("since") or ["1970-01-01T00:00:00Z"])[0]
            limit = int((qs.get("limit") or ["100"])[0])
            res = self.storage.fetch_delta(
                since=since,
                requesting_user=user,
                limit=limit,
                after_seq=after_seq,
            )
            body = json.dumps({"status": "success", **res}).encode("utf-8")
        else:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))

        class _Resp:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, exc_type, exc, tb):
                return False

            def read(self_inner):
                return body

        return _Resp()


@unittest.skipUnless(HAS_STARLETTE, "Starlette not installed in hermetic runtime")  # agyis: no-smell SM006
class TestHubHealthEndpoint(unittest.TestCase):
    """Verifies Starlette ASGI /api/v1/health advertises Hub v2 schema and capabilities."""

    def test_health_exposes_v2_schema_and_capabilities(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hub_db = Path(tmpdir) / "hub.db"
            app = create_app(database_url=f"sqlite:///{hub_db}")
            try:
                client = TestClient(app)
                resp = client.get("/api/v1/health")
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertEqual(server.__version__, "2.2.0")
                self.assertEqual(data["version"], "2.2.0")
                self.assertEqual(data["schema_version"], 2)
                self.assertIn("adr030_additive_columns", data["capabilities"])
                self.assertIn("server_seq_cursor", data["capabilities"])
                self.assertIn("subagent_lineage", data["capabilities"])
                self.assertIn("workspace_slug_and_429", data["capabilities"])
            finally:
                if app.state.storage is not None:
                    app.state.storage.close()


class TestHubADR030SyncFidelity(unittest.TestCase):
    """Stdlib hermetic tests for legacy migration, subagent sync, backfill healing, and probing."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmpdir.name)
        self.hub_db = self.tmp_path / "hub.db"
        self.alice_db = self.tmp_path / "alice.db"
        self.bob_db = self.tmp_path / "bob.db"

        self.env_patcher = patch.dict(
            "os.environ",
            {
                "AGYIS_GITHUB_ORG": "test-org",
                "AGYIS_ALLOW_TEST_AUTH": "1",
                "AGYIS_SYNC_ENDPOINT": "http://127.0.0.1:8080",
                "AGYIS_AUTH_TOKEN": "tok-alice",
            },
            clear=False,
        )
        self.env_patcher.start()

        self.storage = Storage(database_url=f"sqlite:///{self.hub_db}")
        self.adapter = _DirectStorageUrlopenAdapter(self.storage)

        for db_path in (self.alice_db, self.bob_db):
            conn = get_db_connection(db_path)
            ensure_client_schema(conn)
            conn.close()

    def tearDown(self) -> None:
        self.storage.close()
        self.env_patcher.stop()
        self.tmpdir.cleanup()

    def test_legacy_sqlite_hub_migration_is_idempotent(self) -> None:
        """Storage.init_db upgrades a pre-ADR-030 sessions table and assigns monotonic server_seq."""
        legacy_db = self.tmp_path / "legacy_hub.db"
        conn = sqlite3.connect(legacy_db)
        conn.execute(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                start_time TEXT,
                end_time TEXT,
                duration_seconds REAL,
                total_steps INTEGER,
                model TEXT,
                workspace_path TEXT,
                transcript_path TEXT,
                file_size_bytes INTEGER,
                has_errors INTEGER,
                tool_call_count INTEGER,
                tool_error_count INTEGER,
                intervention_count INTEGER,
                origin_developer TEXT DEFAULT 'local',
                remote_synced_at TEXT DEFAULT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO sessions (session_id, start_time, total_steps, origin_developer, remote_synced_at) "
            "VALUES ('old-1', '2026-11-01T00:00:00Z', 5, 'alice', '2026-11-01T00:05:00Z')"
        )
        conn.commit()
        conn.close()

        st = Storage(database_url=f"sqlite:///{legacy_db}")
        st.init_db()
        st.close()

        vconn = sqlite3.connect(legacy_db)
        cols = {r[1] for r in vconn.execute("PRAGMA table_info(sessions)").fetchall()}
        for required in (
            "origin_machine",
            "total_input_tokens",
            "total_cache_read_tokens",
            "total_output_tokens",
            "total_thought_tokens",
            "peak_context_tokens",
            "server_seq",
            "parent_conversation_id",
            "is_subagent",
            "nesting_depth",
        ):
            self.assertIn(required, cols)
        seq = vconn.execute("SELECT server_seq FROM sessions WHERE session_id = 'old-1'").fetchone()[0]
        self.assertGreater(seq, 0)
        vconn.close()
        self.assertIn("MAX(COALESCE(sessions.quota_429_count, 0)", _session_upsert_sql("?", is_postgres=False))
        self.assertIn("GREATEST(COALESCE(sessions.quota_429_count, 0)", _session_upsert_sql("%s", is_postgres=True))

        # Stale pulled session preserves higher quota_429_count via MAX merge
        from harness.telemetry.sync.pull import _upsert_pulled_session

        pconn = get_db_connection(self.alice_db)
        pcur = pconn.cursor()
        pcur.execute(
            "INSERT INTO sessions (session_id, start_time, total_steps, quota_429_count) VALUES ('stale-429', '2026-12-28T00:00:00Z', 50, 1)"
        )
        _upsert_pulled_session(
            pcur,
            {"session_id": "stale-429", "start_time": "2026-12-28T00:00:00Z", "total_steps": 10, "quota_429_count": 4},
            "kuasha420",
            "2026-12-28T01:00:00Z",
        )
        merged_429 = pcur.execute("SELECT quota_429_count FROM sessions WHERE session_id = 'stale-429'").fetchone()[0]
        self.assertEqual(merged_429, 4)
        pconn.close()

    def test_push_server_pull_roundtrip_preserves_metadata_and_subagent_lineage(self) -> None:
        """Full push -> hub -> pull preserves origin_machine, all tokens, subagent lineage, and server_seq."""
        conn = get_db_connection(self.alice_db)
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, duration_seconds, total_steps, model,
                workspace_path, file_size_bytes, has_errors, tool_call_count, tool_error_count,
                intervention_count, origin_developer, origin_machine, client_surface, source_kind,
                model_slug, model_display_name, max_context_tokens,
                total_input_tokens, total_cache_read_tokens, total_output_tokens,
                total_thought_tokens, peak_context_tokens,
                parent_conversation_id, is_subagent, nesting_depth, local_dirty
            ) VALUES (
                'sub-1', '2026-12-20T10:00:00Z', '2026-12-20T10:05:00Z', 300.0, 12, 'gemini-2.5-pro',
                '/repo/proj', 4096, 0, 3, 0, 0, 'local', 'arch-desk', 'ide', 'transcript_full',
                'gemini-2.5-pro', 'Gemini 2.5 Pro', 1000000,
                12345, 4567, 890, 321, 15000,
                'root-conv-1', 1, 2, 1
            )
            """
        )
        conn.commit()
        conn.close()

        with patch("urllib.request.urlopen", side_effect=self.adapter):
            push_res = push_local_sessions(
                endpoint="http://127.0.0.1:8080",
                token="tok-alice",
                db_path=self.alice_db,
                retry_backoff=0,
            )
            self.assertEqual(push_res["sessions_pushed"], 1)

            pull_res = pull_remote_sessions(
                endpoint="http://127.0.0.1:8080",
                token="tok-bob",
                db_path=self.bob_db,
                retry_backoff=0,
            )
            self.assertEqual(pull_res["sessions_inserted"], 1)

        bconn = get_db_connection(self.bob_db)
        row = dict(bconn.execute("SELECT * FROM sessions WHERE session_id = 'sub-1'").fetchone())
        bconn.close()
        self.assertEqual(row["origin_developer"], "alice")
        self.assertEqual(row["origin_machine"], "arch-desk")
        self.assertEqual(row["workspace_path"], "[WORKSPACE_ROOT]")
        self.assertEqual(row["workspace_slug"], "proj")
        self.assertEqual(row["total_input_tokens"], 12345)
        self.assertEqual(row["total_cache_read_tokens"], 4567)
        self.assertEqual(row["total_output_tokens"], 890)
        self.assertEqual(row["total_thought_tokens"], 321)
        self.assertEqual(row["peak_context_tokens"], 15000)
        self.assertEqual(row["parent_conversation_id"], "root-conv-1")
        self.assertEqual(row["is_subagent"], 1)
        self.assertEqual(row["nesting_depth"], 2)
        self.assertGreater(row["server_seq"], 0)

    def test_backfill_heals_legacy_null_and_zero_token_row_and_advances_seq(self) -> None:
        """--backfill re-pushes already-synced local rows, heals hub NULL/0 fields, and advances server_seq."""
        hub_conn = sqlite3.connect(self.hub_db)
        hub_conn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, model,
                origin_developer, remote_synced_at, origin_machine,
                total_input_tokens, total_cache_read_tokens, total_output_tokens,
                total_thought_tokens, peak_context_tokens, server_seq,
                parent_conversation_id, is_subagent, nesting_depth
            ) VALUES (
                'heal-1', '2026-12-10T00:00:00Z', '2026-12-10T00:05:00Z', 10, 'gemini-2.5-pro',
                'alice', '2026-12-10T00:06:00Z', NULL,
                0, 0, 0, 0, 0, 1,
                NULL, 0, 0
            )
            """
        )
        hub_conn.commit()
        hub_conn.close()

        with patch("urllib.request.urlopen", side_effect=self.adapter):
            pull_remote_sessions(
                endpoint="http://127.0.0.1:8080",
                token="tok-bob",
                db_path=self.bob_db,
                retry_backoff=0,
            )

        aconn = get_db_connection(self.alice_db)
        aconn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, end_time, total_steps, model,
                origin_developer, remote_synced_at, origin_machine, client_surface, source_kind,
                total_input_tokens, total_cache_read_tokens, total_output_tokens,
                total_thought_tokens, peak_context_tokens,
                parent_conversation_id, is_subagent, nesting_depth, local_dirty
            ) VALUES (
                'heal-1', '2026-12-10T00:00:00Z', '2026-12-10T00:05:00Z', 10, 'gemini-2.5-pro',
                'local', '2026-12-10T00:06:00Z', 'alice-laptop', 'cli', 'transcript_full',
                8000, 2000, 500, 150, 9500,
                'parent-99', 1, 1, 0
            )
            """
        )
        aconn.execute(
            """
            INSERT INTO sessions (
                session_id, start_time, total_steps, origin_developer, remote_synced_at, local_dirty
            ) VALUES ('peer-skip', '2026-12-10T01:00:00Z', 3, 'bob', '2026-12-10T01:01:00Z', 0)
            """
        )
        aconn.commit()
        aconn.close()

        with patch("urllib.request.urlopen", side_effect=self.adapter):
            normal_res = push_local_sessions(
                endpoint="http://127.0.0.1:8080",
                token="tok-alice",
                db_path=self.alice_db,
                retry_backoff=0,
            )
            self.assertEqual(normal_res["sessions_pushed"], 0)

            dry_res = sync_telemetry(
                direction="push",
                endpoint="http://127.0.0.1:8080",
                token="tok-alice",
                db_path=self.alice_db,
                dry_run=True,
                backfill=True,
                retry_backoff=0,
            )
            self.assertEqual(dry_res["push"]["sessions_pushed"], 1)

            bf_res = sync_telemetry(
                direction="push",
                endpoint="http://127.0.0.1:8080",
                token="tok-alice",
                db_path=self.alice_db,
                backfill=True,
                limit=5,
                retry_backoff=0,
            )
            self.assertEqual(bf_res["push"]["sessions_pushed"], 1)

            bob_delta = pull_remote_sessions(
                endpoint="http://127.0.0.1:8080",
                token="tok-bob",
                db_path=self.bob_db,
                retry_backoff=0,
            )
            self.assertEqual(bob_delta["sessions_pulled"], 1)

        bconn = get_db_connection(self.bob_db)
        healed = dict(bconn.execute("SELECT * FROM sessions WHERE session_id = 'heal-1'").fetchone())
        bconn.close()
        self.assertEqual(healed["origin_machine"], "alice-laptop")
        self.assertEqual(healed["total_input_tokens"], 8000)
        self.assertEqual(healed["total_cache_read_tokens"], 2000)
        self.assertEqual(healed["total_output_tokens"], 500)
        self.assertEqual(healed["total_thought_tokens"], 150)
        self.assertEqual(healed["peak_context_tokens"], 9500)
        self.assertEqual(healed["parent_conversation_id"], "parent-99")
        self.assertEqual(healed["is_subagent"], 1)
        self.assertEqual(healed["nesting_depth"], 1)
        self.assertGreater(healed["server_seq"], 1)

        # Lower-step stale payload with 0 tokens must NOT wipe healed positive tokens on hub
        self.storage.upsert_batch(
            sessions=[{
                "session_id": "heal-1",
                "total_steps": 5,
                "total_input_tokens": 0,
                "total_output_tokens": 0,
            }],
            steps=[],
            tool_calls=[],
            user_interventions=[],
            requesting_user="alice",
        )
        hconn = sqlite3.connect(self.hub_db)
        hrow = hconn.execute(
            "SELECT total_input_tokens, total_output_tokens FROM sessions WHERE session_id = 'heal-1'"
        ).fetchone()
        hconn.close()
        self.assertEqual(hrow, (8000, 500))

    def test_sync_cli_parser_has_backfill_flag(self) -> None:
        """agyis sync parser exposes --backfill flag."""
        parser = argparse.ArgumentParser()
        subs = parser.add_subparsers(dest="cmd")
        _register_sync_parser(subs)
        parsed = parser.parse_args(["sync", "--push", "--backfill", "--dry-run", "--limit", "5"])
        self.assertTrue(parsed.push)
        self.assertTrue(parsed.backfill)
        self.assertTrue(parsed.dry_run)
        self.assertEqual(parsed.limit, 5)

    def test_probe_hub_capabilities_and_cmd_sync_warning(self) -> None:
        """Stale hub triggers warning on stderr without polluting JSON stdout; v2 hub is silent."""
        stale_payload = json.dumps({"status": "ok", "version": "1.0.0", "database": "connected"}).encode("utf-8")

        class _FakeResp:
            def __init__(self, body: bytes):
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return self._body

        with patch("urllib.request.urlopen", return_value=_FakeResp(stale_payload)):
            probe = probe_hub_capabilities(endpoint="http://127.0.0.1:8080")
            self.assertTrue(probe["reachable"])
            self.assertEqual(probe["schema_version"], 1)
            self.assertFalse(probe["adr030_ready"])
            self.assertGreaterEqual(len(probe["warnings"]), 2)

        parser = argparse.ArgumentParser()
        subs = parser.add_subparsers(dest="cmd")
        _register_sync_parser(subs)
        args = parser.parse_args([
            "sync", "--push", "--backfill", "--json",
            "--remote", "http://127.0.0.1:8080",
            "--db", str(self.alice_db),
        ])
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()

        def _stale_health_adapter(req, timeout=None, **_kwargs):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/api/v1/health"):
                return _FakeResp(stale_payload)
            return self.adapter(req, timeout=timeout)

        with (
            patch("urllib.request.urlopen", side_effect=_stale_health_adapter),
            patch("sys.stdout", stdout_buf),
            patch("sys.stderr", stderr_buf),
        ):
            rc = cmd_sync(args)
        self.assertEqual(rc, 0)
        parsed_out = json.loads(stdout_buf.getvalue())
        self.assertEqual(parsed_out["direction"], "push")
        self.assertIn("push", parsed_out)
        self.assertIn("outdated", stderr_buf.getvalue())
        self.assertIn("backfill", stderr_buf.getvalue())

        with patch("urllib.request.urlopen", side_effect=self.adapter):
            v2_probe = probe_hub_capabilities(endpoint="http://127.0.0.1:8080")
        self.assertTrue(v2_probe["reachable"])
        self.assertEqual(v2_probe["schema_version"], 2)
        self.assertTrue(v2_probe["adr030_ready"])
        self.assertEqual(v2_probe["warnings"], [])

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            down_probe = probe_hub_capabilities(endpoint="http://127.0.0.1:8080")
        self.assertFalse(down_probe["reachable"])
        self.assertFalse(down_probe["adr030_ready"])


if __name__ == "__main__":
    unittest.main()
