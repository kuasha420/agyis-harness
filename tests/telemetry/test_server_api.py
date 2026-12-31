#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit and Integration Tests for Centralized Telemetry Hub API (ADR-030).

Tests:
- /api/v1/health endpoint probe.
- /api/v1/auth/verify endpoint (200, 401, 403, and GitHub API mock).
- /api/v1/sync/push and /api/v1/telemetry/batch batch upsert.
- /api/v1/sync/pull and /api/v1/telemetry/delta delta replication with anti-echo filtering.
- Zero external daemon requirement (hermetic in-memory SQLite).
"""

from __future__ import annotations

import io
import json
import os
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import warnings

warnings.filterwarnings("ignore", message=".*httpx.*")
warnings.filterwarnings("ignore", category=DeprecationWarning)

try:
    from starlette.testclient import TestClient

    from server import auth
    from server.app import create_app
    from server.storage import Storage
    HAS_SERVER_DEPS = True
except ImportError:
    HAS_SERVER_DEPS = False


@unittest.skipUnless(HAS_SERVER_DEPS, "Starlette or server dependencies not installed")
class TestServerApi(unittest.TestCase):
    """Hermetic tests for the Starlette telemetry gateway."""

    def setUp(self):
        # Enable hermetic test auth bypass by default
        self.patcher_env = patch.dict(os.environ, {
            "AGYIS_HUB_TEST_AUTH": "1",
            "AGYIS_GITHUB_ORG": "example-org",
        })
        self.patcher_env.start()
        auth.clear_auth_cache()

        # Initialize fresh in-memory database app
        self.app = create_app("sqlite:///:memory:")
        self.client = TestClient(self.app)

    def tearDown(self):
        self.patcher_env.stop()
        auth.clear_auth_cache()
        if hasattr(self, "app") and hasattr(self.app.state, "storage"):
            self.app.state.storage.close()

    def test_health_endpoint(self):
        """Verifies GET /api/v1/health returns 200 and connected database status."""
        resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        import server

        self.assertEqual(data["version"], server.__version__)
        self.assertEqual(data["database"], "connected")

    def test_auth_verify_success_and_failures(self):
        """Verifies POST /api/v1/auth/verify handles valid, invalid, and forbidden tokens."""
        # 1. Valid token in header
        resp = self.client.post(
            "/api/v1/auth/verify",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["authenticated"])
        self.assertEqual(data["username"], "alice")
        self.assertEqual(data["org"], "example-org")

        # 2. Valid token in JSON body
        resp = self.client.post(
            "/api/v1/auth/verify",
            json={"token": "test-token-bob"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["username"], "bob")

        # 3. Invalid token (401)
        resp = self.client.post(
            "/api/v1/auth/verify",
            headers={"Authorization": "Bearer invalid-token"},
        )
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(resp.json()["authenticated"])

        # 4. Forbidden token / non-member (403)
        resp = self.client.post(
            "/api/v1/auth/verify",
            headers={"Authorization": "Bearer forbidden-token"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(resp.json()["authenticated"])

    def test_auth_verify_real_api_mock(self):
        """Verifies GitHub API queries and caching when not in test bypass mode."""
        class _FakeHTTPResp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self) -> "_FakeHTTPResp":
                return self

            def __exit__(self, *args: object) -> None:
                return None

        responses = [
            _FakeHTTPResp(json.dumps({"login": "charlie"}).encode("utf-8")),
            _FakeHTTPResp(b""),
        ]
        urls_called: list[str] = []

        def fake_urlopen(req, *args, **kwargs):
            urls_called.append(getattr(req, "full_url", str(req)))
            return responses.pop(0)

        with patch.dict(os.environ, {"AGYIS_HUB_TEST_AUTH": "0"}), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen):
            resp = self.client.post(
                "/api/v1/auth/verify",
                headers={"Authorization": "Bearer ghp_real_mock_token"},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["username"], "charlie")
            self.assertEqual(len(urls_called), 2)

            # Second call should hit the in-memory cache and NOT call urlopen
            resp2 = self.client.post(
                "/api/v1/auth/verify",
                headers={"Authorization": "Bearer ghp_real_mock_token"},
            )
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(len(urls_called), 2)  # Call count unchanged

    def test_sync_push_and_upsert(self):
        """Verifies POST /api/v1/sync/push ingests and updates sessions and steps."""
        payload = {
            "sessions": [{
                "session_id": "sess-alpha-1",
                "start_time": "2026-03-01T10:00:00Z",
                "end_time": "2026-03-01T10:05:00Z",
                "duration_seconds": 300.0,
                "total_steps": 1,
                "model": "gemini-2.5-pro",
                "workspace_path": "[WORKSPACE_ROOT]",
                "transcript_path": "[WORKSPACE_ROOT]/logs/transcript.jsonl",
                "file_size_bytes": 2048,
                "has_errors": 0,
                "tool_call_count": 1,
                "tool_error_count": 0,
                "intervention_count": 0,
                "origin_developer": None,  # Should become requesting user ('alice')
            }],
            "steps": [{
                "session_id": "sess-alpha-1",
                "step_index": 0,
                "step_type": "AGENT_OUTPUT",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-03-01T10:01:00Z",
                "content_length": 40,
                "content_snippet": "Hello world snippet",
                "has_thinking": 0,
                "thinking_length": 0,
                "tool_count": 1,
            }],
            "tool_calls": [{
                "session_id": "sess-alpha-1",
                "step_index": 0,
                "result_step_index": 1,
                "tool_name": "view_file",
                "arguments_json": '{"AbsolutePath": "/workspace/main.py"}',
                "arguments_snippet": "main.py",
                "target_path": "/workspace/main.py",
                "command_line": None,
                "started_at": "2026-03-01T10:01:05Z",
                "completed_at": "2026-03-01T10:01:06Z",
                "duration_seconds": 1.0,
                "status": "SUCCESS",
                "exit_code": 0,
                "error_snippet": None,
                "is_loop_candidate": 0,
                "output_length_chars": 100,
                "output_lines": 10,
                "arguments_length_chars": 20,
                "command_category": "read",
                "is_truncated": 0,
            }],
            "user_interventions": [],
        }

        # Push payload with alice credentials
        resp = self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-alice"},
            json=payload,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["accepted_sessions"], 1)
        self.assertEqual(data["accepted_steps"], 1)
        self.assertEqual(data["accepted_tool_calls"], 1)

        # Also verify backward-compatible route /api/v1/telemetry/batch accepts pushes
        resp_alias = self.client.post(
            "/api/v1/telemetry/batch",
            headers={"Authorization": "Bearer test-token-alice"},
            json=payload,
        )
        self.assertEqual(resp_alias.status_code, 200)

    def test_sync_pull_anti_echo_filter(self):
        """Verifies GET /api/v1/sync/pull excludes sessions where origin_developer == requesting_user."""
        # 1. Alice pushes a session
        payload_alice = {
            "sessions": [{
                "session_id": "sess-by-alice",
                "start_time": "2026-03-01T10:00:00Z",
                "duration_seconds": 120.0,
                "total_steps": 1,
                "origin_developer": "alice",
            }],
            "steps": [{
                "session_id": "sess-by-alice",
                "step_index": 0,
                "step_type": "AGENT_OUTPUT",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-03-01T10:01:00Z",
                "content_length": 20,
                "content_snippet": "Alice code",
                "has_thinking": 0,
                "thinking_length": 0,
                "tool_count": 0,
            }],
            "tool_calls": [],
            "user_interventions": [],
        }
        resp = self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-alice"},
            json=payload_alice,
        )
        self.assertEqual(resp.status_code, 200)

        # 2. Alice pulls: anti-echo filter must EXCLUDE her own session!
        pull_alice = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(pull_alice.status_code, 200)
        alice_data = pull_alice.json()
        self.assertEqual(len(alice_data["sessions"]), 0)
        self.assertEqual(len(alice_data["steps"]), 0)

        # 3. Bob pulls: Bob MUST receive Alice's session!
        pull_bob = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z",
            headers={"Authorization": "Bearer test-token-bob"},
        )
        self.assertEqual(pull_bob.status_code, 200)
        bob_data = pull_bob.json()
        self.assertEqual(len(bob_data["sessions"]), 1)
        self.assertEqual(bob_data["sessions"][0]["session_id"], "sess-by-alice")
        self.assertEqual(bob_data["sessions"][0]["origin_developer"], "alice")
        self.assertEqual(len(bob_data["steps"]), 1)

        # 4. Backward-compatible alias /api/v1/telemetry/delta works identically
        pull_alias = self.client.get(
            "/api/v1/telemetry/delta?since=1970-01-01T00:00:00Z",
            headers={"Authorization": "Bearer test-token-bob"},
        )
        self.assertEqual(pull_alias.status_code, 200)
        self.assertEqual(len(pull_alias.json()["sessions"]), 1)

    def test_sync_pull_all_developers_bypass_anti_echo(self):
        """Verifies all_developers=true and include_self=true allow developers to pull their own sessions."""
        # Alice pushes a session
        payload_alice = {
            "sessions": [{
                "session_id": "sess-alice-bypass",
                "start_time": "2026-03-01T12:00:00Z",
                "duration_seconds": 60.0,
                "total_steps": 1,
                "origin_developer": "alice",
            }],
            "steps": [],
            "tool_calls": [],
            "user_interventions": [],
        }
        self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-alice"},
            json=payload_alice,
        )

        # 1. all_developers=true bypasses anti-echo filter
        resp_all = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&all_developers=true",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(resp_all.status_code, 200)
        data = resp_all.json()
        self.assertEqual(len(data["sessions"]), 1)
        self.assertEqual(data["sessions"][0]["session_id"], "sess-alice-bypass")

        # 2. include_self=true also bypasses anti-echo filter
        resp_self = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&include_self=true",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(resp_self.status_code, 200)
        self.assertEqual(len(resp_self.json()["sessions"]), 1)

        # 3. all_developers=false combined with include_self=true correctly bypasses anti-echo filter
        resp_combo = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&all_developers=false&include_self=true",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(resp_combo.status_code, 200)
        self.assertEqual(len(resp_combo.json()["sessions"]), 1)

        # 4. all_developers=false combined with include_self=false preserves anti-echo filter
        resp_both_false = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&all_developers=false&include_self=false",
            headers={"Authorization": "Bearer test-token-alice"},
        )
        self.assertEqual(resp_both_false.status_code, 200)
        self.assertEqual(len(resp_both_false.json()["sessions"]), 0)

    def test_sync_pull_specific_developer_filter(self):
        """Verifies developer parameter strictly filters sessions by origin_developer."""
        self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-alice"},
            json={
                "sessions": [{
                    "session_id": "sess-alice-dev",
                    "start_time": "2026-03-01T13:00:00Z",
                    "origin_developer": "alice",
                }],
                "steps": [],
                "tool_calls": [],
                "user_interventions": [],
            },
        )
        self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-bob"},
            json={
                "sessions": [{
                    "session_id": "sess-bob-dev",
                    "start_time": "2026-03-01T14:00:00Z",
                    "origin_developer": "bob",
                }],
                "steps": [],
                "tool_calls": [],
                "user_interventions": [],
            },
        )

        # Pull specifically for bob
        resp = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&developer=bob",
            headers={"Authorization": "Bearer test-token-charlie"},
        )
        self.assertEqual(resp.status_code, 200)
        sessions = resp.json()["sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["session_id"], "sess-bob-dev")

    def test_sync_pull_pagination_with_offset(self):
        """Verifies offset-based pagination and metadata (has_more, total_matching)."""
        for i in range(5):
            self.client.post(
                "/api/v1/sync/push",
                headers={"Authorization": "Bearer test-token-producer"},
                json={
                    "sessions": [{
                        "session_id": f"sess-page-{i}",
                        "start_time": f"2026-03-01T15:0{i}:00Z",
                        "origin_developer": "producer",
                    }],
                    "steps": [],
                    "tool_calls": [],
                    "user_interventions": [],
                },
            )

        # Page 1: limit 2, offset 0
        p1 = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&limit=2&offset=0",
            headers={"Authorization": "Bearer test-token-consumer"},
        ).json()
        self.assertEqual(len(p1["sessions"]), 2)
        self.assertEqual(p1["total_matching"], 5)
        self.assertTrue(p1["has_more"])

        # Page 2: limit 2, offset 2
        p2 = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&limit=2&offset=2",
            headers={"Authorization": "Bearer test-token-consumer"},
        ).json()
        self.assertEqual(len(p2["sessions"]), 2)
        self.assertTrue(p2["has_more"])

        # Page 3: limit 2, offset 4
        p3 = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&limit=2&offset=4",
            headers={"Authorization": "Bearer test-token-consumer"},
        ).json()
        self.assertEqual(len(p3["sessions"]), 1)
        self.assertFalse(p3["has_more"])

    def test_sync_inventory_and_keyset_cursor_pagination(self):
        """Verifies GET /api/v1/sync/inventory and keyset after_seq/machine/developers pull filters."""
        self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-alice"},
            json={
                "sessions": [{
                    "session_id": "sess-inv-1",
                    "start_time": "2026-04-01T10:00:00Z",
                    "total_steps": 4,
                    "origin_machine": "desktop-a",
                    "client_surface": "ide",
                }],
                "steps": [], "tool_calls": [], "user_interventions": [],
            },
        )
        self.client.post(
            "/api/v1/sync/push",
            headers={"Authorization": "Bearer test-token-bob"},
            json={
                "sessions": [{
                    "session_id": "sess-inv-2",
                    "start_time": "2026-04-02T10:00:00Z",
                    "total_steps": 7,
                    "origin_machine": "laptop-b",
                    "client_surface": "cli",
                }],
                "steps": [], "tool_calls": [], "user_interventions": [],
            },
        )

        unauth = self.client.get("/api/v1/sync/inventory")
        self.assertEqual(unauth.status_code, 401)

        inv_resp = self.client.get(
            "/api/v1/sync/inventory",
            headers={"Authorization": "Bearer test-token-charlie"},
        )
        self.assertEqual(inv_resp.status_code, 200)
        inv = inv_resp.json()
        self.assertEqual(inv["total_sessions"], 2)
        self.assertEqual(len(inv["developers"]), 2)

        p1 = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&limit=1",
            headers={"Authorization": "Bearer test-token-charlie"},
        ).json()
        self.assertTrue(p1["has_more"])
        p2 = self.client.get(
            f"/api/v1/sync/pull?after_seq={p1['next_after_seq']}&limit=10",
            headers={"Authorization": "Bearer test-token-charlie"},
        ).json()
        self.assertEqual(len(p2["sessions"]), 1)
        self.assertFalse(p2["has_more"])

        filt = self.client.get(
            "/api/v1/sync/pull?since=1970-01-01T00:00:00Z&machine=laptop-b&developers=bob",
            headers={"Authorization": "Bearer test-token-charlie"},
        ).json()
        self.assertEqual([s["session_id"] for s in filt["sessions"]], ["sess-inv-2"])

    def test_cors_fail_closed_and_allowlist(self):
        """CORS middleware is omitted by default and restricted to explicit allowlist when set."""
        with patch.dict(os.environ, {"AGYIS_CORS_ORIGINS": ""}, clear=False):
            app_closed = create_app("sqlite:///:memory:")
            try:
                client_closed = TestClient(app_closed)
                resp = client_closed.get("/api/v1/health", headers={"Origin": "https://evil.example"})
                self.assertNotIn("access-control-allow-origin", resp.headers)
            finally:
                app_closed.state.storage.close()

        with patch.dict(os.environ, {"AGYIS_CORS_ORIGINS": "https://app.example.com"}, clear=False):
            app_open = create_app("sqlite:///:memory:")
            try:
                client_open = TestClient(app_open)
                resp_ok = client_open.get("/api/v1/health", headers={"Origin": "https://app.example.com"})
                self.assertEqual(resp_ok.headers.get("access-control-allow-origin"), "https://app.example.com")
                resp_no = client_open.get("/api/v1/health", headers={"Origin": "https://evil.example"})
                self.assertNotIn("access-control-allow-origin", resp_no.headers)
            finally:
                app_open.state.storage.close()


class TestServerHardeningUnit(unittest.TestCase):
    """Dependency-free server hardening and schema parity tests."""

    def test_token_cache_lru_eviction_and_expiry(self):
        """_TOKEN_CACHE enforces MAX_TOKEN_CACHE_ENTRIES LRU eviction and TTL expiry."""
        from server import auth as auth_mod

        auth_mod.clear_auth_cache()
        with patch.object(auth_mod, "MAX_TOKEN_CACHE_ENTRIES", 2):
            r1 = auth_mod.AuthResult(authenticated=True, username="u1", org="example-org")
            r2 = auth_mod.AuthResult(authenticated=True, username="u2", org="example-org")
            r3 = auth_mod.AuthResult(authenticated=True, username="u3", org="example-org")
            auth_mod._cache_put("k1", 1000.0, r1, now=100.0)
            auth_mod._cache_put("k2", 1000.0, r2, now=100.0)
            self.assertIs(auth_mod._cache_get("k1", 101.0), r1)
            auth_mod._cache_put("k3", 1000.0, r3, now=102.0)
            self.assertIsNone(auth_mod._cache_get("k2", 103.0))
            self.assertIs(auth_mod._cache_get("k1", 103.0), r1)
            self.assertIs(auth_mod._cache_get("k3", 103.0), r3)
            self.assertIsNone(auth_mod._cache_get("k1", 1001.0))
        auth_mod.clear_auth_cache()

    def test_team_denial_token_cache_bounded(self):
        """Team-denial responses use _cache_put so _TOKEN_CACHE stays bounded by MAX_TOKEN_CACHE_ENTRIES."""
        import json as _json
        from server import auth as auth_mod

        class _FakeResp:
            def __init__(self, payload: dict):
                self._raw = _json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=10.0):
            url = req.full_url
            if url.endswith("/user"):
                return _FakeResp({"login": "alice"})
            if "/teams/" in url:
                return _FakeResp({"state": "pending"})
            return _FakeResp({"state": "active"})

        auth_mod.clear_auth_cache()
        try:
            with (
                patch.object(auth_mod, "MAX_TOKEN_CACHE_ENTRIES", 2),
                patch.object(auth_mod.urllib.request, "urlopen", side_effect=_fake_urlopen),
                patch.dict(
                    os.environ,
                    {"AGYIS_GITHUB_ORG": "example-org", "AGYIS_GITHUB_TEAM": "core", "AGYIS_HUB_TEST_AUTH": "0"},
                    clear=False,
                ),
            ):
                for tok in ("tok-team-1", "tok-team-2", "tok-team-3"):
                    res = auth_mod.verify_github_token(tok)
                    self.assertFalse(res.authenticated)
                    self.assertEqual(res.status_code, 403)
                self.assertEqual(len(auth_mod._TOKEN_CACHE), 2)
        finally:
            auth_mod.clear_auth_cache()

    def test_server_app_import_zero_files_and_cors_config_stubbed(self):
        """Verifies server.app import creates zero DB files and configures fail-closed/allowlist CORS."""
        import importlib
        from pathlib import Path
        import sys
        import tempfile
        import types

        class _StubApp:
            def __init__(self, routes=None, middleware=None, lifespan=None):
                self.routes = routes or []
                self.middleware = middleware or []
                self.lifespan = lifespan
                self.state = types.SimpleNamespace()

        st_mod = types.ModuleType("starlette")
        st_apps = types.ModuleType("starlette.applications")
        st_apps.Starlette = _StubApp
        st_mw = types.ModuleType("starlette.middleware")
        st_mw.Middleware = lambda cls, **kw: (cls, kw)
        st_cors = types.ModuleType("starlette.middleware.cors")
        st_cors.CORSMiddleware = object()
        st_req = types.ModuleType("starlette.requests")
        st_req.Request = object
        st_resp = types.ModuleType("starlette.responses")
        st_resp.JSONResponse = lambda content, status_code=200: (content, status_code)
        st_rt = types.ModuleType("starlette.routing")
        st_rt.Route = lambda path, endpoint, methods=None: (path, endpoint, methods)
        fake_mods = {
            "starlette": st_mod,
            "starlette.applications": st_apps,
            "starlette.middleware": st_mw,
            "starlette.middleware.cors": st_cors,
            "starlette.requests": st_req,
            "starlette.responses": st_resp,
            "starlette.routing": st_rt,
        }
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "hub.db"
            with patch.dict(
                os.environ,
                {"DATABASE_URL": "", "AGYIS_HUB_DB_PATH": str(db_file), "AGYIS_CORS_ORIGINS": ""},
                clear=False,
            ), patch.dict(sys.modules, fake_mods):
                sys.modules.pop("server.app", None)
                mod = importlib.import_module("server.app")
                self.assertIsNone(mod.app.state.storage)
                self.assertFalse(db_file.exists())
                self.assertEqual(mod.app.middleware, [])
                with patch.dict(os.environ, {"AGYIS_CORS_ORIGINS": "https://app.example.com"}, clear=False):
                    app_open = mod.create_app("sqlite:///:memory:")
                    try:
                        self.assertEqual(len(app_open.middleware), 1)
                        self.assertEqual(app_open.middleware[0][1]["allow_origins"], ["https://app.example.com"])
                        self.assertFalse(app_open.middleware[0][1]["allow_credentials"])
                    finally:
                        app_open.state.storage.close()
                sys.modules.pop("server.app", None)

    def test_schema_and_utc_normalization_parity(self):
        """Verifies column-list parity across harness/server schemas and normalize_utc_iso."""
        from pathlib import Path
        import re
        import sqlite3
        from harness.telemetry.models import normalize_utc_iso as harness_norm
        from server.storage_queries import (
            _INTERV_COLS,
            _SESSION_COLS,
            _STEP_COLS,
            _TOOL_COLS,
            normalize_utc_iso as server_norm,
        )

        repo_root = Path(__file__).resolve().parents[2]
        harness_sql = (repo_root / "harness" / "telemetry" / "assets" / "schema.sql").read_text(encoding="utf-8")
        sqlite_sql = (repo_root / "server" / "assets" / "sqlite_schema.sql").read_text(encoding="utf-8")
        pg_sql = (repo_root / "server" / "assets" / "postgres_schema.sql").read_text(encoding="utf-8")

        def _sqlite_cols(sql_text: str, table: str) -> tuple[str, ...]:
            conn = sqlite3.connect(":memory:")
            try:
                conn.executescript(sql_text)
                return tuple(r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall())
            finally:
                conn.close()

        def _pg_cols(sql_text: str, table: str) -> tuple[str, ...]:
            m = re.search(rf"CREATE TABLE IF NOT EXISTS {table}\s*\((.*?)\);", sql_text, re.DOTALL)
            self.assertIsNotNone(m, f"Missing table {table} in postgres_schema.sql")
            cols = []
            for raw_line in m.group(1).splitlines():
                line = raw_line.strip().rstrip(",")
                if not line or line.startswith("--"):
                    continue
                first = line.split()[0].upper()
                if first in ("PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT"):
                    continue
                cols.append(line.split()[0])
            return tuple(cols)

        table_map = {
            "sessions": _SESSION_COLS,
            "steps": _STEP_COLS,
            "tool_calls": _TOOL_COLS,
            "user_interventions": _INTERV_COLS,
        }
        def _strip_surrogate_id(cols: tuple[str, ...], table: str) -> tuple[str, ...]:
            if table in ("steps", "tool_calls", "user_interventions") and cols and cols[0] == "id":
                return cols[1:]
            return cols

        for table, expected in table_map.items():
            self.assertEqual(
                _strip_surrogate_id(_sqlite_cols(sqlite_sql, table), table),
                expected,
                f"sqlite_schema.sql mismatch for {table}",
            )
            self.assertEqual(
                _strip_surrogate_id(_pg_cols(pg_sql, table), table),
                expected,
                f"postgres_schema.sql mismatch for {table}",
            )
            h_cols = _strip_surrogate_id(_sqlite_cols(harness_sql, table), table)
            if table == "sessions":
                # local_dirty is a client-only sync tracking column stripped from wire payloads
                h_cols = tuple(c for c in h_cols if c != "local_dirty")
            if table == "sessions" and "server_seq" not in h_cols:
                self.assertEqual(h_cols + ("server_seq",), expected, f"harness schema.sql mismatch for {table}")
            else:
                self.assertEqual(h_cols, expected, f"harness schema.sql mismatch for {table}")

        samples = [
            None,
            "",
            "2026-04-02T10:00:00Z",
            "2026-04-02T12:00:00+02:00",
            "2026-04-02T10:00:00.123456Z",
            "2026-04-02T10:00:00",
            "not-a-timestamp",
        ]
        for s in samples:
            self.assertEqual(harness_norm(s), server_norm(s), f"normalize_utc_iso mismatch for {s!r}")

    def test_verify_github_token_missing_org_returns_503(self):
        """Kills return_stub mutant when AGYIS_GITHUB_ORG is unset."""
        from server.auth import verify_github_token

        with patch.dict(os.environ, {"AGYIS_GITHUB_ORG": ""}, clear=False):
            res = verify_github_token("ghp_dummy")
            self.assertIsNotNone(res)
            self.assertFalse(res.authenticated)
            self.assertEqual(res.status_code, 503)

    @unittest.skipUnless(HAS_SERVER_DEPS, "Starlette or server dependencies not installed")  # agyis: no-smell SM006
    def test_legacy_psl_env_vars_fail_fast_without_fallback(self):
        """P1-CI-5: legacy PSL_* variables fail fast with explicit AGYIS_* migration error."""
        from server.auth import LEGACY_ENV_RENAMES, _resolve_max_token_cache_entries, verify_github_token

        for legacy_var, new_var in LEGACY_ENV_RENAMES.items():
            with patch.dict(
                os.environ,
                {legacy_var: "legacy-value", new_var: ""},
                clear=False,
            ):
                with self.assertRaises(RuntimeError) as ctx_app:
                    create_app("sqlite:///:memory:")
                self.assertIn(legacy_var, str(ctx_app.exception))
                self.assertIn(new_var, str(ctx_app.exception))

                if legacy_var == "PSL_AUTH_CACHE_MAX_ENTRIES":
                    with self.assertRaises(RuntimeError) as ctx_cache:
                        _resolve_max_token_cache_entries()
                    self.assertIn(new_var, str(ctx_cache.exception))
                elif legacy_var != "PSL_CORS_ORIGINS":
                    with self.assertRaises(RuntimeError) as ctx_auth:
                        verify_github_token("test-token-alice")
                    self.assertIn(new_var, str(ctx_auth.exception))

        # When both legacy and new AGYIS_* variable are set, new AGYIS_* takes precedence cleanly
        with patch.dict(
            os.environ,
            {
                "PSL_GITHUB_ORG": "legacy-org",
                "AGYIS_GITHUB_ORG": "example-org",
                "PSL_HUB_TEST_AUTH": "0",
                "AGYIS_HUB_TEST_AUTH": "1",
            },
            clear=False,
        ):
            app_ok = create_app("sqlite:///:memory:")
            try:
                res = verify_github_token("test-token-alice")
                self.assertTrue(res.authenticated)
                self.assertEqual(res.org, "example-org")
            finally:
                app_ok.state.storage.close()


if __name__ == "__main__":
    unittest.main()
