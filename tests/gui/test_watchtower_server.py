# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic HTTP & SSE contract tests for /api/v2/watchtower/* endpoints."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

import pytest

from harness.gui.server import _ALLOWED_PLAYBACK_ASSETS, TrajectoryServer
from harness.watchtower.engine import SCHEMA_VERSION, WatchtowerEngine
from tests.helpers.env import isolated_feature_env

pytestmark = pytest.mark.unit


class _TrackingWatchtowerEngine(WatchtowerEngine):
    """WatchtowerEngine subclass recording force_slow calls for ?refresh=1 verification."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.force_slow_calls: list[bool] = []

    def get_state(self, force_slow: bool = False) -> dict:
        self.force_slow_calls.append(bool(force_slow))
        return super().get_state(force_slow=force_slow)


def _seed_brain(brain_dir: Path) -> None:
    logs = brain_dir / "convo-wt-sse-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "transcript.jsonl").write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Watchtower SSE smoke thread"}) + "\n",
        encoding="utf-8",
    )


class TestWatchtowerV2ApiServer(unittest.TestCase):
    """End-to-end hermetic tests for /api/v2/watchtower/{state,pulse,stream}."""

    def _request(
        self,
        port: int,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def test_playback_asset_allowlist_includes_hud_fleet_only(self) -> None:
        self.assertIn("hud_fleet.js", _ALLOWED_PLAYBACK_ASSETS)
        self.assertNotIn("mcp_app_hud.html", _ALLOWED_PLAYBACK_ASSETS)
        self.assertNotIn("mcp_app_card.html", _ALLOWED_PLAYBACK_ASSETS)

    def test_state_pulse_stream_security_and_flag_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            ws.mkdir()
            state_dir.mkdir()
            _seed_brain(brain_dir)
            (state_dir / "macro_verdict.json").write_text(
                json.dumps({"tick": 7, "verdict": "Steady fleet", "focus": "SSE"}),
                encoding="utf-8",
            )
            engine = _TrackingWatchtowerEngine(
                brain_dir=brain_dir,
                state_dir=state_dir,
                telemetry_db=root / "missing_telemetry.db",
                opencode_db=root / "missing_opencode.db",
                repo_roots=[],
                enable_systemd_probe=False,
                enable_disk_probe=False,
                home_dir=root,
            )
            with isolated_feature_env(root / "cfg", {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                srv = TrajectoryServer(
                    ("127.0.0.1", 0),
                    brain_dir=brain_dir,
                    workspace_root=ws,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                port = srv.server_port
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                t.start()
                try:
                    # GET /api/v2/watchtower/state (cached + ?refresh=1)
                    code, hdrs, body = self._request(
                        port,
                        "GET",
                        "/api/v2/watchtower/state",
                        {"Origin": "http://127.0.0.1:40624"},
                    )
                    self.assertEqual(code, 200)
                    self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "http://127.0.0.1:40624")
                    self.assertNotEqual(hdrs.get("Access-Control-Allow-Origin"), "*")
                    self.assertEqual(hdrs.get("Vary"), "Origin")
                    state = json.loads(body)
                    self.assertEqual(state["schema_version"], SCHEMA_VERSION)
                    self.assertEqual(state["macro"]["tick"], 7)
                    self.assertEqual(engine.force_slow_calls[-1], False)

                    code, _, body = self._request(port, "GET", "/api/v2/watchtower/state?refresh=1")
                    self.assertEqual(code, 200)
                    self.assertEqual(json.loads(body)["schema_version"], SCHEMA_VERSION)
                    self.assertEqual(engine.force_slow_calls[-1], True)

                    # GET /api/v2/watchtower/pulse
                    code, _, body = self._request(port, "GET", "/api/v2/watchtower/pulse")
                    self.assertEqual(code, 200)
                    pulse = json.loads(body)
                    self.assertEqual(pulse["schema_version"], SCHEMA_VERSION)
                    self.assertEqual(pulse["tick"], 7)
                    for key in ("ts", "p0", "p1", "p2", "retired", "git_hot", "git_age_s", "oc_age_s", "load1"):
                        self.assertIn(key, pulse)

                    # GET /api/v2/watchtower/stream?max_events=2&interval=0.05
                    code, hdrs, body = self._request(
                        port,
                        "GET",
                        "/api/v2/watchtower/stream?max_events=2&interval=0.05",
                        {"Origin": "http://127.0.0.1:40624"},
                    )
                    self.assertEqual(code, 200)
                    self.assertIn("text/event-stream", hdrs.get("Content-Type", ""))
                    self.assertEqual(hdrs.get("Cache-Control"), "no-cache")
                    self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "http://127.0.0.1:40624")
                    self.assertEqual(hdrs.get("Vary"), "Origin")

                    text = body.decode("utf-8")
                    frames = [chunk for chunk in text.split("\n\n") if chunk]
                    self.assertEqual(len(frames), 2, f"Expected 2 SSE frames, got: {frames!r}")
                    self.assertTrue(frames[0].startswith("data: "))
                    stream_payload = json.loads(frames[0][len("data: "):])
                    self.assertEqual(stream_payload["schema_version"], SCHEMA_VERSION)
                    self.assertEqual(frames[1], ": keepalive")

                    # Disallowed Origin / Sec-Fetch-Site / Referer -> 403
                    for bad_hdrs in (
                        {"Origin": "https://evil.example"},
                        {"Sec-Fetch-Site": "cross-site"},
                        {"Referer": "https://evil.example/leak"},
                    ):
                        code, _, _ = self._request(port, "GET", "/api/v2/watchtower/state", bad_hdrs)
                        self.assertEqual(code, 403, f"Expected 403 for {bad_hdrs}")
                    code, _, _ = self._request(
                        port,
                        "GET",
                        "/api/v2/watchtower/stream?max_events=1&interval=0.05",
                        {"Origin": "https://evil.example"},
                    )
                    self.assertEqual(code, 403)

                    # Read-only: 405 on POST/PUT/DELETE/PATCH
                    for method in ("POST", "PUT", "DELETE", "PATCH"):
                        code, _, body = self._request(port, method, "/api/v2/watchtower/state")
                        self.assertEqual(code, 405, f"Expected 405 for {method}")
                        self.assertIn("read-only", body.decode("utf-8"))

                    # Unknown v2 route -> 404
                    code, _, _ = self._request(port, "GET", "/api/v2/watchtower/unknown")
                    self.assertEqual(code, 404)

                    # Disabled watchtower_v2 flag -> 503
                    os.environ["AGYIS_FEATURE_WATCHTOWER_V2"] = "0"
                    code, _, _ = self._request(port, "GET", "/api/v2/watchtower/state")
                    self.assertEqual(code, 503)
                finally:
                    os.environ.pop("AGYIS_FEATURE_WATCHTOWER_V2", None)
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2.0)
                self.assertTrue(srv._stop_event.is_set())

    def test_watchtower_v2_engine_errors_return_500_and_close_stream_cleanly(self) -> None:
        class _FailingEngine:
            def get_state(self, force_slow: bool = False) -> dict:
                raise RuntimeError("scanner exploded")

            def get_pulse(self) -> dict:
                raise RuntimeError("pulse exploded")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            ws.mkdir()
            state_dir.mkdir()
            brain_dir.mkdir()
            with isolated_feature_env(root / "cfg", {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                srv = TrajectoryServer(
                    ("127.0.0.1", 0),
                    brain_dir=brain_dir,
                    workspace_root=ws,
                    state_dir=state_dir,
                    watchtower_engine=_FailingEngine(),
                )
                port = srv.server_port
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                t.start()
                try:
                    code_st, _, body_st = self._request(port, "GET", "/api/v2/watchtower/state")
                    self.assertEqual(code_st, 500)
                    self.assertEqual(json.loads(body_st), {"error": "Watchtower state unavailable"})

                    code_pl, _, body_pl = self._request(port, "GET", "/api/v2/watchtower/pulse")
                    self.assertEqual(code_pl, 500)
                    self.assertEqual(json.loads(body_pl), {"error": "Watchtower state unavailable"})

                    code_sse, _, body_sse = self._request(port, "GET", "/api/v2/watchtower/stream?max_events=2&interval=0.05")
                    self.assertEqual(code_sse, 200)
                    self.assertEqual(body_sse, b"")
                finally:
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2.0)
                self.assertTrue(srv._stop_event.is_set())


if __name__ == "__main__":
    unittest.main()
