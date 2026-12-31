#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for Phase 2B: watcher disambiguation, stream telemetry, UI kill/steer, Overview fallback & SSE debounce."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest

from harness.fleet.assets import subswarm_watcher as sw_mod
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import WorkerHandle, apply_stream_event
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.board_server_routes import _touch_wake_sentinel_safe
from harness.fleet.board_sse import BoardEventHub
from harness.fleet.board_stream import parse_stream_json_event, prepare_activity_update, sanitize_activity
from tests._ci_timing import ci_budget

BOARD_DIR = Path(__file__).resolve().parents[2] / "harness" / "fleet" / "assets" / "board"


def _pb_varint(n: int) -> bytes:
    out, val = bytearray(), int(n)
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_var(fn: int, val: int) -> bytes:
    return _pb_varint((fn << 3) | 0) + _pb_varint(val)


def _pb_bytes(fn: int, raw: bytes) -> bytes:
    return _pb_varint((fn << 3) | 2) + _pb_varint(len(raw)) + raw


def _make_conv_db(db_path: Path, *, cid: str, workspace: Path, inp: int = 1000, out: int = 200, model: str = "gemini-4-neon", steps: int = 2) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    uri = f"file://{workspace}".encode("utf-8")
    ws_blob = _pb_bytes(1, _pb_bytes(1, uri) + _pb_bytes(2, uri)) + _pb_bytes(6, cid.encode("utf-8")) + _pb_bytes(7, uri)
    gen_blob = _pb_bytes(1, _pb_bytes(4, _pb_var(2, inp) + _pb_var(3, out)) + _pb_bytes(19, model.encode("utf-8")))
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB, size INTEGER NOT NULL DEFAULT 0)")
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER NOT NULL DEFAULT 0, status INTEGER NOT NULL DEFAULT 0, metadata BLOB)")
        with conn:
            conn.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (ws_blob,))
            conn.execute("INSERT INTO gen_metadata VALUES (0, ?, 0)", (gen_blob,))
            for i in range(steps):
                conn.execute("INSERT INTO steps VALUES (?, 15, 3, ?)", (i, b""))
    finally:
        conn.close()


def _http_req(port: int, method: str, path: str, *, headers: dict[str, str] | None = None, body: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        hdrs = dict(headers or {})
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.update({"Content-Type": "application/json", "Content-Length": str(len(raw))})
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


class TestPhase2BWatcherStreamAndUiActions(unittest.TestCase):
    """Verify multi-worker watcher disambiguation, incremental stream telemetry, UI kill/steer, and Overview/SSE UX."""

    def test_multi_worker_inherit_find_db_disambiguation_and_desktop_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli_root, desk_root, shared_ws = root / "antigravity-cli", root / "antigravity", root / "repo"
            shared_ws.mkdir(parents=True, exist_ok=True)
            base_ns = time.time_ns()
            min_mt = base_ns - 5_000_000_000

            # Stale DB outside min_mt window must be ignored
            stale_db = cli_root / "conversations" / "cid-stale.db"
            _make_conv_db(stale_db, cid="cid-stale", workspace=shared_ws, inp=100, out=10, steps=1)
            stale_sec = (min_mt - 10_000_000_000) / 1e9
            os.utime(stale_db, (stale_sec, stale_sec))

            # Desktop DB exists before any CLI worker DB -> Desktop fallback works when unclaimed, skips when claimed!
            desk_db = desk_root / "conversations" / "cid-desk-1.db"
            _make_conv_db(desk_db, cid="cid-desk-1", workspace=shared_ws, inp=500, out=50, steps=3)
            watcher_a = sw_mod._ConvWatcher([cli_root, desk_root], sw_mod._ConvWatcher.norm_ws(str(shared_ws)), min_mt)
            found_desk = watcher_a.find_db("")
            assert found_desk is not None
            self.assertEqual(found_desk[1], "cid-desk-1")
            self.assertIsNone(watcher_a.find_db("", claimed_cids={"cid-desk-1"}))

            # Two concurrent ws:inherit workers on CLI root sharing shared_ws
            db_w1 = cli_root / "conversations" / "cid-worker-1.db"
            db_w2 = cli_root / "conversations" / "cid-worker-2.db"
            _make_conv_db(db_w1, cid="cid-worker-1", workspace=shared_ws, inp=2000, out=100, steps=4)
            _make_conv_db(db_w2, cid="cid-worker-2", workspace=shared_ws, inp=3000, out=300, steps=6)
            t1 = (base_ns + 1_000_000_000) / 1e9
            t2 = (base_ns + 2_000_000_000) / 1e9
            os.utime(db_w1, (t1, t1))
            os.utime(db_w2, (t2, t2))

            # CLI roots take priority over Desktop; selects freshest unclaimed DB rather than returning None!
            watcher_1 = sw_mod._ConvWatcher([cli_root, desk_root], sw_mod._ConvWatcher.norm_ws(str(shared_ws)), min_mt)
            f2 = watcher_1.find_db("", claimed_cids={"cid-desk-1"})
            assert f2 is not None
            self.assertEqual(f2[1], "cid-worker-2")
            tel2 = watcher_1.poll(*f2)
            self.assertEqual(tel2, (3300, 6, "thinking", "gemini-4-neon"))

            # Sibling worker excludes cid-worker-2 via claimed_cids -> cleanly discovers cid-worker-1!
            watcher_2 = sw_mod._ConvWatcher([cli_root, desk_root], sw_mod._ConvWatcher.norm_ws(str(shared_ws)), min_mt)
            f1 = watcher_2.find_db("", claimed_cids={"cid-desk-1", "cid-worker-2"})
            assert f1 is not None
            self.assertEqual(f1[1], "cid-worker-1")
            tel1 = watcher_2.poll(*f1)
            self.assertEqual(tel1, (2100, 4, "thinking", "gemini-4-neon"))

            # Sticky continuity: watcher_2 stays on cid-worker-1 even if a newer DB appears while cid-worker-1 is unclaimed
            db_w3 = cli_root / "conversations" / "cid-worker-3.db"
            _make_conv_db(db_w3, cid="cid-worker-3", workspace=shared_ws, inp=900, out=90, steps=2)
            t3 = (base_ns + 3_000_000_000) / 1e9
            os.utime(db_w3, (t3, t3))
            f1_sticky = watcher_2.find_db("", claimed_cids={"cid-desk-1", "cid-worker-2"})
            assert f1_sticky is not None
            self.assertEqual(f1_sticky[1], "cid-worker-1")

    def test_stream_json_incremental_step_counting_and_clean_activity_sanitization(self) -> None:
        # 1) Sanitizer strips raw prompt / turn-brief prefixes while preserving crisp summaries
        self.assertEqual(sanitize_activity(""), "")
        self.assertEqual(sanitize_activity("   "), "")
        self.assertEqual(sanitize_activity("turn #1: @phase2-telemetry-ui You are phase2-telemetry-ui on Ring 3"), "running turn #1")
        self.assertEqual(sanitize_activity("turn #2: [FLEET-BOARD #42 coordinator #main] @worker check"), "handling board #42")
        self.assertEqual(sanitize_activity("turn #3: tool: run_command"), "tool: run_command")
        self.assertEqual(sanitize_activity("[FLEET-WAKE] @worker check status"), "processing wakeup")
        self.assertEqual(sanitize_activity("Posted #42"), "Posted #42")
        self.assertEqual(sanitize_activity("thinking"), "thinking")
        msg_48 = "@worker " + ("x" * 40)
        msg_49 = "@worker " + ("x" * 41)
        self.assertEqual(len(msg_48), 48)
        self.assertEqual(sanitize_activity(msg_48), msg_48)
        self.assertEqual(sanitize_activity(msg_49), "processing brief")

        # 2) Recognized tool-use / assistant / thinking / content_block_start events increment steps before result!
        ev_tool = parse_stream_json_event(json.dumps({"type": "tool_call", "name": "run_command"}))
        ev_blk = parse_stream_json_event(json.dumps({"type": "content_block_start", "content_block": {"type": "tool_use", "name": "edit_file"}}))
        ev_asst = parse_stream_json_event(json.dumps({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "..."}]}}))
        ev_user_echo = parse_stream_json_event(json.dumps({"type": "message", "role": "user", "content": "echo"}))
        assert ev_tool is not None and ev_blk is not None and ev_asst is not None
        self.assertEqual(ev_tool["kind"], "step_update")
        self.assertEqual(ev_tool["step_delta"], 1)
        self.assertEqual(ev_tool["activity"], "tool: run_command")
        self.assertEqual(ev_blk["activity"], "tool: edit_file")
        self.assertEqual(ev_blk["step_delta"], 1)
        self.assertEqual(ev_asst["activity"], "thinking")
        self.assertEqual(ev_asst["step_delta"], 1)
        self.assertIsNone(ev_user_echo)

        # 3) Incremental apply_stream_event counts steps mid-turn (without waiting for final result)
        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            db.create_fleet("Steps Fleet", fleet_id="flt_st")
            db.upsert_member("flt_st", "w1", node_alias="deck", state="working", activity="turn #1: @w1 You are w1 on Ring 3")
            handle = WorkerHandle(fleet_id="flt_st", worker_name="w1", node_alias="deck", state="working")

            apply_stream_event(db, "flt_st", "w1", json.dumps({"type": "tool_call", "name": "run_command"}), handle=handle)
            apply_stream_event(db, "flt_st", "w1", json.dumps({"type": "thinking"}), handle=handle)
            apply_stream_event(db, "flt_st", "w1", json.dumps({"type": "tool_use", "tool_name": "edit_file"}), handle=handle)
            m = db.get_member("flt_st", "w1")
            assert m is not None
            self.assertEqual(m["steps"], 3)
            self.assertEqual(m["activity"], "tool: edit_file")

            # prepare_activity_update supports step_delta & replaces raw turn prompt with clean watcher activity
            kw, err = prepare_activity_update(
                {"step_delta": 2, "activity": "turn #4: @w1 You are w1...", "source": "watcher"},
                {"steps": 3, "state": "working", "activity": "turn #1: @w1 You are w1..."},
            )
            self.assertIsNone(err)
            assert kw is not None
            self.assertEqual(kw["steps"], 5)
            self.assertEqual(kw["activity"], "running turn #4")

            kw2, err2 = prepare_activity_update(
                {"activity": "working", "source": "watcher"},
                {"steps": 5, "state": "working", "activity": "turn #1: @w1 You are w1..."},
            )
            self.assertIsNone(err2)
            assert kw2 is not None
            self.assertEqual(kw2["activity"], "working")

    def test_sidecar_ui_steer_board_post_fallback_and_dirtyroom_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Steer Fallback", fleet_id="flt_sf")
            db.upsert_member("flt_sf", "stream-w", node_alias="steamdeck", transport="headless_stream", state="working", conversation_id="")

            with FleetBoardServer(board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_sf") as srv:
                # 1) Dry-run validates without posting to board
                st_dry, d_dry = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_sf"},
                    body={"action": "steer", "fleet_id": "flt_sf", "member_name": "stream-w", "message": "Prioritize tests", "dry_run": True},
                )
                self.assertEqual(st_dry, 200)
                self.assertTrue(d_dry["ok"])
                self.assertEqual(d_dry["route"], "board_post")
                self.assertEqual(d_dry["transport_used"], "dry_run")
                self.assertEqual(d_dry["preview_text"], "@stream-w Prioritize tests")
                self.assertEqual(db.read_messages("flt_sf"), [])

                # 2) Live steer for CID-less headless_stream delivers @member board post + action:steer SSE tick
                ver_before = srv._event_hub.version
                st_ok, d_ok = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_sf"},
                    body={"action": "steer", "fleet_id": "flt_sf", "member_name": "stream-w", "message": "Focus on AFF 100"},
                )
                self.assertEqual(st_ok, 200)
                self.assertTrue(d_ok["ok"])
                self.assertEqual(d_ok["route"], "board_post")
                self.assertEqual(d_ok["transport_used"], "board_post")
                self.assertGreaterEqual(d_ok["latency_ms"], 0.0)
                self.assertLess(d_ok["latency_ms"], 5000.0)
                self.assertIn("@stream-w", d_ok["message"]["text"])
                self.assertIn("stream-w", d_ok["message"]["wake_targets"])
                sentinel = root / "board_wake.seq"
                self.assertTrue(sentinel.is_file())
                self.assertEqual(sentinel.read_text(encoding="utf-8").strip(), f"flt_sf:{d_ok['seq']}")
                self.assertFalse(_touch_wake_sentinel_safe(type("_MemDB", (), {"db_path": ":memory:"})(), "flt_sf", 1))
                self.assertFalse(_touch_wake_sentinel_safe(type("_EmptyDB", (), {"db_path": ""})(), "flt_sf", 1))
                ver_after, sse_ev, closed = srv._event_hub.wait_next(ver_before, timeout=0.1)
                self.assertFalse(closed)
                self.assertGreater(ver_after, ver_before)
                assert sse_ev is not None
                self.assertEqual(sse_ev["kind"], "action:steer")
                self.assertEqual(sse_ev["head_seq"], d_ok["seq"])

                # 3) D6 .dirtyroom/ guard MUST still block CID-less board-post steer with 422!
                msg_count_before = len(db.read_messages("flt_sf"))
                st_blk, d_blk = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_sf"},
                    body={"action": "steer", "fleet_id": "flt_sf", "member_name": "stream-w", "message": "Inspect .dirtyroom/keys.bin"},
                )
                self.assertEqual(st_blk, 422)
                self.assertFalse(d_blk["ok"])
                self.assertTrue(d_blk.get("blocked"))
                self.assertEqual(len(db.read_messages("flt_sf")), msg_count_before)

    def test_sidecar_ui_kill_control_directive_and_unlanded_share_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Kill Control", fleet_id="flt_kc")
            db.upsert_member("flt_kc", "share-unlanded", node_alias="deck", workspace_mode="share", branch_name="fleet/flt_kc/share-unlanded", state="working")
            db.upsert_member("flt_kc", "share-forced", node_alias="deck", workspace_mode="share", branch_name="fleet/flt_kc/share-forced", state="working")
            db.upsert_member("flt_kc", "share-landed", node_alias="deck", workspace_mode="share", branch_name="fleet/flt_kc/share-landed", state="working")
            db.record_harvest("flt_kc", "share-landed", branch_name="fleet/flt_kc/share-landed", status="landed", gate2_verdict="PASS")

            with FleetBoardServer(board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_kc") as srv:
                # 1) Unlanded share worker -> killed + control directive + kill_requested_at + unlanded_share_warning
                ver_before = srv._event_hub.version
                st_u, d_u = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_kc"},
                    body={"action": "kill", "fleet_id": "flt_kc", "member_name": "share-unlanded", "reason": "stalled"},
                )
                self.assertEqual(st_u, 200)
                self.assertTrue(d_u["ok"])
                self.assertEqual(d_u["member"]["state"], "killed")
                self.assertTrue(d_u.get("kill_requested_at"))
                self.assertEqual(d_u["member"]["metadata"]["kill_requested_at"], d_u["kill_requested_at"])
                self.assertTrue(d_u.get("unlanded_share_warning"))
                self.assertIn("unlanded_share_warning", d_u["member"]["metadata"])
                self.assertEqual(d_u["control_message"]["kind"], "control")
                self.assertIn("[control:kill] @share-unlanded", d_u["control_message"]["text"])
                _, ev_k, _ = srv._event_hub.wait_next(ver_before, timeout=0.1)
                assert ev_k is not None
                self.assertEqual(ev_k["kind"], "action:kill")

                # 2) force=True suppresses unlanded_share_warning
                st_f, d_f = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_kc"},
                    body={"action": "kill", "fleet_id": "flt_kc", "member_name": "share-forced", "force": True},
                )
                self.assertEqual(st_f, 200)
                self.assertNotIn("unlanded_share_warning", d_f)
                self.assertEqual(d_f["control_message"]["kind"], "control")

                # 3) Already-landed share worker produces no unlanded_share_warning
                st_l, d_l = _http_req(
                    srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "ui_tok_kc"},
                    body={"action": "kill", "fleet_id": "flt_kc", "member_name": "share-landed"},
                )
                self.assertEqual(st_l, 200)
                self.assertNotIn("unlanded_share_warning", d_l)
                self.assertEqual(d_l["control_message"]["kind"], "control")

                # 4) /api/fleet snapshot sanitizes raw turn #N: prefixes on members
                db.upsert_member("flt_kc", "raw-act", node_alias="deck", state="working", activity="turn #1: @raw-act You are raw-act on Ring 3")
                st_snap, snap = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_kc", headers={"X-Sidecar-Token": "ui_tok_kc"})
                self.assertEqual(st_snap, 200)
                raw_m = next(m for m in snap["members"] if m["name"] == "raw-act")
                self.assertEqual(raw_m["activity"], "running turn #1")

    def test_board_sse_bounded_history_and_urgent_kind_preservation(self) -> None:
        hub = BoardEventHub(max_clients=4, max_history=3)
        v1 = hub.publish("flt_1", etag="e1", head_seq=-5, kind="activity")
        v2 = hub.publish("flt_1", etag="e2", head_seq=10, kind="action:kill")
        v3 = hub.publish("flt_1", etag="e3", head_seq=10, kind="activity")
        v4 = hub.publish("flt_1", etag="e4", head_seq=11, kind="sub_swarm")
        self.assertEqual((v1, v2, v3, v4), (1, 2, 3, 4))
        self.assertEqual(len(hub._events), 3)
        # Client behind v1 sees latest version v4 & head_seq 11, with urgent action:kill preserved!
        ver, ev, closed = hub.wait_next(1, timeout=0.05)
        self.assertFalse(closed)
        self.assertEqual(ver, 4)
        assert ev is not None
        self.assertEqual(ev["kind"], "action:kill")
        self.assertEqual(ev["head_seq"], 11)

    def test_app_js_overview_auto_threads_and_sse_debounce(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for app.js regression tests")
        assert node_bin is not None

        script = r"""
require("./bridge.js");
require("./dom.js");
require("./hive.js");
require("./graph.js");
require("./raw.js");
require("./app.js");
const appMod = globalThis.FleetBoardApp;
const { createFleetBoardApp, deriveOverviewThreads, sanitizeActivityLabel, SSE_TICK_DEBOUNCE_MS } = appMod;

if (SSE_TICK_DEBOUNCE_MS < 250) throw new Error("Expected SSE_TICK_DEBOUNCE_MS >= 250, got " + SSE_TICK_DEBOUNCE_MS);
if (sanitizeActivityLabel("turn #1: @w1 You are w1") !== "running turn #1") throw new Error("sanitizeActivityLabel failed on raw prompt");
if (sanitizeActivityLabel("turn #2: tool: run_command") !== "tool: run_command") throw new Error("sanitizeActivityLabel failed on tool");

// Minimal DOM harness
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.style = {}; this.dataset = {};
    this._text = ""; this.className = ""; this.listeners = {};
    this.classList = {
      _set: new Set(),
      add: (...cs) => cs.forEach((c) => this.classList._set.add(c)),
      remove: (...cs) => cs.forEach((c) => this.classList._set.delete(c)),
      toggle: (c, f) => (f === undefined ? (this.classList._set.has(c) ? this.classList._set.delete(c) : this.classList._set.add(c)) : (f ? this.classList._set.add(c) : this.classList._set.delete(c))),
      contains: (c) => this.classList._set.has(c),
    };
  }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v ?? ""); }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; }
  insertBefore(c, r) { const i = r ? this.children.indexOf(r) : -1; if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === "class") this.className = String(v); }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  removeEventListener() {}
  querySelectorAll() { return []; }
  querySelector() { return null; }
}
const byId = {};
for (const id of ["loading","empty-state","board","fleet-select","live-pill","live-label","quota-pill","nodes-pill","tab-count-board","tab-count-members","ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots","channel-pills","feed","members-list","m-summary"]) byId[id] = new El("div");
const doc = { documentElement: new El("html"), hidden: false, title: "", getElementById: (id) => byId[id] || null, createElement: (t) => new El(t), createElementNS: (_n, t) => new El(t), createTextNode: (t) => ({ textContent: String(t) }), querySelectorAll: () => [], addEventListener() {}, removeEventListener() {} };
const win = { addEventListener() {}, removeEventListener() {} };
const collectText = (n) => !n ? "" : [n.textContent || "", ...(n.children || []).map(collectText)].join(" ");

// Fake timers to deterministically test >=250ms trailing coalesce + immediate flush on done / action:*
let nextTid = 1;
const timers = new Map();
const origSetTimeout = globalThis.setTimeout, origClearTimeout = globalThis.clearTimeout;
globalThis.setTimeout = (fn, ms) => { const id = nextTid++; timers.set(id, { fn, ms }); return id; };
globalThis.clearTimeout = (id) => { timers.delete(id); };

let sseHandlers = null, getCalls = 0;
const bridge = {
  getJson: async () => { getCalls += 1; return { unchanged: true }; },
  postJson: async () => ({ ok: true }),
  onWorkspaceChange: () => () => {},
  onFocusFleet: () => () => {},
  connectEvents: (_url, handlers) => { sseHandlers = handlers; return { close() {} }; },
};

const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false, connectEvents: true });

// 1) Overview auto-derived threads when plan.json is null/absent on fleet with members
app.applySnapshot({
  etag: "e1",
  fleet: { fleet_id: "flt_auto", title: "Live Wave", status: "active" },
  fleets: [{ fleet_id: "flt_auto", title: "Live Wave", status: "active" }],
  plan: null,
  nodes: [{ alias: "anchor", role: "anchor", is_local: true, reachable: true }, { alias: "steamdeck", role: "worker", reachable: true }],
  members: [
    { name: "coordinator", role: "coordinator", node_alias: "anchor", local: true, state: "waiting", activity: "Coordinating" },
    { name: "phase2-ui", role: "worker", node_alias: "steamdeck", state: "working", activity: "turn #1: @phase2-ui You are phase2-ui on steamdeck" },
  ],
  messages: [], harvests: [], screenshots: [], alerts: [],
});

const goalTxt = collectText(byId["ov-goal"]);
const threadsTxt = collectText(byId["ov-threads"]);
if (goalTxt.includes("No plan.json goal recorded yet")) throw new Error("Fallback goal still rendered empty plan.json placeholder: " + goalTxt);
if (!threadsTxt.includes("Active Fleet Roster")) throw new Error("Auto-derived Overview threads missing 'Active Fleet Roster': " + threadsTxt);
if (threadsTxt.includes("You are phase2-ui")) throw new Error("Raw prompt leaked into Overview thread task: " + threadsTxt);
if (!threadsTxt.includes("phase2-ui")) throw new Error("Auto-derived Overview missing worker member: " + threadsTxt);

// Authored plan.json threads MUST still override auto-derived fallback whenever present!
app.applySnapshot({
  etag: "e2",
  fleet: { fleet_id: "flt_auto", title: "Live Wave", status: "active" },
  fleets: [{ fleet_id: "flt_auto", title: "Live Wave", status: "active" }],
  plan: { goal: { title: "Ship Parity", line: "Authored plan goal" }, threads: [{ id: "t1", title: "Authored Thread", tasks: ["phase2-ui"] }] },
  nodes: [], members: [{ name: "phase2-ui", role: "worker", node_alias: "steamdeck", state: "working", activity: "tool: edit_file" }],
  messages: [], harvests: [], screenshots: [], alerts: [],
});
const authoredTxt = collectText(byId["ov-threads"]);
if (!authoredTxt.includes("Authored Thread") || !authoredTxt.includes("Plan Threads")) throw new Error("Authored plan.json threads not rendered: " + authoredTxt);

// 2) SSE debounce: 5 rapid watcher heartbeats coalesce into 1 trailing timer >= 250ms
(async () => {
getCalls = 0;
timers.clear();
for (let i = 1; i <= 5; i++) {
  sseHandlers.onTick({ etag: "hb-" + i, kind: i % 2 === 0 ? "sub_swarm" : "activity" });
}
if (getCalls !== 0) throw new Error("Watcher heartbeats triggered immediate fetch instead of debouncing: " + getCalls);
const pending = [...timers.values()].filter((t) => t.ms === SSE_TICK_DEBOUNCE_MS);
if (pending.length !== 1) throw new Error("Expected exactly 1 coalesced >=250ms debounce timer, got " + pending.length);
pending[0].fn();
await Promise.resolve();
await Promise.resolve();
if (getCalls !== 1) throw new Error("Expected 1 coalesced fetch after debounce timer fired, got " + getCalls);

// 3) Immediate flush on kind === "done" and action:* (cancelling pending debounce timer!)
getCalls = 0;
timers.clear();
sseHandlers.onTick({ etag: "hb-99", kind: "activity" });
if (getCalls !== 0) throw new Error("Expected 0 fetches on heartbeat before urgent event");
sseHandlers.onTick({ etag: "act-1", kind: "action:kill" });
await Promise.resolve();
await Promise.resolve();
if (getCalls !== 1) throw new Error("action:kill did not flush immediately: " + getCalls);
if ([...timers.values()].some((t) => t.ms === SSE_TICK_DEBOUNCE_MS)) throw new Error("Pending debounce timer was not cancelled on action:kill flush");

sseHandlers.onTick({ etag: "done-1", kind: "done" });
await Promise.resolve();
await Promise.resolve();
if (getCalls !== 2) throw new Error("kind==='done' did not flush immediately: " + getCalls);

app.destroy();
globalThis.setTimeout = origSetTimeout;
globalThis.clearTimeout = origClearTimeout;
console.log("OK_PHASE2B_APP_JS");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        res = subprocess.run([node_bin, "-e", script], cwd=str(BOARD_DIR), capture_output=True, text=True, timeout=5.0)
        self.assertEqual(res.returncode, 0, f"app.js regression failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
        self.assertIn("OK_PHASE2B_APP_JS", res.stdout)

        # In-memory SSE route checks: auth gating (token + session cookie), retry header, and TTL deadline
        import io
        from types import SimpleNamespace
        from harness.fleet.board_server_routes import handle_sse_events
        from harness.fleet.board_sse import BoardEventHub, DEFAULT_SSE_RETRY_MS

        class _FakeSSEHandler:
            def __init__(self, tok: str = "", sid: str = "") -> None:
                self._tok, self._sid = tok, sid
                self.status = 0
                self.headers: dict[str, str] = {}
                self.json_body: dict = {}
                self.wfile = io.BytesIO()
                self.close_connection = False

            def _ui_token(self, _q: dict) -> str:
                return self._tok

            def _session_id(self) -> str:
                return self._sid

            def _send_json(self, code: int, body: dict) -> None:
                self.status, self.json_body = code, body

            def send_response(self, code: int) -> None:
                self.status = code

            def send_header(self, k: str, v: str) -> None:
                self.headers[k] = v

            def end_headers(self) -> None:
                pass

        hub = BoardEventHub(max_clients=2)
        auth = SimpleNamespace(verify_ui_session=lambda s: s == "sid-ok")
        ctrl = SimpleNamespace(
            ui_token="tok-ok",
            verify_ui_token=lambda t: t == "tok-ok",
            _auth=auth,
            _event_hub=hub,
            board_db=SimpleNamespace(resolve_active_fleet_id=lambda _x: "flt-1"),
            _sse_keepalive=0.015,
            sse_max_lifetime_seconds=ci_budget(0.20),
        )
        # 1) Missing token & session -> 401
        h_deny = _FakeSSEHandler()
        handle_sse_events(h_deny, ctrl, {})
        self.assertEqual(h_deny.status, 401)
        # 2) Valid token -> 200, retry line emitted, TTL waits for deadline and emits keepalive
        h_tok = _FakeSSEHandler(tok="tok-ok")
        handle_sse_events(h_tok, ctrl, {})
        self.assertEqual(h_tok.status, 200)
        raw_tok = h_tok.wfile.getvalue()
        self.assertTrue(raw_tok.startswith(f"retry: {DEFAULT_SSE_RETRY_MS}\n\n".encode("utf-8")))
        self.assertIn(b": keepalive\n\n", raw_tok)
        # 3) Valid session cookie without token -> 200
        ctrl.sse_max_lifetime_seconds = 0.02
        h_sid = _FakeSSEHandler(sid="sid-ok")
        handle_sse_events(h_sid, ctrl, {})
        self.assertEqual(h_sid.status, 200)
        # 4) Empty ui_token (auth disabled) -> 200
        ctrl.ui_token = ""
        h_open = _FakeSSEHandler()
        handle_sse_events(h_open, ctrl, {})
        self.assertEqual(h_open.status, 200)


if __name__ == "__main__":
    unittest.main()
