# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit & HTTP contract tests for Watchtower v2 server routes and data layer."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from harness.gui.server import _ALLOWED_PLAYBACK_ASSETS, TrajectoryServer
from harness.gui.watchtower_data import (
    MAX_RE_ARTIFACT_BYTES,
    load_cockpit_prefs,
    load_re_overlay_snapshot,
    mutate_re_overlay,
    parse_re_artifact_file,
    save_cockpit_prefs,
)
from tests.helpers.env import isolated_feature_env


def _seed_workspace(ws: Path, state_dir: Path, brain_dir: Path) -> None:
    """Seeds sample RE overlay DB, MCP metrics, DAG manifest, ledger, policy, and sidecar."""
    mutate_re_overlay(ws, "upsert_annotation", {
        "binary_name": "app.bin", "va": "0x140042a10", "symbol_name": "parse_packet",
        "summary": "Validates header length", "confidence": "verified",
    })
    unk = mutate_re_overlay(ws, "add_unknown", {
        "binary_name": "app.bin", "va": "0x140043000", "question": "Check CRC polynomial",
    })
    assert unk["ok"]

    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "mcp_pruner_metrics.jsonl").write_text(
        json.dumps({
            "cid": "convo-1", "server": "rea", "tool": "procedure_pseudo_code",
            "orig_chars": 12000, "pruned_chars": 2400, "saved_chars": 9600,
            "est_tokens_saved": 2400, "spill_avoided": True,
        }) + "\n",
        encoding="utf-8",
    )

    tw_dir = ws / ".agents" / "teamwork"
    tw_dir.mkdir(parents=True, exist_ok=True)
    (tw_dir / "manifest.json").write_text(json.dumps({
        "schema_version": 1, "workflow_id": "wf-1", "template": "parallel", "status": "running",
        "phases": [{"name": "build", "barrier": "all_pass", "status": "running", "tasks": [
            {"task_id": "t1", "role": "builder", "status": "completed", "depends_on": []},
            {"task_id": "t2", "role": "verifier", "status": "running", "depends_on": ["t1"]},
        ]}],
    }), encoding="utf-8")

    led_dir = ws / ".agents" / "ledger"
    led_dir.mkdir(parents=True, exist_ok=True)
    (led_dir / "obligation_ledger.json").write_text(json.dumps({
        "reviewed_obligations": [
            {"obligation_id": "ob.1", "title": "Header check", "application_layer": "protocol",
             "family": "cleanroom", "required_original_authority": "static",
             "target": {"location": "docs/specs/header.md"}},
            {"obligation_id": "ob.2", "title": "CRC check", "application_layer": "protocol",
             "family": "cleanroom", "target": {"location": "docs/specs/crc.md"}},
        ],
        "manifest": {"bindings": [
            {"obligation_id": "ob.1", "original_cases": [{"kind": "positive"}],
             "fixtures": [{"fixture_id": "fx.1"}], "verifier": {"status": "pass", "authority": "unit"}},
        ]},
    }), encoding="utf-8")

    pol_dir = ws / ".agyis"
    pol_dir.mkdir(parents=True, exist_ok=True)
    (pol_dir / "policy.toml").write_text(
        'schema_version = 1\n[mcp_pruner]\nenabled = true\nprofile = "balanced"\n',
        encoding="utf-8",
    )
    sc_dir = ws / "sidecars" / "nightly-sync"
    sc_dir.mkdir(parents=True, exist_ok=True)
    (sc_dir / "sidecar.json").write_text(json.dumps({
        "display_name": "Nightly Sync", "args": ["CRON_TZ=UTC 0 3 * * *", "agentapi", "new-conversation", "--", "run"],
    }), encoding="utf-8")

    logs = brain_dir / "convo-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "transcript.jsonl").write_text(
        json.dumps({"step_index": 0, "type": "ASSISTANT", "text": "hello"}) + "\n",
        encoding="utf-8",
    )


class TestWatchtowerV2Server(unittest.TestCase):
    """End-to-end hermetic tests for standalone :40624 Watchtower v2 routes and security."""

    def _request(self, port: int, method: str, path: str, headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, dict(resp.getheaders()), body
        finally:
            conn.close()

    def test_security_headers_csrf_405_and_asset_allowlist(self) -> None:
        self.assertNotIn("mcp_app_hud.html", _ALLOWED_PLAYBACK_ASSETS)
        self.assertNotIn("mcp_app_card.html", _ALLOWED_PLAYBACK_ASSETS)
        self.assertIn("watchtower_v2.js", _ALLOWED_PLAYBACK_ASSETS)
        self.assertIn("watchtower_v2.css", _ALLOWED_PLAYBACK_ASSETS)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            ws.mkdir()
            state_dir.mkdir()
            brain_dir.mkdir()
            with isolated_feature_env(root / "cfg", {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                srv = TrajectoryServer(("127.0.0.1", 0), brain_dir=brain_dir, workspace_root=ws, state_dir=state_dir)
                port = srv.server_port
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                t.start()
                try:
                    # Security headers on HTML response
                    code, hdrs, _ = self._request(port, "GET", "/")
                    self.assertEqual(code, 200)
                    self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(hdrs.get("X-Frame-Options"), "SAMEORIGIN")
                    self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
                    self.assertIn("default-src 'self'", hdrs.get("Content-Security-Policy", ""))

                    # Origin, Sec-Fetch-Site, and Referer blocking
                    code, _, _ = self._request(port, "GET", "/api/watchtower/summary", {"Origin": "https://evil.example"})
                    self.assertEqual(code, 403)
                    code, _, _ = self._request(port, "GET", "/api/watchtower/summary", {"Sec-Fetch-Site": "cross-site"})
                    self.assertEqual(code, 403)
                    code, _, _ = self._request(port, "GET", "/api/watchtower/summary", {"Referer": "https://evil.example/x"})
                    self.assertEqual(code, 403)

                    # Loopback Origin allowed
                    code, hdrs, _ = self._request(port, "GET", "/api/watchtower/summary", {"Origin": f"http://127.0.0.1:{port}"})
                    self.assertEqual(code, 200)
                    self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), f"http://127.0.0.1:{port}")

                    # Strictly read-only: 405 on all write verbs
                    for method in ("POST", "PUT", "DELETE", "PATCH"):
                        code, _, body = self._request(port, method, "/api/watchtower/summary")
                        self.assertEqual(code, 405, f"Expected 405 for {method}")
                        self.assertIn("read-only", body.decode("utf-8"))

                    # mcp_app_hud.html never served via /assets/
                    code, _, _ = self._request(port, "GET", "/assets/mcp_app_hud.html")
                    self.assertEqual(code, 404)
                finally:
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2.0)

    def test_watchtower_endpoints_populated_fail_open_and_flag_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            ws.mkdir()
            _seed_workspace(ws, state_dir, brain_dir)
            with isolated_feature_env(root / "cfg", {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                srv = TrajectoryServer(("127.0.0.1", 0), brain_dir=brain_dir, workspace_root=ws, state_dir=state_dir)
                port = srv.server_port
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                t.start()
                try:
                    code, _, body = self._request(port, "GET", "/api/watchtower/summary")
                    self.assertEqual(code, 200)
                    summ = json.loads(body)
                    self.assertEqual(summ["re_counts"]["annotations"], 1)
                    self.assertEqual(summ["re_counts"]["unknowns_open"], 1)
                    self.assertEqual(summ["mcp_savings"]["saved_bytes"], 9600)
                    self.assertEqual(summ["obligation_coverage"]["coverage_pct"], 50.0)
                    self.assertEqual(summ["fleet_active_count"], 1)

                    code, _, body = self._request(port, "GET", "/api/watchtower/re-overlay?q=parse")
                    self.assertEqual(code, 200)
                    re_data = json.loads(body)
                    self.assertTrue(re_data["available"])
                    self.assertEqual(len(re_data["annotations"]), 1)
                    self.assertEqual(re_data["annotations"][0]["symbol_name"], "parse_packet")

                    code, _, body = self._request(port, "GET", "/api/watchtower/mcp-telemetry?cid=convo-1")
                    self.assertEqual(code, 200)
                    mcp_data = json.loads(body)
                    self.assertEqual(mcp_data["saved_pct"], 80.0)
                    self.assertEqual(mcp_data["spills_prevented"], 1)

                    code, _, body = self._request(port, "GET", "/api/watchtower/fleet")
                    self.assertEqual(code, 200)
                    fleet = json.loads(body)
                    self.assertTrue(fleet["dag"]["available"])
                    self.assertEqual(len(fleet["dag"]["nodes"]), 2)
                    self.assertEqual(len(fleet["dag"]["edges"]), 1)

                    code, _, body = self._request(port, "GET", "/api/watchtower/obligations")
                    self.assertEqual(code, 200)
                    ob = json.loads(body)
                    self.assertEqual(ob["verified"], 1)
                    self.assertEqual(ob["open"], 1)
                    self.assertEqual(ob["vectors"]["v2_golden"], 1)

                    code, _, body = self._request(port, "GET", "/api/watchtower/policy")
                    self.assertEqual(code, 200)
                    pol = json.loads(body)
                    self.assertTrue(pol["policy_available"])
                    self.assertEqual(pol["policy"]["mcp_pruner"]["profile"], "balanced")
                    self.assertEqual(len(pol["automations"]), 1)
                    self.assertTrue(pol["automations"][0]["disabled"])

                    # Flag gate returns 503 when disabled
                    os.environ["AGYIS_FEATURE_WATCHTOWER_V2"] = "0"
                    code, _, _ = self._request(port, "GET", "/api/watchtower/summary")
                    self.assertEqual(code, 503)
                finally:
                    os.environ.pop("AGYIS_FEATURE_WATCHTOWER_V2", None)
                    srv.shutdown()
                    srv.server_close()
                    t.join(timeout=2.0)

        # Fail-open on completely empty workspace
        with tempfile.TemporaryDirectory() as empty_tmp:
            empty_snap = load_re_overlay_snapshot(Path(empty_tmp))
            self.assertFalse(empty_snap["available"])
            self.assertEqual(empty_snap["annotations"], [])

    def test_re_artifact_parser_and_prefs_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            rekb = ws / "sample.rekb"
            rekb.write_text(json.dumps({
                "symbols": [{"va": "0x140042a10", "symbol_name": "fn_main"}],
                "structs": [{"name": "Hdr"}],
                "unknowns": [{"id": "unk_1", "question": "why"}],
            }), encoding="utf-8")
            res = parse_re_artifact_file(f"file://{rekb}", workspace_root=ws)
            self.assertEqual(res["format"], "rekb")
            self.assertEqual(res["symbol_count"], 1)

            gmap = ws / "syms.ghidramap"
            gmap.write_text("# comment\n0x140042a10\tentry_fn\tmain entry\n", encoding="utf-8")
            gres = parse_re_artifact_file(gmap, workspace_root=ws)
            self.assertEqual(gres["format"], "ghidramap")
            self.assertEqual(gres["symbols"][0]["symbol_name"], "entry_fn")

            # Strictly reject .json, symlinks, workspace escapes, and oversize files
            bad_json = ws / "data.json"
            bad_json.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_re_artifact_file(bad_json, workspace_root=ws)

            link = ws / "evil.rekb"
            link.symlink_to(rekb)
            with self.assertRaises(ValueError):
                parse_re_artifact_file(link, workspace_root=ws)

            outside = root / "outside.rekb"
            outside.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_re_artifact_file(outside, workspace_root=ws)

            huge = ws / "huge.rekb"
            huge.write_text(" " * (MAX_RE_ARTIFACT_BYTES + 10), encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_re_artifact_file(huge, workspace_root=ws)

            # Prefs atomic save/load whitelist
            state = root / "state"
            saved = save_cockpit_prefs(state, {"active_tab": "re", "unknown_key": "ignored", "compact_cards": True})
            self.assertEqual(saved["active_tab"], "re")
            self.assertTrue(saved["compact_cards"])
            self.assertNotIn("unknown_key", saved)
            self.assertEqual(load_cockpit_prefs(state)["active_tab"], "re")
            with self.assertRaises(ValueError):
                save_cockpit_prefs(state, {"active_tab": "invalid_tab"})


if __name__ == "__main__":
    unittest.main()
