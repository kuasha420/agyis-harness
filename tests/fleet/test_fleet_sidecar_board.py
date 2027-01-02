#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic integration tests for `sidecars/fleet_board/` and `harness/fleet/board_server.py`."""

from __future__ import annotations

import http.client
import importlib.resources
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import quote

import harness.fleet.board_server as board_server_mod

from harness.fleet.board_client import (
    remote_crosstalk_send,
    remote_crosstalk_threads,
)
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import (
    HTML_CSP,
    MAX_FRAME_BYTES,
    FleetBoardServer,
    _enrich_fleet_snapshot,
    discover_active_broker,
    register_fleet_token,
    start_ephemeral_broker,
    unregister_fleet_token,
)
from harness.fleet.board_wakeups import WakeupCoalescer
from harness.fleet.status import write_fleet_nodes_snapshot
import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SIDECAR_DIR = REPO_ROOT / "sidecars" / "fleet_board"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
WEBP_MAGIC = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00"


def _http_request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        req_headers = dict(headers or {})
        payload: bytes | None = raw_body
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        if payload is not None:
            req_headers["Content-Length"] = str(len(payload))
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, body
    finally:
        conn.close()


class TestFleetSidecarBoard(unittest.TestCase):
    """End-to-end loopback tests for FleetBoardServer, security invariants, and sidecar manifest."""

    def setUp(self) -> None:
        self._saved_ls_env = {
            k: os.environ.pop(k, None)
            for k in ("ANTIGRAVITY_AGENTAPI_EXE", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")
        }
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.db_path = self.base / "board.db"
        self.brain_root = self.base / "brain"
        self.brain_root.mkdir(parents=True, exist_ok=True)
        self.broker_file = self.base / "fleet" / "broker.json"
        self.token_file = self.base / "fleet" / "broker_tokens.json"
        self.nodes_file = self.base / "fleet_nodes.json"
        self.ui_token = "ui_secret_token_9f8e7d6c"
        self.db = FleetBoardDB(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        for k, v in self._saved_ls_env.items():
            if v is not None:
                os.environ[k] = v

    def _start_server(self, **overrides) -> FleetBoardServer:
        cfg = {
            "port": 0,
            "mode": "sidecar",
            "board_db": self.db,
            "brain_root": self.brain_root,
            "broker_file": self.broker_file,
            "token_file": self.token_file,
            "nodes_file": self.nodes_file,
            "ui_token": self.ui_token,
            "fleet_token": "",
        }
        cfg.update(overrides)
        return FleetBoardServer(**cfg).start()

    def test_sidecar_manifest_schema_launcher_and_plugin_validate(self) -> None:
        sidecar_json_path = SIDECAR_DIR / "sidecar.json"
        launcher_path = SIDECAR_DIR / "launcher.py"
        self.assertTrue(sidecar_json_path.is_file(), "Missing sidecars/fleet_board/sidecar.json")
        self.assertTrue(launcher_path.is_file(), "Missing sidecars/fleet_board/launcher.py")

        cfg = json.loads(sidecar_json_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg.get("command"), "python3")
        self.assertEqual(cfg.get("args"), ["launcher.py"])
        self.assertEqual(cfg.get("restart_policy"), "always")
        self.assertEqual(cfg.get("display_name"), "Fleet")
        self.assertTrue(cfg.get("has_web_ui"))
        # Enabled-by-default invariant: MUST omit agent_permissions and arguments
        self.assertNotIn("agent_permissions", cfg)
        self.assertNotIn("arguments", cfg)
        views = cfg.get("ui_config", {}).get("views", [])
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0].get("path"), "/")
        self.assertEqual(views[0].get("entrypoint"), "SIDECAR_UI_ENTRYPOINT_AUX_PANE")
        self.assertEqual(views[0].get("title"), "Fleet")

        # Launcher must be executable and resolve plugin root
        if os.name == "posix":
            mode = stat.S_IMODE(launcher_path.stat().st_mode)
            self.assertTrue(bool(mode & stat.S_IXUSR), f"launcher.py must be executable, got {oct(mode)}")
        launcher_src = launcher_path.read_text(encoding="utf-8")
        self.assertIn("AGYIS_PLUGIN_ROOT", launcher_src)
        self.assertIn("harness.fleet.board_server", launcher_src)

        # Reject non-loopback host bind strictly
        with self.assertRaises(ValueError):
            FleetBoardServer(host="0.0.0.0", port=0, board_db=self.db, brain_root=self.brain_root)

        agy_bin = shutil.which("agy")
        if agy_bin:
            proc = subprocess.run(
                [agy_bin, "plugin", "validate", ".", "--strict", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=10.0,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            report = json.loads(proc.stdout)
            self.assertEqual(report.get("findings"), [])
            self.assertEqual(report.get("components", {}).get("sidecars"), 1)

    def test_static_assets_preload_alias_csp_and_health(self) -> None:
        with self._start_server() as srv:
            st, hdrs, body = _http_request(srv.port, "GET", "/")
            self.assertEqual(st, 200)
            self.assertIn("text/html", hdrs.get("content-type", ""))
            self.assertEqual(HTML_CSP, "frame-src 'none'; child-src 'none'")
            self.assertEqual(hdrs.get("content-security-policy"), HTML_CSP)
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
            self.assertIn(b"Fleet Board", body)
            self.assertIn(b'id="theme-toggle"', body)

            st_b, hdrs_b, bridge_js = _http_request(srv.port, "GET", "/bridge.js")
            st_p, hdrs_p, preload_js = _http_request(srv.port, "GET", "/preload.js")
            self.assertEqual(st_b, 200)
            self.assertEqual(st_p, 200)
            self.assertEqual(bridge_js, preload_js)
            self.assertIn("javascript", hdrs_p.get("content-type", ""))

            for route, marker in (
                ("/styles.css", b".goal-ring-fg.is-done"),
                ("/dom.js", b"fmtHostLabel"),
                ("/hive.js", b"resolveSubSwarm"),
                ("/app.js", b"Live \xc2\xb7 Poll"),
                ("/graph.js", b"createGraphController"),
                ("/raw.js", b"createRawInspector"),
            ):
                code, hdrs_r, raw = _http_request(srv.port, "GET", route)
                self.assertEqual(code, 200, f"Failed static route {route}")
                self.assertIn(marker, raw)
                if route == "/raw.js":
                    self.assertIn("application/javascript", hdrs_r.get("content-type", ""))
                    self.assertIn(b"computeJsonDiff", raw)

            st_h, _, raw_h = _http_request(srv.port, "GET", "/health")
            self.assertEqual(st_h, 200)
            health = json.loads(raw_h.decode("utf-8"))
            self.assertTrue(health["ok"])
            self.assertEqual(health["host"], "127.0.0.1")
            self.assertEqual(health["port"], srv.port)
            self.assertEqual(health["mode"], "sidecar")

            st_404, _, _ = _http_request(srv.port, "GET", "/nonexistent")
            self.assertEqual(st_404, 404)

    def test_api_fleet_empty_full_hw_enrichment_etag_and_delta(self) -> None:
        with self._start_server() as srv:
            # 1) Empty DB snapshot
            st, _, raw = _http_request(srv.port, "GET", "/api/fleet", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st, 200)
            empty_snap = json.loads(raw.decode("utf-8"))
            self.assertFalse(empty_snap["unchanged"])
            self.assertIsNone(empty_snap["fleet"])
            self.assertEqual(empty_snap["fleets"], [])
            for key in ("unchanged", "delta", "etag", "fleets", "fleet", "plan", "channels", "members", "messages", "screenshots", "harvests", "alerts", "sub_swarms", "nodes", "quota"):
                self.assertIn(key, empty_snap)

            # Invalid UI token on /api/fleet rejected with 401
            st_bad, _, _ = _http_request(srv.port, "GET", "/api/fleet", headers={"X-Sidecar-Token": "wrong_tok"})
            self.assertEqual(st_bad, 401)

            # 2) Populate fleet + members + cached fleet_nodes.json + screenshot
            shot_file = self.brain_root / "conv-1" / "frame.png"
            shot_file.parent.mkdir(parents=True, exist_ok=True)
            shot_file.write_bytes(PNG_MAGIC)
            self.nodes_file.write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"alias": "laptop-gpu", "reachable": True, "gpu": "RTX 3050 Mobile", "ram_used_mb": 6144, "ram_total_mb": 32768, "cpu_load": "0.65", "cpu_cores": 12, "latency_ms": 4.2},
                        ],
                        "quota": {"available": True, "decision": "allow", "remaining_pct": 82.5, "recommended_effort": "high"},
                    }
                ),
                encoding="utf-8",
            )
            fleet = self.db.create_fleet("Wave 6 Sidecar Test", fleet_id="flt_srv_1", coordinator_cid="cid-1", repo_root="/srv/repo")
            self.db.set_plan(fleet["fleet_id"], {"goal": {"title": "Ship Sidecar", "line": "Pure stdlib"}, "tasks": {"worker-1": "Run tests"}, "threads": []})
            self.db.upsert_member(fleet["fleet_id"], "coordinator", node_alias="anchor", role="coordinator", transport="local", local=True, state="working")
            self.db.upsert_member(fleet["fleet_id"], "worker-1", node_alias="laptop-gpu", role="worker", transport="headless_stream", state="working", branch_name="fleet/flt_srv_1/worker-1")
            self.db.record_harvest(fleet["fleet_id"], "worker-1", branch_name="fleet/flt_srv_1/worker-1", status="landed", gate2_verdict="PASS")
            self.db.record_harvest(fleet["fleet_id"], "worker-2", branch_name="refs/remotes/fleet/flt_srv_1/worker-2", status="landed", gate2_verdict="PASS")
            self.db.record_harvest(fleet["fleet_id"], "worker-3", branch_name="feature/plain-branch", status="landed", gate2_verdict="PASS")
            m1 = self.db.post_message(fleet["fleet_id"], "coordinator", "@worker-1 start")
            m2 = self.db.post_message(fleet["fleet_id"], "worker-1", f"@coordinator progress\nScreenshot: {shot_file} | Live board")

            st_f, _, raw_f = _http_request(srv.port, "GET", f"/api/fleet?fleet_id={fleet['fleet_id']}", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_f, 200)
            full = json.loads(raw_f.decode("utf-8"))
            self.assertFalse(full["unchanged"])
            self.assertFalse(full["delta"])
            self.assertEqual(len(full["etag"]), 32)
            self.assertEqual(len(full["messages"]), 2)
            self.assertEqual(full["quota"]["remaining_pct"], 82.5)
            self.assertEqual(full["nodes"][0]["gpu"], "RTX 3050 Mobile")
            harvest_cmds = {h["worker_name"]: h.get("merge_command") for h in full["harvests"]}
            self.assertEqual(harvest_cmds["worker-1"], "git merge --no-ff -S refs/remotes/fleet/flt_srv_1/worker-1")
            self.assertEqual(harvest_cmds["worker-2"], "git merge --no-ff -S refs/remotes/fleet/flt_srv_1/worker-2")
            self.assertEqual(harvest_cmds["worker-3"], "git merge --no-ff -S feature/plain-branch")
            w1 = next(m for m in full["members"] if m["name"] == "worker-1")
            self.assertEqual(w1["hw"]["gpu"], "RTX 3050 Mobile")
            self.assertTrue(w1["hw"]["reachable"])
            self.assertEqual(w1["owner"]["label"], "worker-1@laptop-gpu")
            self.assertEqual(len(full["screenshots"]), 1)
            self.assertIn(f"token={self.ui_token}", full["screenshots"][0]["url"])

            # Without UI token, /api/fleet must never leak ui_token inside screenshot URLs
            st_anon, _, raw_anon = _http_request(srv.port, "GET", f"/api/fleet?fleet_id={fleet['fleet_id']}")
            self.assertEqual(st_anon, 200)
            anon = json.loads(raw_anon.decode("utf-8"))
            self.assertNotIn(self.ui_token, anon["screenshots"][0]["url"])

            # 3) Unchanged ETag short-circuit
            st_u, _, raw_u = _http_request(srv.port, "GET", f"/api/fleet?fleet_id={fleet['fleet_id']}&etag={full['etag']}", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_u, 200)
            unch = json.loads(raw_u.decode("utf-8"))
            self.assertTrue(unch["unchanged"])
            self.assertEqual(unch["etag"], full["etag"])

            # 4) Delta polling after new post
            m3 = self.db.post_message(fleet["fleet_id"], "worker-1", "@coordinator [done] all green")
            st_d, _, raw_d = _http_request(
                srv.port,
                "GET",
                f"/api/fleet?fleet_id={fleet['fleet_id']}&etag={full['etag']}&since={m2['seq']}",
                headers={"X-Sidecar-Token": self.ui_token},
            )
            self.assertEqual(st_d, 200)
            delta = json.loads(raw_d.decode("utf-8"))
            self.assertFalse(delta["unchanged"])
            self.assertTrue(delta["delta"])
            self.assertNotEqual(delta["etag"], full["etag"])
            self.assertEqual([m["seq"] for m in delta["messages"]], [m3["seq"]])
            self.assertEqual(m1["seq"] + 2, m3["seq"])

    def test_board_post_read_activity_auth_and_origin_guards(self) -> None:
        fleet = self.db.create_fleet("Auth Fleet", fleet_id="flt_auth_1")
        self.db.create_fleet("Other Fleet", fleet_id="flt_other_2")
        self.db.upsert_member("flt_auth_1", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_auth_1", "worker-a", node_alias="laptop", role="worker", state="waiting")

        wake_events: list[tuple[str, int]] = []
        with self._start_server(on_post=lambda fid, msg: wake_events.append((fid, msg["seq"]))) as srv:
            tok_a = register_fleet_token("flt_auth_1", "fleet_bearer_secret_a", token_file=self.token_file)
            tok_other = register_fleet_token("flt_other_2", "fleet_bearer_secret_b", token_file=self.token_file)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)

            # Valid UI token + loopback Origin -> 201
            st1, _, raw1 = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"X-Sidecar-Token": self.ui_token, "Origin": f"http://127.0.0.1:{srv.port}"},
                json_body={"fleet_id": "flt_auth_1", "agent": "coordinator", "text": "@worker-a begin phase 3"},
            )
            self.assertEqual(st1, 201)
            p1 = json.loads(raw1.decode("utf-8"))
            self.assertTrue(p1["ok"])
            self.assertEqual(p1["mentions"], ["worker-a"])
            self.assertEqual(p1["wake_targets"], ["worker-a"])
            self.assertEqual(wake_events, [("flt_auth_1", p1["seq"])])

            # Valid Bearer token (no Origin, simulating SSH -R curl/worker) -> 201
            st2, _, raw2 = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"Authorization": f"Bearer {tok_a}"},
                json_body={"fleet_id": "flt_auth_1", "agent": "worker-a", "text": "@coordinator [done] finished"},
            )
            self.assertEqual(st2, 201)
            p2 = json.loads(raw2.decode("utf-8"))
            self.assertEqual(p2["wake_targets"], ["coordinator"])

            # Invalid tokens & cross-fleet bearer token -> 401
            for bad_hdrs in (
                {},
                {"X-Sidecar-Token": "bad_ui"},
                {"Authorization": "Bearer wrong_bearer"},
                {"Authorization": f"Bearer {tok_other}"},
            ):
                st_u, _, _ = _http_request(
                    srv.port, "POST", "/api/board/post",
                    headers=bad_hdrs,
                    json_body={"fleet_id": "flt_auth_1", "text": "unauthorized"},
                )
                self.assertEqual(st_u, 401, f"Expected 401 for headers={bad_hdrs}")

            # Foreign Origin MUST be rejected with 403 even with valid UI token
            for bad_origin in ("https://evil.example", "http://192.168.1.50:8080", "http://localhost.evil.com"):
                st_o, _, _ = _http_request(
                    srv.port, "POST", "/api/board/post",
                    headers={"X-Sidecar-Token": self.ui_token, "Origin": bad_origin},
                    json_body={"fleet_id": "flt_auth_1", "text": "csrf attempt"},
                )
                self.assertEqual(st_o, 403, f"Expected 403 for Origin={bad_origin}")

            # Bearer-authenticated /api/board/read & ?status=1 status table view
            st_r, _, raw_r = _http_request(
                srv.port, "GET", "/api/board/read?fleet_id=flt_auth_1&since=0",
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            self.assertEqual(st_r, 200)
            read_data = json.loads(raw_r.decode("utf-8"))
            self.assertEqual(len(read_data["messages"]), 2)

            st_rs, _, raw_rs = _http_request(
                srv.port, "GET", "/api/board/read?fleet_id=flt_auth_1&status=1",
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            self.assertEqual(st_rs, 200)
            status_data = json.loads(raw_rs.decode("utf-8"))
            self.assertTrue(status_data["ok"])
            self.assertEqual(status_data["fleet_id"], "flt_auth_1")
            self.assertEqual(len(status_data["members"]), 2)
            self.assertIn("| `worker-a` |", status_data["markdown"])

            st_r401, _, _ = _http_request(srv.port, "GET", "/api/board/read?fleet_id=flt_auth_1")
            self.assertEqual(st_r401, 401)

            # Bearer-authenticated /api/board/activity heartbeat
            st_act, _, raw_act = _http_request(
                srv.port, "POST", "/api/board/activity",
                headers={"Authorization": f"Bearer {tok_a}"},
                json_body={"fleet_id": "flt_auth_1", "member": "worker-a", "state": "working", "activity": "Running unit tests", "steps": 7, "tokens_used": 14500},
            )
            self.assertEqual(st_act, 200)
            act_data = json.loads(raw_act.decode("utf-8"))
            self.assertEqual(act_data["member"]["steps"], 7)
            self.assertEqual(act_data["member"]["tokens_used"], 14500)
            self.assertEqual(act_data["member"]["activity"], "Running unit tests")

            # /api/board/activity rejects UI-token-only requests with 401
            st_act_ui, _, _ = _http_request(
                srv.port, "POST", "/api/board/activity",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"fleet_id": "flt_auth_1", "member": "worker-a", "activity": "nope"},
            )
            self.assertEqual(st_act_ui, 401)

            # Revoking token immediately rejects subsequent Bearer calls
            self.assertTrue(unregister_fleet_token("flt_auth_1", token_file=self.token_file))
            st_rev, _, _ = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"Authorization": f"Bearer {tok_a}"},
                json_body={"fleet_id": "flt_auth_1", "text": "after revoke"},
            )
            self.assertEqual(st_rev, 401)

    def test_api_action_kill_land_recover_and_ui_only_gate(self) -> None:
        fleet = self.db.create_fleet("Action Fleet", fleet_id="flt_act_1")
        self.db.upsert_member(fleet["fleet_id"], "worker-x", node_alias="deck", role="worker", state="working")
        landed_calls: list[tuple[str, str, bool]] = []
        recovered_calls: list[str] = []

        def fake_land(fid: str, worker: str, *, run_certify: bool = False, repo_root=None) -> dict:
            landed_calls.append((fid, worker, run_certify))
            if worker == "worker-fail":
                return {"ok": False, "error": "Gate 2 AFF failed"}
            return {"ok": True, "gate2_passed": True, "worker_name": worker}

        def fake_recover(alias: str) -> dict:
            recovered_calls.append(alias)
            if alias == "dead-node":
                return {"ok": False, "error": "SSH controlmaster unreachable"}
            return {"ok": True, "node": alias, "healthy": True}

        with self._start_server(land_handler=fake_land, recover_handler=fake_recover) as srv:
            bearer = register_fleet_token(fleet["fleet_id"], "worker_only_bearer", token_file=self.token_file)

            # Bearer token alone MUST NOT authorize /api/action (UI-token only!)
            st_b, _, _ = _http_request(
                srv.port, "POST", "/api/action",
                headers={"Authorization": f"Bearer {bearer}"},
                json_body={"action": "kill", "fleet_id": fleet["fleet_id"], "member_name": "worker-x"},
            )
            self.assertEqual(st_b, 401)

            # Foreign Origin rejected with 403
            st_o, _, _ = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token, "Origin": "https://evil.test"},
                json_body={"action": "kill", "fleet_id": fleet["fleet_id"], "member_name": "worker-x"},
            )
            self.assertEqual(st_o, 403)

            # Valid kill -> updates DB state to killed
            st_k, _, raw_k = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token, "Origin": "http://localhost:5173"},
                json_body={"action": "kill", "fleet_id": fleet["fleet_id"], "member_name": "worker-x", "reason": "done"},
            )
            self.assertEqual(st_k, 200)
            self.assertEqual(json.loads(raw_k.decode("utf-8"))["member"]["state"], "killed")
            self.assertEqual(self.db.get_member(fleet["fleet_id"], "worker-x")["state"], "killed")

            # Valid land -> invokes land_handler
            st_l, _, raw_l = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token, "Origin": "null"},
                json_body={"action": "land", "fleet_id": fleet["fleet_id"], "worker_name": "worker-x", "run_certify": True},
            )
            self.assertEqual(st_l, 200)
            self.assertTrue(json.loads(raw_l.decode("utf-8"))["ok"])
            self.assertEqual(landed_calls, [(fleet["fleet_id"], "worker-x", True)])

            # Valid recover -> invokes recover_handler
            st_r, _, raw_r = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "recover", "node_alias": "deck"},
            )
            self.assertEqual(st_r, 200)
            self.assertTrue(json.loads(raw_r.decode("utf-8"))["ok"])
            self.assertEqual(recovered_calls, ["deck"])

            # Failing land & recover -> 422 with top-level error string for bridge.js/app.js
            st_lf, _, raw_lf = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "land", "fleet_id": fleet["fleet_id"], "worker_name": "worker-fail"},
            )
            self.assertEqual(st_lf, 422)
            self.assertEqual(json.loads(raw_lf.decode("utf-8")).get("error"), "Gate 2 AFF failed")

            st_rf, _, raw_rf = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "recover", "node_alias": "dead-node"},
            )
            self.assertEqual(st_rf, 422)
            self.assertEqual(json.loads(raw_rf.decode("utf-8")).get("error"), "SSH controlmaster unreachable")

            # Unsupported action -> 400
            st_bad, _, _ = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "rm_rf", "fleet_id": fleet["fleet_id"]},
            )
            self.assertEqual(st_bad, 400)

    def test_api_frame_security_mime_traversal_symlink_and_size_cap(self) -> None:
        valid_png = self.brain_root / "conv-a" / "ok.png"
        valid_webp = self.brain_root / "conv-a" / "ok.webp"
        disallowed_txt = self.brain_root / "conv-a" / "secret.txt"
        oversized_png = self.brain_root / "conv-a" / "huge.png"
        outside_png = self.base / "outside.png"
        escape_link = self.brain_root / "conv-a" / "escape.png"

        valid_png.parent.mkdir(parents=True, exist_ok=True)
        valid_png.write_bytes(PNG_MAGIC)
        valid_webp.write_bytes(WEBP_MAGIC)
        disallowed_txt.write_text("not an image", encoding="utf-8")
        outside_png.write_bytes(PNG_MAGIC)
        from tests.helpers.fs import symlink_or_skip

        symlink_or_skip(self, escape_link, outside_png)
        with open(oversized_png, "wb") as f:
            f.truncate(MAX_FRAME_BYTES + 1)

        with self._start_server() as srv:
            # Valid PNG via ?token= query param
            st_ok, hdrs_ok, raw_ok = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(valid_png), safe='')}&token={quote(self.ui_token, safe='')}"
            )
            self.assertEqual(st_ok, 200)
            self.assertEqual(hdrs_ok.get("content-type"), "image/png")
            self.assertEqual(raw_ok, PNG_MAGIC)

            # Valid WebP via X-Sidecar-Token header
            st_w, hdrs_w, raw_w = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(valid_webp), safe='')}",
                headers={"X-Sidecar-Token": self.ui_token},
            )
            self.assertEqual(st_w, 200)
            self.assertEqual(hdrs_w.get("content-type"), "image/webp")
            self.assertEqual(raw_w, WEBP_MAGIC)

            # Missing or wrong UI token -> 401
            st_401, _, _ = _http_request(srv.port, "GET", f"/api/frame?path={quote(str(valid_png), safe='')}")
            self.assertEqual(st_401, 401)

            # Path traversal outside brain_root -> 403
            traversal_path = f"{self.brain_root}/conv-a/../../outside.png"
            st_trav, _, _ = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(traversal_path, safe='')}&token={self.ui_token}"
            )
            self.assertEqual(st_trav, 403)

            # Symlink inside brain_root targeting outside brain_root -> 403
            st_sym, _, _ = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(escape_link), safe='')}&token={self.ui_token}"
            )
            self.assertEqual(st_sym, 403)

            # Non-image extension inside brain_root -> 403
            st_ext, _, _ = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(disallowed_txt), safe='')}&token={self.ui_token}"
            )
            self.assertEqual(st_ext, 403)

            # Oversized (> 8 MiB) PNG inside brain_root -> 413
            st_big, _, _ = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(oversized_png), safe='')}&token={self.ui_token}"
            )
            self.assertEqual(st_big, 413)

            # Missing PNG inside brain_root -> 404
            missing = self.brain_root / "conv-a" / "missing.png"
            st_404, _, _ = _http_request(
                srv.port, "GET", f"/api/frame?path={quote(str(missing), safe='')}&token={self.ui_token}"
            )
            self.assertEqual(st_404, 404)

    def test_discover_active_broker_ephemeral_mode_0600_and_cleanup(self) -> None:
        self.assertIsNone(discover_active_broker(self.broker_file))
        fleet = self.db.create_fleet("Ephemeral Fleet", fleet_id="flt_eph_1")
        self.db.upsert_member(fleet["fleet_id"], "worker-e", node_alias="laptop", role="worker", state="working")
        secret_png = self.brain_root / "conv-eph" / "secret.png"
        secret_png.parent.mkdir(parents=True, exist_ok=True)
        secret_png.write_bytes(PNG_MAGIC)

        srv = start_ephemeral_broker(
            board_db=self.db,
            brain_root=self.brain_root,
            broker_file=self.broker_file,
            token_file=self.token_file,
            nodes_file=self.nodes_file,
            ui_token="",
            fleet_token="ephemeral_secret",
        )
        try:
            self.assertTrue(self.broker_file.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(self.broker_file.stat().st_mode), 0o600)

            found = discover_active_broker(self.broker_file)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found["pid"], os.getpid())
            self.assertEqual(found["host"], "127.0.0.1")
            self.assertEqual(found["port"], srv.port)
            self.assertEqual(found["mode"], "ephemeral")
            self.assertEqual(found["url"], f"http://127.0.0.1:{srv.port}")

            # Ephemeral / bearer-only mode MUST fail closed (401) on /api/action & /api/frame
            for hdrs in ({}, {"Authorization": "Bearer ephemeral_secret"}):
                st_act, _, _ = _http_request(
                    srv.port, "POST", "/api/action",
                    headers=hdrs,
                    json_body={"action": "kill", "fleet_id": fleet["fleet_id"], "member_name": "worker-e"},
                )
                self.assertEqual(st_act, 401, f"Expected 401 on ephemeral /api/action with hdrs={hdrs}")
                st_fr, _, _ = _http_request(
                    srv.port, "GET", f"/api/frame?path={quote(str(secret_png), safe='')}",
                    headers=hdrs,
                )
                self.assertEqual(st_fr, 401, f"Expected 401 on ephemeral /api/frame with hdrs={hdrs}")
            self.assertEqual(self.db.get_member(fleet["fleet_id"], "worker-e")["state"], "working")

            # Bearer-authenticated worker post still succeeds on ephemeral broker
            st_post, _, _ = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"Authorization": "Bearer ephemeral_secret"},
                json_body={"fleet_id": fleet["fleet_id"], "agent": "worker-e", "text": "ephemeral worker ok"},
            )
            self.assertEqual(st_post, 201)
        finally:
            srv.stop()

        # Sidecar mode with ui_token="" and active bearer fleet_token must ALSO fail closed (401)
        with self._start_server(ui_token="", fleet_token="sidecar_bearer_only") as srv_b:
            st_s_act, _, _ = _http_request(
                srv_b.port, "POST", "/api/action",
                json_body={"action": "kill", "fleet_id": fleet["fleet_id"], "member_name": "worker-e"},
            )
            self.assertEqual(st_s_act, 401)
            st_s_fr, _, _ = _http_request(
                srv_b.port, "GET", f"/api/frame?path={quote(str(secret_png), safe='')}",
            )
            self.assertEqual(st_s_fr, 401)

        # Clean shutdown removes broker.json
        self.assertFalse(self.broker_file.exists())
        self.assertIsNone(discover_active_broker(self.broker_file))

        # Stale / non-loopback broker.json must return None
        self.broker_file.parent.mkdir(parents=True, exist_ok=True)
        self.broker_file.write_text(json.dumps({"pid": 9999999, "host": "127.0.0.1", "port": 44444, "mode": "sidecar"}), encoding="utf-8")
        self.assertIsNone(discover_active_broker(self.broker_file))

        self.broker_file.write_text(json.dumps({"pid": os.getpid(), "host": "0.0.0.0", "port": 44444, "mode": "sidecar"}), encoding="utf-8")
        self.assertIsNone(discover_active_broker(self.broker_file, verify_health=False))

        # Regression Wave 8A: symlink, non-regular file, NUL-byte path, and overflowing pid must return None cleanly
        target_broker = self.base / "fleet" / "real_broker.json"
        target_broker.write_text(json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": 44444, "mode": "sidecar"}), encoding="utf-8")
        from tests.helpers.fs import symlink_or_skip

        symlink_broker = self.base / "fleet" / "symlink_broker.json"
        symlink_or_skip(self, symlink_broker, target_broker)
        self.assertIsNone(discover_active_broker(symlink_broker, verify_health=False))
        self.assertIsNone(discover_active_broker(self.base / "fleet", verify_health=False))
        self.assertIsNone(discover_active_broker(f"{self.broker_file}\x00bad", verify_health=False))

        self.broker_file.write_text(json.dumps({"pid": 10**30, "host": "127.0.0.1", "port": 44444, "mode": "sidecar"}), encoding="utf-8")
        self.assertIsNone(discover_active_broker(self.broker_file, verify_health=False))

    def test_sidecar_auto_wakeup_on_post_and_wake_endpoint(self) -> None:
        fleet = self.db.create_fleet("Wakeup Fleet", fleet_id="flt_wake_1", coordinator_cid="cid-coord-wake")
        self.db.upsert_member("flt_wake_1", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_wake_1", "worker-1", node_alias="laptop", role="worker", state="working")

        delivered: list[tuple[str, str, dict]] = []

        def _fake_ls(cid: str, text: str, ctx: dict) -> dict:
            delivered.append((cid, text, ctx))
            return {"success": True, "transport_used": "agentapi"}

        coalescer = WakeupCoalescer(window_seconds=0.0, ls_sender=_fake_ls, board_db=self.db)
        with self._start_server(wakeup_coalescer=coalescer) as srv:
            tok = register_fleet_token(fleet["fleet_id"], "wake_bearer_secret", token_file=self.token_file)

            # Coordinator brief should NOT wake coordinator
            st_b, _, _ = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"fleet_id": "flt_wake_1", "agent": "coordinator", "kind": "brief", "text": "@worker-1 ship it and reply `@coordinator [done]`"},
            )
            self.assertEqual(st_b, 201)
            self.assertEqual(delivered, [])

            # Remote worker post mentioning @coordinator [done] auto-triggers Desktop LS wake
            st_p, _, raw_p = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={"fleet_id": "flt_wake_1", "agent": "worker-1", "text": "@coordinator [done] tests passing"},
            )
            self.assertEqual(st_p, 201)
            p_data = json.loads(raw_p.decode("utf-8"))
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0][0], "cid-coord-wake")
            self.assertIn(f"[FLEET-WAKE fleet=flt_wake_1 seqs={p_data['seq']}]", delivered[0][1])

            # POST /api/board/wake from local MCP fleet_post triggers Desktop LS wake for new DB message
            mcp_msg = self.db.post_message("flt_wake_1", "worker-1", "@coordinator [stall] waiting on schema")
            st_w, _, raw_w = _http_request(
                srv.port, "POST", "/api/board/wake",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={"fleet_id": "flt_wake_1", "message": mcp_msg},
            )
            self.assertEqual(st_w, 200)
            w_data = json.loads(raw_w.decode("utf-8"))
            self.assertTrue(w_data["ok"])
            self.assertTrue(w_data["woken"])
            self.assertEqual(w_data["wakeup"]["mode"], "desktop_ls")
            self.assertEqual(len(delivered), 2)
            self.assertIn(f"seqs={mcp_msg['seq']}", delivered[1][1])

            # Duplicate /api/board/wake for same seq is idempotently deduplicated
            st_w2, _, raw_w2 = _http_request(
                srv.port, "POST", "/api/board/wake",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={"fleet_id": "flt_wake_1", "message": mcp_msg},
            )
            self.assertEqual(st_w2, 200)
            self.assertFalse(json.loads(raw_w2.decode("utf-8"))["woken"])
            self.assertEqual(len(delivered), 2)

            # Unauthorized /api/board/wake rejected with 401
            st_401, _, _ = _http_request(
                srv.port, "POST", "/api/board/wake",
                json_body={"fleet_id": "flt_wake_1", "message": mcp_msg},
            )
            self.assertEqual(st_401, 401)

    def test_board_wake_ignores_caller_coordinator_cid_override(self) -> None:
        bound_fleet = self.db.create_fleet("Bound Fleet", fleet_id="flt_wake_bound", coordinator_cid="cid-coord-bound")
        unbound_fleet = self.db.create_fleet("Unbound Fleet", fleet_id="flt_wake_unbound", coordinator_cid="")
        self.db.upsert_member("flt_wake_bound", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_wake_bound", "worker-1", node_alias="laptop", role="worker", state="working")
        self.db.upsert_member("flt_wake_unbound", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_wake_unbound", "worker-2", node_alias="deck", role="worker", state="working")

        delivered: list[tuple[str, str, dict]] = []

        def _fake_ls(cid: str, text: str, ctx: dict) -> dict:
            delivered.append((cid, text, ctx))
            return {"success": True, "transport_used": "agentapi"}

        coalescer = WakeupCoalescer(window_seconds=0.0, ls_sender=_fake_ls, board_db=self.db)
        with self._start_server(wakeup_coalescer=coalescer) as srv:
            tok_bound = register_fleet_token(bound_fleet["fleet_id"], "bound_bearer_secret", token_file=self.token_file)
            tok_unbound = register_fleet_token(unbound_fleet["fleet_id"], "unbound_bearer_secret", token_file=self.token_file)

            # Malicious Bearer caller supplies coordinator_cid="cid-victim": MUST ignore override and deliver strictly to DB-bound CID
            msg_bound = self.db.post_message("flt_wake_bound", "worker-1", "@coordinator [done] finished")
            st_b, _, raw_b = _http_request(
                srv.port, "POST", "/api/board/wake",
                headers={"Authorization": f"Bearer {tok_bound}"},
                json_body={
                    "fleet_id": "flt_wake_bound",
                    "coordinator_cid": "cid-victim",
                    "message": msg_bound,
                },
            )
            self.assertEqual(st_b, 200)
            b_data = json.loads(raw_b.decode("utf-8"))
            self.assertTrue(b_data["ok"])
            self.assertTrue(b_data["woken"])
            self.assertEqual(b_data["wakeup"]["mode"], "desktop_ls")
            self.assertEqual(b_data["wakeup"]["coordinator_cid"], "cid-coord-bound")
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0][0], "cid-coord-bound")

            # Even when the fleet has no DB coordinator_cid, caller-supplied coordinator_cid="cid-victim" MUST NOT trigger LS delivery
            msg_unbound = self.db.post_message("flt_wake_unbound", "worker-2", "@coordinator [done] unbound")
            st_u, _, raw_u = _http_request(
                srv.port, "POST", "/api/board/wake",
                headers={"Authorization": f"Bearer {tok_unbound}"},
                json_body={
                    "fleet_id": "flt_wake_unbound",
                    "coordinator_cid": "cid-victim",
                    "message": msg_unbound,
                },
            )
            self.assertEqual(st_u, 200)
            u_data = json.loads(raw_u.decode("utf-8"))
            self.assertTrue(u_data["ok"])
            self.assertEqual(u_data["wakeup"]["mode"], "cli_wait_event")
            self.assertEqual(u_data["wakeup"]["coordinator_cid"], "")
            self.assertEqual(len(delivered), 1)
            self.assertNotIn("cid-victim", [cid for cid, _, _ in delivered])

    def test_unified_fleet_nodes_under_divergent_plugin_data(self) -> None:
        data_dir = self.base / "shared_data"
        plugin_data = self.base / "plugin_data_sidecar"
        data_dir.mkdir(parents=True, exist_ok=True)
        plugin_data.mkdir(parents=True, exist_ok=True)

        env_keys = ("AGYIS_DATA_DIR", "AGYIS_HARNESS_STATE_DIR", "AGYIS_FLEET_NODES_FILE", "PLUGIN_DATA")
        saved = {k: os.environ.get(k) for k in env_keys}
        try:
            # 1) CLI process (no PLUGIN_DATA) writes fleet_nodes.json to canonical data_dir/fleet/
            os.environ["AGYIS_DATA_DIR"] = str(data_dir)
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            os.environ.pop("AGYIS_FLEET_NODES_FILE", None)
            os.environ.pop("PLUGIN_DATA", None)
            written = write_fleet_nodes_snapshot(
                {
                    "nodes": [{"alias": "shared-gpu", "reachable": True, "gpu": "RTX 4090", "cpu_cores": 24}],
                    "quota": {"available": True, "decision": "allow", "remaining_pct": 91.0},
                }
            )
            self.assertEqual(written, (data_dir / "fleet" / "fleet_nodes.json").resolve())

            # 2) Sidecar process runs with divergent PLUGIN_DATA and NO explicit nodes_file
            os.environ["PLUGIN_DATA"] = str(plugin_data)
            with FleetBoardServer(
                port=0,
                mode="sidecar",
                board_db=self.db,
                brain_root=self.brain_root,
                broker_file=self.broker_file,
                token_file=self.token_file,
                ui_token=self.ui_token,
                fleet_token="",
            ) as srv:
                st, _, raw = _http_request(srv.port, "GET", "/api/fleet", headers={"X-Sidecar-Token": self.ui_token})
                self.assertEqual(st, 200)
                snap = json.loads(raw.decode("utf-8"))
                self.assertEqual(len(snap["nodes"]), 1)
                self.assertEqual(snap["nodes"][0]["alias"], "shared-gpu")
                self.assertEqual(snap["quota"]["remaining_pct"], 91.0)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_anchor_hardware_telemetry_lookup_fallback(self) -> None:
        fleet = self.db.create_fleet("Anchor HW Fleet", fleet_id="flt_anchor_hw")
        self.db.upsert_member(fleet["fleet_id"], "coordinator", node_alias="anchor", role="coordinator", transport="local", local=True, state="working")
        self.db.upsert_member(fleet["fleet_id"], "worker-unprobed", node_alias="missing-box", role="worker", transport="headless_stream", local=False, state="working")
        self.nodes_file.write_text(
            json.dumps(
                {
                    "nodes": [
                        {
                            "alias": "laptop",
                            "is_local": True,
                            "role": "anchor",
                            "reachable": True,
                            "gpu": "AMD Radeon 780M",
                            "ram_used_mb": 10240,
                            "ram_total_mb": 32768,
                            "cpu_load": "0.42",
                            "cpu_cores": 16,
                            "latency_ms": 0.3,
                        },
                        {
                            "alias": "desktop-worker",
                            "is_local": False,
                            "role": "worker",
                            "reachable": True,
                            "gpu": "RTX 4090",
                            "ram_used_mb": 16384,
                            "ram_total_mb": 65536,
                            "cpu_load": "0.80",
                            "cpu_cores": 24,
                            "latency_ms": 1.1,
                        },
                    ],
                    "quota": {"available": True, "decision": "allow", "remaining_pct": 88.0},
                }
            ),
            encoding="utf-8",
        )
        with self._start_server() as srv:
            st, _, raw = _http_request(
                srv.port, "GET", f"/api/fleet?fleet_id={fleet['fleet_id']}",
                headers={"X-Sidecar-Token": self.ui_token},
            )
            self.assertEqual(st, 200)
            snap = json.loads(raw.decode("utf-8"))
            coord = next(m for m in snap["members"] if m["name"] == "coordinator")
            remote = next(m for m in snap["members"] if m["name"] == "worker-unprobed")
            self.assertIsNotNone(coord["hw"])
            self.assertEqual(coord["resolved_node"], "laptop")
            self.assertEqual(coord["hw"]["gpu"], "AMD Radeon 780M")
            self.assertEqual(coord["hw"]["ram_used_mb"], 10240)
            self.assertEqual(coord["hw"]["ram_total_mb"], 32768)
            self.assertEqual(coord["hw"]["cpu_load"], "0.42")
            self.assertEqual(coord["hw"]["cpu_cores"], 16)
            self.assertEqual(coord["hw"]["latency_ms"], 0.3)
            self.assertTrue(coord["hw"]["reachable"])
            self.assertIsNone(remote["hw"])

        # Precedence check: explicit anchor_alias > is_local > role=="anchor"
        nodes_pref = [
            {"alias": "desk-anchor", "is_local": False, "role": "worker", "gpu": "RTX 4090", "reachable": True},
            {"alias": "laptop-local", "is_local": True, "role": "worker", "gpu": "AMD 780M", "reachable": True},
        ]
        s_anchor = _enrich_fleet_snapshot(
            {"members": [{"name": "coordinator", "node_alias": "anchor", "local": True}]},
            nodes_pref, {}, ui_token="", include_frame_token=False, anchor_alias="desk-anchor",
        )
        self.assertEqual(s_anchor["members"][0]["resolved_node"], "desk-anchor")
        self.assertEqual(s_anchor["members"][0]["hw"]["gpu"], "RTX 4090")

        s_role = _enrich_fleet_snapshot(
            {"members": [{"name": "coordinator", "node_alias": "local", "local": True}]},
            [{"alias": "role-anchor", "is_local": False, "role": "anchor", "gpu": "Intel Arc", "reachable": True}],
            {}, ui_token="", include_frame_token=False, anchor_alias="",
        )
        self.assertEqual(s_role["members"][0]["resolved_node"], "role-anchor")
        self.assertEqual(s_role["members"][0]["hw"]["gpu"], "Intel Arc")

    def test_operator_token_discovery_and_crosstalk_endpoints(self) -> None:
        fleet = self.db.create_fleet("Crosstalk Fleet", fleet_id="flt_ct_1")
        fleet_tok = register_fleet_token(fleet["fleet_id"], "per_fleet_worker_secret", token_file=self.token_file)

        threads_calls: list[dict] = []
        steer_calls: list[dict] = []

        def fake_threads(*, query=None, limit=25, surface="all", include_archived=False) -> dict:
            threads_calls.append({"query": query, "limit": limit, "surface": surface, "include_archived": include_archived})
            return {
                "success": True,
                "conversations": [
                    {"conversation_id": "cid-live-1", "title": "Wave 8 Desktop Thread", "surface": "desktop", "run_state": "RUN_STATE_IDLE"},
                ],
                "sqlite_counts": {"desktop": 1},
                "rpc": {"ok": True, "count": 1},
                "surfaces_queried": ["/tmp/antigravity"],
            }

        def fake_steer(target_cid, message, **kwargs) -> dict:
            steer_calls.append({"target_cid": target_cid, "message": message, **kwargs})
            return {"success": True, "status": "sent", "conversation_id": target_cid, "transport_used": "agentapi"}

        with self._start_server(
            fleet_token="global_fleet_secret",
            threads_handler=fake_threads,
            steer_handler=fake_steer,
        ) as srv:
            # 1) 0600 broker.json persists operator_token; discover_active_broker hides it by default
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(self.broker_file.stat().st_mode), 0o600)
            raw_broker = json.loads(self.broker_file.read_text(encoding="utf-8"))
            self.assertTrue(raw_broker.get("operator_token"))
            self.assertEqual(raw_broker["operator_token"], srv.operator_token)

            pub = discover_active_broker(self.broker_file)
            self.assertIsNotNone(pub)
            assert pub is not None
            self.assertNotIn("operator_token", pub)

            priv = discover_active_broker(self.broker_file, include_operator_token=True)
            self.assertIsNotNone(priv)
            assert priv is not None
            op_tok = priv["operator_token"]
            self.assertEqual(op_tok, srv.operator_token)

            st_h, _, raw_h = _http_request(srv.port, "GET", "/health")
            self.assertEqual(st_h, 200)
            self.assertNotIn("operator_token", json.loads(raw_h.decode("utf-8")))

            # 2) Missing auth, invalid Bearer, per-fleet Bearer, global fleet_token, and UI token ALL rejected with 401
            bad_auth_cases = (
                {},
                {"Authorization": "Bearer invalid_operator_tok"},
                {"Authorization": f"Bearer {fleet_tok}"},
                {"Authorization": "Bearer global_fleet_secret"},
                {"X-Sidecar-Token": self.ui_token},
                {"Authorization": f"Bearer {self.ui_token}"},
            )
            for hdrs in bad_auth_cases:
                st_t, _, _ = _http_request(srv.port, "GET", "/api/crosstalk/threads", headers=hdrs)
                self.assertEqual(st_t, 401, f"Expected 401 on /api/crosstalk/threads for {hdrs}")
                st_s, _, _ = _http_request(
                    srv.port, "POST", "/api/crosstalk/send",
                    headers=hdrs,
                    json_body={"target_cid": "cid-live-1", "message": "hello"},
                )
                self.assertEqual(st_s, 401, f"Expected 401 on /api/crosstalk/send for {hdrs}")
            self.assertEqual(threads_calls, [])
            self.assertEqual(steer_calls, [])

            # 3) Cross-origin POST /api/crosstalk/send rejected with 403 even with valid operator_token
            st_cors, _, _ = _http_request(
                srv.port, "POST", "/api/crosstalk/send",
                headers={"Authorization": f"Bearer {op_tok}", "Origin": "https://evil.example"},
                json_body={"target_cid": "cid-live-1", "message": "csrf"},
            )
            self.assertEqual(st_cors, 403)
            self.assertEqual(steer_calls, [])

            # 4) Valid operator_token succeeds via remote_crosstalk_threads + bounds limit
            t_res = remote_crosstalk_threads(
                priv["url"], op_tok, query="wave8", limit=15, surface="desktop", include_archived=True,
            )
            self.assertTrue(t_res["ok"])
            self.assertEqual(t_res["count"], 1)
            self.assertEqual(t_res["threads"][0]["conversation_id"], "cid-live-1")
            self.assertTrue(t_res["sources"]["rpc"]["ok"])
            self.assertEqual(
                threads_calls[-1],
                {"query": "wave8", "limit": 15, "surface": "desktop", "include_archived": True},
            )

            st_clamp, _, _ = _http_request(
                srv.port, "GET", "/api/crosstalk/threads?limit=999&surface=cli",
                headers={"Authorization": f"Bearer {op_tok}"},
            )
            self.assertEqual(st_clamp, 200)
            self.assertEqual(threads_calls[-1]["limit"], 100)
            self.assertEqual(threads_calls[-1]["surface"], "cli")

            st_bad_surf, _, _ = _http_request(
                srv.port, "GET", "/api/crosstalk/threads?surface=invalid",
                headers={"Authorization": f"Bearer {op_tok}"},
            )
            self.assertEqual(st_bad_surf, 400)

            # 5) Valid operator_token succeeds via remote_crosstalk_send + scrubs secrets before steer handler
            secret_val = "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456"
            s_res = remote_crosstalk_send(
                priv["url"],
                op_tok,
                target_cid="cid-live-1",
                message=f"Review commit using {secret_val}",
                title="Wave 8 Steering",
                caller_cid="cid-caller-0",
                intent="fleet_send",
                from_project="agyis-harness",
            )
            self.assertTrue(s_res["ok"])
            self.assertEqual(s_res["target_cid"], "cid-live-1")
            self.assertEqual(s_res["transport_used"], "agentapi")
            self.assertGreaterEqual(s_res["redaction"]["secrets_redacted"], 1)
            self.assertEqual(len(steer_calls), 1)
            self.assertNotIn(secret_val, steer_calls[0]["message"])
            self.assertIn("[REDACTED_GITHUB_TOKEN]", steer_calls[0]["message"])
            self.assertEqual(steer_calls[0]["transport"], "auto")

            # 6) Defense-in-depth D6 blocks: .dirtyroom/ in message or artifacts, and hop ceiling -> 422
            dirty_msg = remote_crosstalk_send(
                priv["url"], op_tok, target_cid="cid-live-1", message="Inspect .dirtyroom/secrets.txt now",
            )
            self.assertFalse(dirty_msg["ok"])
            self.assertEqual(dirty_msg.get("http_status"), 422)
            self.assertTrue(dirty_msg.get("blocked"))
            self.assertEqual(dirty_msg.get("reason"), "dirtyroom_leakage")

            dirty_art = remote_crosstalk_send(
                priv["url"], op_tok, target_cid="cid-live-1", message="Check attachment",
                artifacts=[".dirtyroom/binary.dmp"],
            )
            self.assertFalse(dirty_art["ok"])
            self.assertEqual(dirty_art.get("http_status"), 422)
            self.assertTrue(dirty_art.get("blocked"))

            hop_exceeded = remote_crosstalk_send(
                priv["url"], op_tok, target_cid="cid-live-1", message="Too many hops", hop=1, max_hops=5,
            )
            self.assertFalse(hop_exceeded["ok"])
            self.assertEqual(hop_exceeded.get("http_status"), 422)
            self.assertTrue(hop_exceeded.get("blocked"))
            self.assertEqual(hop_exceeded.get("reason"), "hop_limit_exceeded")
            self.assertEqual(len(steer_calls), 1)

            # 7) Missing required fields -> 400; non-loopback client URLs -> ValueError
            bad_req = remote_crosstalk_send(priv["url"], op_tok, target_cid="", message="missing cid")
            self.assertFalse(bad_req["ok"])
            self.assertEqual(bad_req.get("http_status"), 400)
            self.assertFalse(srv.verify_operator_token(""))
            self.assertFalse(srv.verify_operator_token(None))

            # 8) Real steer_conversation(..., dry_run=True) wiring when steer_handler is None
            srv._steer_handler = None
            dry_res = remote_crosstalk_send(
                priv["url"],
                op_tok,
                target_cid="cid-live-1",
                message=f"Dry-run check with {secret_val}",
                caller_cid="cid-caller-0",
                dry_run=True,
            )
            self.assertTrue(dry_res["ok"])
            self.assertEqual(dry_res["transport_used"], "dry_run")
            self.assertEqual(dry_res["result"]["status"], "dry_run")
            self.assertGreaterEqual(dry_res["redaction"]["secrets_redacted"], 1)
            self.assertNotIn(secret_val, dry_res["result"]["message_preview"])

            # 9) Failing steer_handler surfaces structured 422
            srv._steer_handler = lambda _cid, _msg, **_kw: {"success": False, "error": "LS unreachable"}
            fail_res = remote_crosstalk_send(priv["url"], op_tok, target_cid="cid-live-1", message="hello")
            self.assertFalse(fail_res["ok"])
            self.assertEqual(fail_res.get("http_status"), 422)
            self.assertEqual(fail_res.get("error"), "LS unreachable")

            with self.assertRaises(ValueError):
                remote_crosstalk_threads("http://evil.example:40625", op_tok)
            with self.assertRaises(ValueError):
                remote_crosstalk_send("https://127.0.0.1:40625", op_tok, target_cid="cid-1", message="hi")

    def test_direct_peer_post_emits_sse_board_peer_tick_and_steer_latency_ms(self) -> None:
        fleet = self.db.create_fleet("Direct Peer SSE Fleet", fleet_id="flt_peer_sse", coordinator_cid="cid-coord-p")
        self.db.upsert_member(fleet["fleet_id"], "coordinator", node_alias="anchor", role="coordinator", local=True, state="working")
        self.db.upsert_member(fleet["fleet_id"], "worker-a", node_alias="laptop", role="worker", state="working", conversation_id="cid-wa")
        self.db.upsert_member(fleet["fleet_id"], "worker-b", node_alias="desktop", role="worker", state="waiting", conversation_id="cid-wb")
        tok = register_fleet_token(fleet["fleet_id"], "peer_sse_bearer", token_file=self.token_file)

        def _read_sse(fp) -> tuple[str, dict]:
            ev_name, data_lines = "message", []
            while True:
                raw = fp.readline()
                if not raw:
                    return "eof", {}
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if data_lines:
                        return ev_name, json.loads("\n".join(data_lines))
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    ev_name = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    data_lines.append(line.split(":", 1)[1].strip())

        srv = self._start_server(
            sse_keepalive_seconds=0.5,
            steer_handler=lambda cid, _msg, **_kw: {"success": True, "conversation_id": cid, "transport_used": "agentapi"},
            remote_steer_handler=lambda _a, _cid, _msg, **_kw: {"ok": True, "transport_used": "ssh_sidecar_bridge"},
        )
        conn: http.client.HTTPConnection | None = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=2.0)
            conn.request("GET", f"/api/events?token={quote(self.ui_token, safe='')}")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            ev0, _ = _read_sse(resp.fp)
            self.assertEqual(ev0, "hello")

            # 1) Direct peer post emits instant SSE `board:peer` tick and hydrates direct_peer metadata
            t0 = time.monotonic()
            st_p, _, raw_p = _http_request(
                srv.port, "POST", "/api/board/post",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={"fleet_id": "flt_peer_sse", "agent": "worker-a", "text": "@worker-b sync schema now"},
            )
            self.assertEqual(st_p, 201)
            post_data = json.loads(raw_p.decode("utf-8"))
            self.assertTrue(post_data["direct_peer"])
            self.assertEqual(post_data["peer_targets"], ["worker-b"])
            self.assertTrue(post_data["message"]["direct_peer"])

            ev1, tick1 = _read_sse(resp.fp)
            self.assertEqual(ev1, "tick")
            self.assertEqual(tick1["kind"], "board:peer")
            self.assertEqual(tick1["fleet_id"], "flt_peer_sse")
            self.assertEqual(tick1["head_seq"], post_data["seq"])

            # 2) Worker -> @coordinator post and pure @all broadcast emit standard `post` tick (direct_peer=False)
            for txt in ("@coordinator [done] ready", "@all sync check"):
                st_c, _, raw_c = _http_request(
                    srv.port, "POST", "/api/board/post",
                    headers={"Authorization": f"Bearer {tok}"},
                    json_body={"fleet_id": "flt_peer_sse", "agent": "worker-a", "text": txt},
                )
                self.assertEqual(st_c, 201)
                c_data = json.loads(raw_c.decode("utf-8"))
                self.assertFalse(c_data["direct_peer"])
                self.assertEqual(c_data["peer_targets"], [])
                ev2, tick2 = _read_sse(resp.fp)
                self.assertEqual(ev2, "tick")
                self.assertEqual(tick2["kind"], "post")

            # 3) /api/fleet exposes direct_peer, peer_targets, and relay_latency_ms automatically
            self.db.record_peer_relay_telemetry("flt_peer_sse", post_data["seq"], targets=["worker-b"], latency_ms=9.4)
            st_f, _, raw_f = _http_request(
                srv.port, "GET", "/api/fleet?fleet_id=flt_peer_sse",
                headers={"X-Sidecar-Token": self.ui_token},
            )
            self.assertEqual(st_f, 200)
            msgs = json.loads(raw_f.decode("utf-8"))["messages"]
            m_peer = next(m for m in msgs if m["seq"] == post_data["seq"])
            self.assertTrue(m_peer["direct_peer"])
            self.assertEqual(m_peer["peer_targets"], ["worker-b"])
            self.assertEqual(m_peer["relay_latency_ms"], 9.4)

            # 4) /api/action steer includes numeric latency_ms on both local and remote routes
            st_sl, _, raw_sl = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "steer", "fleet_id": "flt_peer_sse", "member_name": "coordinator", "message": "check"},
            )
            self.assertEqual(st_sl, 200)
            sl_data = json.loads(raw_sl.decode("utf-8"))
            self.assertEqual(sl_data["route"], "local")
            self.assertIsInstance(sl_data["latency_ms"], (int, float))
            self.assertGreaterEqual(sl_data["latency_ms"], 0.0)

            st_sr, _, raw_sr = _http_request(
                srv.port, "POST", "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "steer", "fleet_id": "flt_peer_sse", "member_name": "worker-b", "message": "go"},
            )
            self.assertEqual(st_sr, 200)
            sr_data = json.loads(raw_sr.decode("utf-8"))
            self.assertEqual(sr_data["route"], "remote")
            self.assertIsInstance(sr_data["latency_ms"], (int, float))
            self.assertGreaterEqual(sr_data["latency_ms"], 0.0)
        finally:
            if conn is not None:
                conn.close()
            srv.stop()

    def test_static_asset_hot_reload_on_mtime_and_size_change(self) -> None:
        asset_dir = self.base / "hot_assets"
        asset_dir.mkdir(parents=True, exist_ok=True)
        css_file = asset_dir / "styles.css"
        v1 = b"/* v1 */ .header{background:var(--fb-bg)}\n"
        v2 = b"/* v2 updated */ .header{background:var(--fb-bg);box-shadow:none}\n"
        v3 = b"/* v3 sameLen */ .header{background:var(--fb-bg);box-shadow:none}\n"
        self.assertEqual(len(v2), len(v3))
        css_file.write_bytes(v1)
        real_files = importlib.resources.files

        def _fake_files(pkg: str):
            return asset_dir if pkg == "harness.fleet.assets.board" else real_files(pkg)

        with board_server_mod._ASSET_CACHE_LOCK:
            saved_cache = dict(board_server_mod._ASSET_CACHE)
            board_server_mod._ASSET_CACHE.clear()
        try:
            with mock.patch("harness.fleet.board_server.importlib.resources.files", side_effect=_fake_files):
                with self._start_server() as srv:
                    st1, _, body1 = _http_request(srv.port, "GET", "/styles.css")
                    self.assertEqual(st1, 200)
                    self.assertEqual(body1, v1)

                    # Size + content change invalidates cache immediately without restart
                    css_file.write_bytes(v2)
                    st2, _, body2 = _http_request(srv.port, "GET", "/styles.css")
                    self.assertEqual(st2, 200)
                    self.assertEqual(body2, v2)

                    # Same-size content change with bumped mtime_ns also invalidates immediately
                    prev_mtime = css_file.stat().st_mtime_ns
                    css_file.write_bytes(v3)
                    os.utime(css_file, ns=(prev_mtime + 2_000_000_000, prev_mtime + 2_000_000_000))
                    st3, _, body3 = _http_request(srv.port, "GET", "/styles.css")
                    self.assertEqual(st3, 200)
                    self.assertEqual(body3, v3)

                    # Removing asset evicts stale cache entry and returns 404
                    css_file.unlink()
                    st4, _, _ = _http_request(srv.port, "GET", "/styles.css")
                    self.assertEqual(st4, 404)

                    # Loopback address_string skips reverse DNS (getfqdn)
                    dummy_handler = type("_DummyH", (), {"client_address": ("127.0.0.1", 54321)})()
                    with mock.patch("socket.getfqdn", side_effect=AssertionError("must not call getfqdn")):
                        self.assertEqual(
                            board_server_mod._BoardRequestHandler.address_string(dummy_handler),
                            "127.0.0.1",
                        )

                    # _run_bg_nodes_refresh snapshot_path routing: explicit / default / reassigned
                    seen_snap_paths = []
                    with mock.patch(
                        "harness.fleet.status.collect_fleet_status",
                        side_effect=lambda **kw: seen_snap_paths.append(kw.get("snapshot_path")),
                    ):
                        orig_explicit = srv._nodes_file_explicit
                        orig_nodes = srv.nodes_file
                        orig_initial = srv._initial_nodes_file
                        try:
                            srv._nodes_file_explicit = True
                            srv.nodes_file = orig_initial
                            board_server_mod._run_bg_nodes_refresh(srv)
                            srv._nodes_file_explicit = False
                            srv.nodes_file = orig_initial
                            board_server_mod._run_bg_nodes_refresh(srv)
                            reassigned = self.base / "reassigned_nodes.json"
                            srv._nodes_file_explicit = False
                            srv.nodes_file = reassigned
                            board_server_mod._run_bg_nodes_refresh(srv)
                        finally:
                            srv._nodes_file_explicit = orig_explicit
                            srv.nodes_file = orig_nodes
                    self.assertEqual(seen_snap_paths, [orig_initial, None, reassigned])
        finally:
            with board_server_mod._ASSET_CACHE_LOCK:
                board_server_mod._ASSET_CACHE.clear()
                board_server_mod._ASSET_CACHE.update(saved_cache)

    def test_spawn_detached_stream_supervisor_win32_joins_reader_before_close(self) -> None:
        import threading
        from harness.commands import fleet_board

        events: list[str] = []
        read_started = threading.Event()

        class _FakeStdin:
            def write(self, _data: str) -> int:
                return len(_data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                pass

        class _FakeStdout:
            def readline(self) -> str:
                read_started.set()
                events.append("read_done")
                return json.dumps({"ok": True, "pid": 4321}) + "\n"

            def close(self) -> None:
                events.append("stdout_closed")

        class _FakeProc:
            pid = 4321
            stdin = _FakeStdin()
            stdout = _FakeStdout()

            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

            def terminate(self) -> None:
                events.append("terminated")

            def kill(self) -> None:
                events.append("killed")

        real_thread = threading.Thread

        class _TrackingThread(real_thread):
            def join(self, timeout=None) -> None:
                if self.name == "agyis-sup-ready-4321":
                    events.append("join_called")
                    read_started.wait(timeout=5.0)
                super().join(timeout=timeout)
                if self.name == "agyis-sup-ready-4321":
                    events.append("join_returned")

        with mock.patch("harness.commands.fleet_board.sys.platform", "win32"), \
             mock.patch("subprocess.Popen", return_value=_FakeProc()), \
             mock.patch("threading.Thread", _TrackingThread):
            res = fleet_board._spawn_detached_stream_supervisor({"fleet_id": "flt_test"})

        self.assertTrue(res["ok"])
        self.assertEqual(res["pid"], 4321)
        self.assertNotIn("terminated", events)
        self.assertIn("join_called", events)
        self.assertIn("stdout_closed", events)
        self.assertLess(events.index("join_returned"), events.index("stdout_closed"))

    def test_remote_stdin_env_exec_prefers_pathext_and_joins_feeder(self) -> None:
        import threading
        from harness.fleet.board_stream import _REMOTE_STDIN_ENV_EXEC

        bin_dir = self.base / "win_bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        bare_cli = bin_dir / "agytest"
        bare_cli.write_text("#!/bin/sh\necho bare\n", encoding="utf-8")
        cmd_cli = bin_dir / "agytest.cmd"
        cmd_cli.write_text("@echo cmd\r\n", encoding="utf-8")

        def _exec_win_payload(
            argv: list[str],
            *,
            which_rv: str | None,
            path_val: str,
            payload: dict,
        ) -> tuple[int, list[list[str]], dict[str, object]]:
            raw = (json.dumps(payload) + "\n").encode("utf-8")
            idx = 0
            called_cmds: list[list[str]] = []
            state: dict[str, object] = {"wrote": False, "joined": False, "closed": False, "buf": bytearray()}

            def _fake_read(_fd: int, n: int) -> bytes:
                nonlocal idx
                if idx >= len(raw):
                    return b""
                chunk = raw[idx : idx + n]
                idx += len(chunk)
                return chunk

            join_started = threading.Event()

            class _SlowPipe:
                def write(self, data: bytes) -> int:
                    join_started.wait(timeout=5.0)
                    state["buf"].extend(data)  # type: ignore[attr-defined]
                    state["wrote"] = True
                    return len(data)

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    state["closed"] = True

            class _FakeWatcherProc:
                stdin = _SlowPipe()

            real_thread = threading.Thread

            class _TrackingThread(real_thread):
                def join(self, timeout=None) -> None:
                    state["joined"] = True
                    join_started.set()
                    super().join(timeout=timeout)

            def _fake_call(cmd_arg: list[str]) -> int:
                called_cmds.append(list(cmd_arg))
                return 0

            env_patch = {
                "PATH": path_val,
                "PATHEXT": ".EXE;.COM;.BAT;.CMD",
                "AGYIS_FLEET_WATCH_SUBSWARM": "",
                "AGYIS_FLEET_WATCH_TOKENS": "",
            }
            code = 0
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch("sys.platform", "win32"), \
                 mock.patch("sys.argv", argv), \
                 mock.patch("os.read", side_effect=_fake_read), \
                 mock.patch("shutil.which", return_value=which_rv), \
                 mock.patch("subprocess.Popen", return_value=_FakeWatcherProc()), \
                 mock.patch("subprocess.call", side_effect=_fake_call), \
                 mock.patch("threading.Thread", _TrackingThread):
                try:
                    exec(compile(_REMOTE_STDIN_ENV_EXEC, "<_REMOTE_STDIN_ENV_EXEC>", "exec"), {})
                except SystemExit as exc:
                    code = int(exc.code or 0)
            return code, called_cmds, state

        # 1) shutil.which wins immediately when present
        rc1, cmds1, _ = _exec_win_payload(
            ["-c", "agytest", "--version"],
            which_rv=str(cmd_cli),
            path_val=str(bin_dir),
            payload={"env": {}},
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(cmds1, [[str(cmd_cli), "--version"]])

        # 2) Fallback PATH scan checks PATHEXT entries before bare extensionless file
        rc2, cmds2, _ = _exec_win_payload(
            ["-c", "agytest", "--flag"],
            which_rv=None,
            path_val=str(bin_dir),
            payload={"env": {}},
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(len(cmds2), 1)
        self.assertEqual(cmds2[0][0].lower(), str(cmd_cli).lower())

        # 3) Path-qualified command skips PATH scan when shutil.which returns None
        sub_dir = bin_dir / "sub"
        sub_dir.mkdir(parents=True, exist_ok=True)
        (sub_dir / "agytest.cmd").write_text("@echo sub\r\n", encoding="utf-8")
        rc3, cmds3, _ = _exec_win_payload(
            ["-c", "sub/agytest"],
            which_rv=None,
            path_val=str(bin_dir),
            payload={"env": {}},
        )
        self.assertEqual(rc3, 0)
        self.assertEqual(cmds3, [["sub/agytest"]])

        # 4) Windows watcher feeder thread is joined before SystemExit so stdin is not truncated
        watcher_src = "print('watcher-ready')"
        rc4, _, st4 = _exec_win_payload(
            ["-c", "agytest"],
            which_rv=str(cmd_cli),
            path_val=str(bin_dir),
            payload={"env": {"AGYIS_FLEET_WATCH_SUBSWARM": "1"}, "watcher_src": watcher_src},
        )
        self.assertEqual(rc4, 0)
        self.assertTrue(st4["joined"])
        self.assertTrue(st4["wrote"])
        self.assertTrue(st4["closed"])
        self.assertEqual(bytes(st4["buf"]).decode("utf-8"), watcher_src)  # type: ignore[arg-type]

    def test_api_fleet_conversation_id_scoping_and_etag_isolation(self) -> None:
        self.db.create_fleet("Conv 1 Done", fleet_id="flt_c1_old", coordinator_cid="cid-conv-1", repo_root="/srv/ws1", status="done")
        self.db.create_fleet("Conv 1 Active", fleet_id="flt_c1_act", coordinator_cid="cid-conv-1", repo_root="/srv/ws1", status="active")
        self.db.create_fleet("Conv 2 Active", fleet_id="flt_c2_act", coordinator_cid="cid-conv-2", repo_root="/srv/ws2/", status="active")
        self.db.upsert_member("flt_c1_act", "w1", node_alias="anchor", role="worker", state="working")
        self.db.upsert_member("flt_c2_act", "w2", node_alias="anchor", role="worker", state="working")

        hdrs = {"X-Sidecar-Token": self.ui_token}
        with self._start_server() as srv:
            # 1) Full snapshot scoped by conversation_id (supersedes conflicting workspace param)
            st1, _, raw1 = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-conv-1&workspace=file:///srv/ws2",
                headers=hdrs,
            )
            self.assertEqual(st1, 200)
            s1 = json.loads(raw1.decode("utf-8"))
            self.assertEqual(s1["fleet"]["fleet_id"], "flt_c1_act")
            self.assertEqual({f["fleet_id"] for f in s1["fleets"]}, {"flt_c1_old", "flt_c1_act"})

            # 2) Unchanged ETag hit MUST keep fleets strictly scoped (never unfiltered!)
            st_u, _, raw_u = _http_request(
                srv.port, "GET",
                f"/api/fleet?conversationId=cid-conv-1&etag={s1['etag']}",
                headers=hdrs,
            )
            self.assertEqual(st_u, 200)
            su = json.loads(raw_u.decode("utf-8"))
            self.assertTrue(su["unchanged"])
            self.assertEqual({f["fleet_id"] for f in su["fleets"]}, {"flt_c1_old", "flt_c1_act"})

            # 3) Foreign fleet_id requested alongside conversation_id MUST be ignored
            st_f, _, raw_f = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-conv-1&fleet_id=flt_c2_act",
                headers=hdrs,
            )
            self.assertEqual(st_f, 200)
            sf = json.loads(raw_f.decode("utf-8"))
            self.assertEqual(sf["fleet"]["fleet_id"], "flt_c1_act")
            self.assertNotIn("flt_c2_act", {f["fleet_id"] for f in sf["fleets"]})

            # 4) Unknown conversation_id returns empty state even if foreign fleet_id is passed
            st_e, _, raw_e = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-nobody&fleet_id=flt_c2_act",
                headers=hdrs,
            )
            self.assertEqual(st_e, 200)
            se = json.loads(raw_e.decode("utf-8"))
            self.assertIsNone(se["fleet"])
            self.assertEqual(se["fleets"], [])
            self.assertEqual(se["members"], [])

            # 5) Backwards-compatible unscoped /api/fleet and ?workspace=
            st_all, _, raw_all = _http_request(srv.port, "GET", "/api/fleet", headers=hdrs)
            self.assertEqual(st_all, 200)
            self.assertEqual(
                {f["fleet_id"] for f in json.loads(raw_all.decode("utf-8"))["fleets"]},
                {"flt_c1_old", "flt_c1_act", "flt_c2_act"},
            )
            st_ws, _, raw_ws = _http_request(srv.port, "GET", "/api/fleet?workspace=file:///srv/ws2", headers=hdrs)
            self.assertEqual(st_ws, 200)
            sws = json.loads(raw_ws.decode("utf-8"))
            self.assertEqual(sws["fleet"]["fleet_id"], "flt_c2_act")
            self.assertEqual([f["fleet_id"] for f in sws["fleets"]], ["flt_c2_act"])

    def test_btw_workspace_fallback_board_url_and_auth_bootstrap(self) -> None:
        self.db.create_fleet(
            "WS Active", fleet_id="flt_ws_fb", coordinator_cid="cid-coord-main",
            repo_root="/srv/ws-fallback", status="active",
        )
        # Create a small PNG frame inside brain_root to test cookie-authorized /api/frame
        frame_path = self.brain_root / "cookie_test.png"
        frame_path.write_bytes(PNG_MAGIC)

        # 1) Tokenless bootstrap returns direct loopback URL
        with FleetBoardServer(
            port=0, mode="sidecar", board_db=self.db, brain_root=self.brain_root,
            broker_file=self.broker_file, token_file=self.token_file, nodes_file=self.nodes_file,
            ui_token="", fleet_token="",
        ) as srv_open:
            st_b, _, raw_b = _http_request(
                srv_open.port, "POST", "/api/auth/bootstrap",
                json_body={"fleet_id": "flt_ws_fb", "tab": "board"},
            )
            self.assertEqual(st_b, 200)
            jb = json.loads(raw_b.decode("utf-8"))
            self.assertEqual(jb["mode"], "direct")
            self.assertEqual(jb["url"], f"{srv_open.url}/?fleet_id=flt_ws_fb&tab=board")

        # 2) Token-gated bootstrap, cookie exchange, replay rejection, and /btw fallback
        with FleetBoardServer(
            port=0, mode="sidecar", board_db=self.db, brain_root=self.brain_root,
            broker_file=self.broker_file, token_file=self.token_file, nodes_file=self.nodes_file,
            ui_token="tok_secret_197", fleet_token="", sse_max_lifetime_seconds=0.3,
        ) as srv:
            hdrs = {"X-Sidecar-Token": "tok_secret_197"}
            # board_url exposed in /health and /api/fleet
            st_h, _, raw_h = _http_request(srv.port, "GET", "/health")
            self.assertEqual(st_h, 200)
            self.assertEqual(json.loads(raw_h.decode("utf-8"))["board_url"], srv.url)

            # /btw workspace fallback: unrelated cid + matching workspace
            st_fb, _, raw_fb = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-btw-side&workspace=file:///srv/ws-fallback",
                headers=hdrs,
            )
            self.assertEqual(st_fb, 200)
            sfb = json.loads(raw_fb.decode("utf-8"))
            self.assertEqual(sfb["board_url"], srv.url)
            self.assertEqual(sfb["scope_fallback"], "workspace")
            self.assertEqual(sfb["fleet"]["fleet_id"], "flt_ws_fb")

            # Explicit fleet_id during workspace fallback honors requested done fleet over active sibling
            self.db.create_fleet(
                "WS Done", fleet_id="flt_ws_done", coordinator_cid="cid-coord-done",
                repo_root="/srv/ws-fallback", status="done",
            )
            st_fbd, _, raw_fbd = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-btw-side&workspace=file:///srv/ws-fallback&fleet_id=flt_ws_done",
                headers=hdrs,
            )
            self.assertEqual(st_fbd, 200)
            sfbd = json.loads(raw_fbd.decode("utf-8"))
            self.assertEqual(sfbd["scope_fallback"], "workspace")
            self.assertEqual(sfbd["fleet"]["fleet_id"], "flt_ws_done")

            # Direct mint_bootstrap_code rejects open-redirect / CRLF targets
            for bad in ("//evil.com", "/\\evil.com", "/ok\r\nX-Inject: 1"):
                c_bad = srv._auth.mint_bootstrap_code(bad)
                self.assertEqual(srv._auth.consume_bootstrap_code(c_bad), "/")

            # Direct match does NOT set scope_fallback
            st_dir, _, raw_dir = _http_request(
                srv.port, "GET",
                "/api/fleet?conversation_id=cid-coord-main&workspace=file:///srv/ws-fallback",
                headers=hdrs,
            )
            self.assertEqual(st_dir, 200)
            self.assertNotIn("scope_fallback", json.loads(raw_dir.decode("utf-8")))

            # Unauthorized bootstrap rejected
            st_u, _, _ = _http_request(srv.port, "POST", "/api/auth/bootstrap", json_body={"fleet_id": "flt_ws_fb"})
            self.assertEqual(st_u, 401)

            # Authorized bootstrap mints single-use code (no raw ui_token)
            st_boot, _, raw_boot = _http_request(
                srv.port, "POST", "/api/auth/bootstrap",
                headers=hdrs,
                json_body={"fleet_id": "flt_ws_fb", "tab": "members"},
            )
            self.assertEqual(st_boot, 200)
            jboot = json.loads(raw_boot.decode("utf-8"))
            self.assertEqual(jboot["mode"], "bootstrap")
            self.assertIn("/auth/bootstrap?code=", jboot["url"])
            self.assertNotIn("tok_secret_197", jboot["url"])
            boot_path = jboot["url"].removeprefix(srv.url)

            # Redeem code -> 302 + HttpOnly cookie
            st_ex, ex_hdrs, _ = _http_request(srv.port, "GET", boot_path)
            self.assertEqual(st_ex, 302)
            self.assertEqual(ex_hdrs.get("location"), "/?fleet_id=flt_ws_fb&tab=members")
            set_cookie = ex_hdrs.get("set-cookie", "")
            self.assertIn("agyis_board_sid=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Lax", set_cookie)
            self.assertIn("Path=/", set_cookie)
            cookie_kv = set_cookie.split(";", 1)[0]
            ck_hdrs = {"Cookie": cookie_kv}

            # Replaying code returns 401
            st_rep, _, _ = _http_request(srv.port, "GET", boot_path)
            self.assertEqual(st_rep, 401)

            # Cookie authorizes /api/fleet (without leaking token), /api/frame, /api/events, /api/action
            st_f, _, raw_f = _http_request(srv.port, "GET", "/api/fleet?fleet_id=flt_ws_fb", headers=ck_hdrs)
            self.assertEqual(st_f, 200)
            self.assertNotIn("tok_secret_197", raw_f.decode("utf-8"))

            from urllib.parse import quote
            st_fr, _, raw_fr = _http_request(srv.port, "GET", f"/api/frame?path={quote(str(frame_path), safe='')}", headers=ck_hdrs)
            self.assertEqual(st_fr, 200)
            self.assertEqual(raw_fr, PNG_MAGIC)

            st_ev, _, raw_ev = _http_request(srv.port, "GET", "/api/events", headers=ck_hdrs)
            self.assertEqual(st_ev, 200)
            self.assertIn(b"event: hello", raw_ev)

            st_act, _, _ = _http_request(
                srv.port, "POST", "/api/action",
                headers=ck_hdrs,
                json_body={"action": "unknown_noop"},
            )
            self.assertEqual(st_act, 400)  # Authorized past 401 gate


if __name__ == "__main__":
    unittest.main()
