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
import time
import unittest
from unittest.mock import patch

import pytest

from harness import __version__
from harness.fleet.board_db import FleetBoardDB
from harness.gui.server import _ALLOWED_PLAYBACK_ASSETS, TrajectoryRequestHandler, TrajectoryServer
from harness.gui.watchtower_data import (
    MAX_RE_ARTIFACT_BYTES,
    load_cockpit_prefs,
    load_fleet_and_dag_snapshot,
    load_mcp_pruning_telemetry,
    load_re_overlay_snapshot,
    mutate_re_overlay,
    parse_re_artifact_file,
    save_cockpit_prefs,
)
from tests.helpers.env import isolated_feature_env
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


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
    role_dir = brain_dir / "convo-1" / ".agyis"
    role_dir.mkdir(parents=True, exist_ok=True)
    (role_dir / "role_state_convo-1.json").write_text(
        json.dumps({"conversation_id": "convo-1", "pinned_role": "builder"}),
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

                    # Loopback address_string skips reverse DNS (getfqdn)
                    dummy_handler = type("_DummyH", (), {"client_address": ("127.0.0.1", 54321)})()
                    with patch("socket.getfqdn", side_effect=AssertionError("must not call getfqdn")):
                        self.assertEqual(TrajectoryRequestHandler.address_string(dummy_handler), "127.0.0.1")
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
                    code, _, body = self._request(port, "GET", "/watchtower")
                    self.assertEqual(code, 200)
                    wt_html = body.decode("utf-8")
                    self.assertIn(f">v{__version__}</span>", wt_html)
                    self.assertNotIn("__AGYIS_VERSION__", wt_html)
                    self.assertNotIn("2.1.0", wt_html)
                    self.assertIn("Pulse &amp; DAG", wt_html)
                    self.assertIn("Active Sessions", wt_html)
                    self.assertIn('data-testid="wt-mode-switch"', wt_html)

                    # Seed hermetic board.db + local sub-swarm and confirm real fleet_board_summary in /api/watchtower/summary
                    bdb_path = root / ".local" / "share" / "agyis" / "fleet" / "board.db"
                    bdb = FleetBoardDB(db_path=bdb_path)
                    flt = bdb.create_fleet("Watchtower Live Hive", fleet_id="flt_wt_srv")
                    bdb.upsert_member(flt["fleet_id"], "worker-a", node_alias="anchor", state="working")
                    bdb.upsert_member(flt["fleet_id"], "worker-b", node_alias="anchor", state="waiting")
                    sw_dir = brain_dir / "convo-1" / ".system_generated" / "swarm"
                    sw_dir.mkdir(parents=True, exist_ok=True)
                    (sw_dir / "members.json").write_text(json.dumps({
                        "title": "Nested Refresh Swarm",
                        "members": {"w1": {"role": "worker", "state": "working"}},
                    }), encoding="utf-8")
                    (sw_dir / "board.jsonl").write_text(json.dumps({"seq": 3, "agent": "w1", "text": "active"}) + "\n", encoding="utf-8")

                    code, _, body = self._request(port, "GET", "/api/watchtower/summary")
                    self.assertEqual(code, 200)
                    summ = json.loads(body)
                    self.assertEqual(summ["re_counts"]["annotations"], 1)
                    self.assertEqual(summ["re_counts"]["unknowns_open"], 1)
                    self.assertEqual(summ["mcp_savings"]["saved_bytes"], 9600)
                    self.assertEqual(summ["obligation_coverage"]["coverage_pct"], 50.0)
                    self.assertEqual(summ["fleet_active_count"], 1)
                    fbs = summ["fleet_board_summary"]
                    self.assertTrue(fbs["available"])
                    self.assertEqual(fbs["active_fleets"], 1)
                    self.assertEqual(fbs["working_members"], 1)
                    self.assertEqual(fbs["total_members"], 2)
                    self.assertEqual(fbs["active_subswarms"], 1)
                    self.assertEqual(fbs["active_subworkers"], 1)
                    self.assertEqual(fbs["latest_fleet_title"], "Watchtower Live Hive")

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
                    self.assertEqual(fleet["subagents"][0]["role"], "builder")
                    self.assertEqual(fleet["subagents"][0]["status"], "active")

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

        # Multi-surface PLUGIN_DATA metrics aggregation, deduplication, and explicit state_dir hermiticity
        with tempfile.TemporaryDirectory() as ms_tmp:
            ms_root = Path(ms_tmp)
            fake_home = ms_root / "home"
            pd_dir = ms_root / "plugin_data"
            pd_state = pd_dir / "state"
            ag_state = fake_home / ".gemini" / "antigravity" / "plugin_data" / "agyis-harness" / "state"
            cli_state = fake_home / ".gemini" / "antigravity-cli" / "plugin_data" / "agyis-harness" / "state"
            explicit_state = ms_root / "explicit"
            for d in (pd_state, pd_dir, ag_state, cli_state, explicit_state):
                d.mkdir(parents=True, exist_ok=True)
            row_dup = {"ts": "2026-12-20T19:00:00Z", "cid": "c1", "step": 1, "server": "rea", "tool": "binary_session", "orig_chars": 17000, "pruned_chars": 200, "saved_chars": 16800, "est_tokens_saved": 4200, "spill_avoided": True}
            row_pd = {"ts": "2026-12-20T19:01:00Z", "cid": "c1", "step": 2, "server": "rea", "tool": "xrefs", "orig_chars": 1000, "pruned_chars": 400, "saved_chars": 600, "est_tokens_saved": 150, "spill_avoided": False}
            row_cli = {"ts": "2026-12-20T19:02:00Z", "cid": "c2", "step": 3, "server": "rea", "tool": "read_bytes", "orig_chars": 2000, "pruned_chars": 1000, "saved_chars": 1000, "est_tokens_saved": 250, "spill_avoided": False}
            (pd_state / "mcp_pruner_metrics.jsonl").write_text(json.dumps(row_dup) + "\n", encoding="utf-8")
            (pd_dir / "mcp_pruner_metrics.jsonl").write_text(json.dumps(row_dup) + "\n" + json.dumps(row_pd) + "\n", encoding="utf-8")
            (ag_state / "mcp_pruner_metrics.jsonl").write_text(json.dumps(row_dup) + "\n", encoding="utf-8")
            (cli_state / "mcp_pruner_metrics.jsonl").write_text(json.dumps(row_cli) + "\n", encoding="utf-8")
            (explicit_state / "mcp_pruner_metrics.jsonl").write_text(json.dumps(row_pd) + "\n", encoding="utf-8")

            with patch("harness.gui.watchtower_data.Path.home", return_value=fake_home):
                with patch.dict(os.environ, {"PLUGIN_DATA": str(pd_dir)}, clear=False):
                    os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
                    agg = load_mcp_pruning_telemetry(state_dir=None)
                    self.assertTrue(agg["available"])
                    self.assertEqual(agg["total_calls"], 3)
                    self.assertEqual(agg["saved_bytes"], 18400)
                    self.assertEqual(agg["spills_prevented"], 1)

                    herm = load_mcp_pruning_telemetry(state_dir=explicit_state)
                    self.assertEqual(herm["total_calls"], 1)
                    self.assertEqual(herm["saved_bytes"], 600)

            # Fleet role inference & mtime-based status (active/idle/done)
            fb_brain = ms_root / "brain"
            now = time.time()
            for cid_name, text, parent_id, age_s in (
                ("coord-1", "Swarm coordinator plan", None, 60.0),
                ("sub-1", "Helper task", "coord-1", 1800.0),
                ("sess-1", "Plain chat", None, 7200.0),
            ):
                ld = fb_brain / cid_name / ".system_generated" / "logs"
                ld.mkdir(parents=True, exist_ok=True)
                rec = {"step_index": 0, "type": "USER_INPUT", "content": text}
                if parent_id:
                    rec["parentConversationId"] = parent_id
                tf = ld / "transcript.jsonl"
                tf.write_text(json.dumps(rec) + "\n", encoding="utf-8")
                os.utime(tf, (now - age_s, now - age_s))
            snap_f = load_fleet_and_dag_snapshot(workspace_root=ms_root, brain_dir=fb_brain)
            by_id = {s["id"]: s for s in snap_f["subagents"]}
            self.assertEqual((by_id["coord-1"]["role"], by_id["coord-1"]["status"]), ("coordinator", "active"))
            self.assertEqual((by_id["sub-1"]["role"], by_id["sub-1"]["status"]), ("subagent", "idle"))
            self.assertEqual((by_id["sess-1"]["role"], by_id["sess-1"]["status"]), ("session", "done"))
            self.assertEqual(snap_f["active_count"], 1)
            self.assertEqual(snap_f["total_count"], 3)

            # Canonical conversation_summaries.db titles + swarm plan.json/members.json prefixes
            import sqlite3
            db_root = ms_root / "titled"
            t_brain = db_root / "brain"
            t_brain.mkdir(parents=True, exist_ok=True)
            for cid_name, text in (
                ("root-1", "<USER_REQUEST>[AGYIS-ROLE: builder] Ignored prompt</USER_REQUEST>"),
                ("swarm-1", "<USER_REQUEST>worker prompt</USER_REQUEST>"),
                ("sub-b1", "<USER_REQUEST>[AGYIS-ROLE: research] Website Wave 8 Re-QA checks</USER_REQUEST>"),
                ("root-2", "<USER_REQUEST>Fallback user prompt line\nsecond line</USER_REQUEST>"),
            ):
                ld = t_brain / cid_name / ".system_generated" / "logs"
                ld.mkdir(parents=True, exist_ok=True)
                (ld / "transcript.jsonl").write_text(
                    json.dumps({"step_index": 0, "type": "USER_INPUT", "content": text}) + "\n",
                    encoding="utf-8",
                )
            sw_dir = t_brain / "root-1" / ".system_generated" / "swarm"
            sw_dir.mkdir(parents=True, exist_ok=True)
            (sw_dir / "members.json").write_text(json.dumps({
                "members": {
                    "coordinator": {"conversation_id": "root-1", "role": "coordinator"},
                    "w8-watchtower-cockpit-ui": {"conversation_id": "swarm-1", "role": "worker"},
                }
            }), encoding="utf-8")
            (sw_dir / "plan.json").write_text(json.dumps({
                "tasks": {"w8-watchtower-cockpit-ui": "Watchtower v2 cockpit UI polish"}
            }), encoding="utf-8")
            db_path = db_root / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, agent_name TEXT, "
                "parent_conversation_id TEXT, nesting_depth INTEGER, step_count INTEGER, status TEXT)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("root-1", "RE Pipeline V2.1 Regent Planning", "", "", 0, 42, "IDLE"),
                    ("swarm-1", "", "w8-watchtower-cockpit-ui", "root-1", 1, 12, "RUNNING"),
                    ("sub-b1", "", "browser", "root-1", 1, 7, "IDLE"),
                ],
            )
            conn.commit()
            conn.close()
            snap_t = load_fleet_and_dag_snapshot(workspace_root=db_root, brain_dir=t_brain)
            t_by_id = {s["id"]: s for s in snap_t["subagents"]}
            self.assertEqual(t_by_id["root-1"]["kind"], "root")
            self.assertEqual(t_by_id["root-1"]["display_title"], "[Root] RE Pipeline V2.1 Regent Planning")
            self.assertEqual(t_by_id["root-1"]["summary"], "[Root] RE Pipeline V2.1 Regent Planning")
            self.assertEqual(t_by_id["root-1"]["step_count"], 42)
            self.assertEqual(t_by_id["swarm-1"]["kind"], "swarm")
            self.assertEqual(t_by_id["swarm-1"]["role"], "w8-watchtower-cockpit-ui")
            self.assertTrue(t_by_id["swarm-1"]["display_title"].startswith("[Swarm] w8-watchtower-cockpit-ui: Watchtower v2"))
            self.assertEqual(t_by_id["sub-b1"]["kind"], "subagent")
            self.assertEqual(t_by_id["sub-b1"]["role"], "browser")
            self.assertEqual(t_by_id["sub-b1"]["display_title"], "[Subagent] browser: Website Wave 8 Re-QA checks")
            self.assertEqual(t_by_id["root-2"]["kind"], "root")
            self.assertEqual(t_by_id["root-2"]["display_title"], "[Root] Fallback user prompt line")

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
            symlink_or_skip(self, link, rekb)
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

            # Prefs atomic save/load whitelist (including fleet_cloud round-trip)
            state = root / "state"
            saved = save_cockpit_prefs(state, {"active_tab": "re", "unknown_key": "ignored", "compact_cards": True})
            self.assertEqual(saved["active_tab"], "re")
            self.assertTrue(saved["compact_cards"])
            self.assertNotIn("unknown_key", saved)
            self.assertEqual(load_cockpit_prefs(state)["active_tab"], "re")
            saved_fc = save_cockpit_prefs(state, {"active_tab": "fleet_cloud"})
            self.assertEqual(saved_fc["active_tab"], "fleet_cloud")
            self.assertEqual(load_cockpit_prefs(state)["active_tab"], "fleet_cloud")
            with self.assertRaises(ValueError):
                save_cockpit_prefs(state, {"active_tab": "invalid_tab"})


if __name__ == "__main__":
    unittest.main()
