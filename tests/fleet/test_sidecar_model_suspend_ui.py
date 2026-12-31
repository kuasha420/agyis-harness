#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for Phase 3C: Sidecar UI model switch, suspend/revive, member logs & AAA controls."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.board_server_routes import MAX_MEMBER_LOGS_BYTES, MAX_MEMBER_LOGS_LINES

BOARD_DIR = Path(__file__).resolve().parents[2] / "harness" / "fleet" / "assets" / "board"


def _http_req(
    port: int, method: str, path: str, *, headers: dict[str, str] | None = None, body: dict | None = None,
) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        hdrs = dict(headers or {})
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.update({"Content-Type": "application/json", "Content-Length": str(len(raw))})
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        raw_resp = resp.read()
        return resp.status, json.loads(raw_resp.decode("utf-8")), raw_resp
    finally:
        conn.close()


class TestPhase3CSidecarControls(unittest.TestCase):
    """Verify UI-authenticated model/suspend/revive actions, bounded member logs, and board UI control wiring."""

    def test_ui_auth_enforcement_for_new_actions_and_member_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Auth Fleet", fleet_id="flt_auth")
            db.upsert_member("flt_auth", "w1", node_alias="steamdeck", state="working", model="gemini-4-neon")

            with FleetBoardServer(
                board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_3c",
            ) as srv:
                for act, extra in (("model", {"model": "gemini-4-helium"}), ("suspend", {}), ("revive", {})):
                    st_no, d_no, _ = _http_req(srv.port, "POST", "/api/action", body={"action": act, "fleet_id": "flt_auth", "member_name": "w1", **extra})
                    self.assertEqual(st_no, 401)
                    self.assertFalse(d_no["ok"])
                    st_bad, _, _ = _http_req(
                        srv.port, "POST", "/api/action", headers={"X-Sidecar-Token": "wrong"},
                        body={"action": act, "fleet_id": "flt_auth", "member_name": "w1", **extra},
                    )
                    self.assertEqual(st_bad, 401)

                st_l0, d_l0, _ = _http_req(srv.port, "GET", "/api/member/logs?fleet_id=flt_auth&member=w1")
                self.assertEqual(st_l0, 401)
                self.assertFalse(d_l0["ok"])
                st_lbad, _, _ = _http_req(srv.port, "GET", "/api/member/logs?fleet_id=flt_auth&member=w1", headers={"X-Sidecar-Token": "bad"})
                self.assertEqual(st_lbad, 401)

            # Ephemeral mode must fail closed on /api/member/logs even with no ui_token configured
            with FleetBoardServer(
                mode="ephemeral", board_db=db, broker_file=root / "ephem.json", token_file=root / "ephem_tok.json", ui_token="",
            ) as ephem:
                st_e, _, _ = _http_req(ephem.port, "GET", "/api/member/logs?fleet_id=flt_auth&member=w1")
                self.assertEqual(st_e, 401)

    def test_action_model_switch_validation_killed_409_db_update_and_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Model Fleet", fleet_id="flt_mod")
            db.upsert_member("flt_mod", "w-live", node_alias="steamdeck", state="working", model="gemini-4-neon")
            db.upsert_member("flt_mod", "w-dead", node_alias="steamdeck", state="killed", model="gemini-4-neon")
            hdrs = {"X-Sidecar-Token": "ui_tok_mod"}

            with FleetBoardServer(
                board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_mod",
            ) as srv:
                # Empty / invalid model -> 400
                st_empty, d_empty, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "model", "fleet_id": "flt_mod", "member_name": "w-live", "model": "   "},
                )
                self.assertEqual(st_empty, 400)
                self.assertFalse(d_empty["ok"])

                st_nl, _, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "model", "fleet_id": "flt_mod", "member_name": "w-live", "model": "bad\nmodel"},
                )
                self.assertEqual(st_nl, 400)

                # Killed member -> 409
                st_k, d_k, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "model", "fleet_id": "flt_mod", "member_name": "w-dead", "model": "gemini-4-helium"},
                )
                self.assertEqual(st_k, 409)
                self.assertFalse(d_k["ok"])

                # Valid model switch updates DB, posts [control:model], touches sentinel, publishes SSE action:model
                ver_before = srv._event_hub.version
                st_ok, d_ok, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={
                        "action": "model", "fleet_id": "flt_mod", "member_name": "w-live",
                        "model": "gemini-4-helium", "effort": "high", "reason": "speedup", "force": True,
                    },
                )
                self.assertEqual(st_ok, 200)
                self.assertTrue(d_ok["ok"])
                self.assertEqual(d_ok["model"], "gemini-4-helium")
                self.assertEqual(d_ok["member"]["model"], "gemini-4-helium")
                self.assertEqual(d_ok["member"]["metadata"]["effort"], "high")
                self.assertEqual(d_ok["member"]["metadata"]["previous_model"], "gemini-4-neon")
                self.assertEqual(d_ok["control_message"]["kind"], "control")
                self.assertIn("[control:model] @w-live -> gemini-4-helium", d_ok["control_message"]["text"])
                sentinel = root / "board_wake.seq"
                self.assertTrue(sentinel.is_file())
                self.assertEqual(sentinel.read_text(encoding="utf-8").strip(), f"flt_mod:{d_ok['control_message']['seq']}")
                _, ev, _ = srv._event_hub.wait_next(ver_before, timeout=0.1)
                assert ev is not None
                self.assertEqual(ev["kind"], "action:model")

                # Optional ctrl._model_handler delegation
                seen: list[dict] = []
                srv._model_handler = lambda fid, m, **kw: (seen.append({"fid": fid, "m": m, **kw}) or {"name": m, "model": kw["model"]})
                ver_h = srv._event_hub.version
                st_h, d_h, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "model", "fleet_id": "flt_mod", "member_name": "w-live", "model": "gemini-4-carbon", "effort": "low"},
                )
                self.assertEqual(st_h, 200)
                self.assertTrue(d_h["ok"])
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0]["model"], "gemini-4-carbon")
                self.assertEqual(seen[0]["effort"], "low")
                _, ev_h, _ = srv._event_hub.wait_next(ver_h, timeout=0.1)
                assert ev_h is not None
                self.assertEqual(ev_h["kind"], "action:model")

    def test_action_suspend_and_revive_lifecycle_d6_guard_and_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Lifecycle Fleet", fleet_id="flt_lc")
            db.upsert_member("flt_lc", "w1", node_alias="steamdeck", state="working", model="gemini-4-neon")
            db.upsert_member("flt_lc", "w-dead", node_alias="steamdeck", state="killed")
            hdrs = {"X-Sidecar-Token": "ui_tok_lc"}

            with FleetBoardServer(
                board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_lc",
            ) as srv:
                # 409 on killed for both suspend and revive
                st_sk, _, _ = _http_req(srv.port, "POST", "/api/action", headers=hdrs, body={"action": "suspend", "fleet_id": "flt_lc", "member_name": "w-dead"})
                st_rk, _, _ = _http_req(srv.port, "POST", "/api/action", headers=hdrs, body={"action": "revive", "fleet_id": "flt_lc", "member_name": "w-dead"})
                self.assertEqual((st_sk, st_rk), (409, 409))

                # Suspend transitions w1 -> stopped, records suspend_requested_at, posts [control:suspend], wakes sentinel, SSE tick
                ver_s = srv._event_hub.version
                st_s, d_s, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "suspend", "fleet_id": "flt_lc", "member_name": "w1", "reason": "cooldown"},
                )
                self.assertEqual(st_s, 200)
                self.assertTrue(d_s["ok"])
                self.assertEqual(d_s["member"]["state"], "stopped")
                self.assertTrue(d_s["suspend_requested_at"])
                self.assertEqual(d_s["member"]["metadata"]["suspend_requested_at"], d_s["suspend_requested_at"])
                self.assertEqual(d_s["control_message"]["kind"], "control")
                self.assertIn("[control:suspend] @w1 (cooldown)", d_s["control_message"]["text"])
                _, ev_s, _ = srv._event_hub.wait_next(ver_s, timeout=0.1)
                assert ev_s is not None
                self.assertEqual(ev_s["kind"], "action:suspend")

                # D6 .dirtyroom/ guard blocks revive message with 422 and leaves member stopped without posting
                msgs_before = len(db.read_messages("flt_lc"))
                st_blk, d_blk, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "revive", "fleet_id": "flt_lc", "member_name": "w1", "message": "Check .dirtyroom/dump.bin"},
                )
                self.assertEqual(st_blk, 422)
                self.assertFalse(d_blk["ok"])
                self.assertTrue(d_blk.get("blocked"))
                self.assertEqual(len(db.read_messages("flt_lc")), msgs_before)
                m_after_blk = db.get_member("flt_lc", "w1")
                assert m_after_blk is not None
                self.assertEqual(m_after_blk["state"], "stopped")

                # Clean revive transitions stopped -> waiting, updates model, posts @w1 wake/revive post, wakes sentinel, SSE tick
                ver_r = srv._event_hub.version
                st_r, d_r, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={"action": "revive", "fleet_id": "flt_lc", "member_name": "w1", "message": "Resume Phase 3C", "model": "gemini-4-helium"},
                )
                self.assertEqual(st_r, 200)
                self.assertTrue(d_r["ok"])
                self.assertEqual(d_r["member"]["state"], "waiting")
                self.assertEqual(d_r["member"]["model"], "gemini-4-helium")
                self.assertIn("@w1", d_r["message"]["text"])
                self.assertIn("w1", d_r["message"]["wake_targets"])
                self.assertEqual((root / "board_wake.seq").read_text(encoding="utf-8").strip(), f"flt_lc:{d_r['seq']}")
                _, ev_r, _ = srv._event_hub.wait_next(ver_r, timeout=0.1)
                assert ev_r is not None
                self.assertEqual(ev_r["kind"], "action:revive")

                # Optional _suspend_handler and _revive_handler delegation
                calls: list[str] = []
                srv._suspend_handler = lambda fid, m, **kw: (calls.append(f"suspend:{m}:{kw['reason']}") or {"name": m, "state": "stopped"})
                srv._revive_handler = lambda fid, m, **kw: (calls.append(f"revive:{m}:{kw['message']}") or {"name": m, "state": "waiting"})
                st_sh, _, _ = _http_req(srv.port, "POST", "/api/action", headers=hdrs, body={"action": "suspend", "fleet_id": "flt_lc", "member_name": "w1", "reason": "pause"})
                st_rh, _, _ = _http_req(srv.port, "POST", "/api/action", headers=hdrs, body={"action": "revive", "fleet_id": "flt_lc", "member_name": "w1", "message": "go"})
                self.assertEqual((st_sh, st_rh), (200, 200))
                self.assertEqual(calls, ["suspend:w1:pause", "revive:w1:go"])

    def test_get_member_logs_sanitization_traversal_guard_and_16kib_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Logs Fleet", fleet_id="flt_logs")
            secret_tok = "ghp_" + ("A1b2C3d4" * 4)
            db.upsert_member(
                "flt_logs", "w-diag", node_alias="steamdeck", state="working", model="gemini-4-neon",
                activity="tool: pytest",
                metadata={
                    "stderr_tail": [
                        f"auth failed Bearer {secret_tok} at /home/alice/secret/repo",
                        "Traceback: ValueError on line 42",
                    ],
                    "last_error": "timeout waiting for peer",
                },
            )
            db.post_message("flt_logs", "w-diag", f"Progress note with key {secret_tok} in /home/alice/work")
            # Flood > 200 large posts to verify strict <= 200 lines AND <= 16 KiB byte cap
            for idx in range(140):
                db.post_message("flt_logs", "w-diag", f"event-{idx}: " + ("diag_chunk_" * 22))
            hdrs = {"X-Sidecar-Token": "ui_tok_logs"}

            with FleetBoardServer(
                board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_logs",
            ) as srv:
                # Path traversal rejection -> 400
                for bad_m in ("../etc/passwd", "w/../../x", "a\\b", ""):
                    st_b, d_b, _ = _http_req(srv.port, "GET", f"/api/member/logs?fleet_id=flt_logs&member={bad_m}", headers=hdrs)
                    self.assertEqual(st_b, 400)
                    self.assertFalse(d_b["ok"])

                # Unknown member -> 404
                st_nf, _, _ = _http_req(srv.port, "GET", "/api/member/logs?fleet_id=flt_logs&member=ghost", headers=hdrs)
                self.assertEqual(st_nf, 404)

                # Requesting 999 lines clamps max_lines <= 200 and total response <= 16 KiB with zero raw secrets
                st_ok, data, raw_bytes = _http_req(srv.port, "GET", "/api/member/logs?fleet_id=flt_logs&member=w-diag&lines=999", headers=hdrs)
                self.assertEqual(st_ok, 200)
                self.assertTrue(data["ok"])
                self.assertEqual(data["member"], "w-diag")
                self.assertLessEqual(data["max_lines"], MAX_MEMBER_LOGS_LINES)
                self.assertLessEqual(len(data["lines"]), MAX_MEMBER_LOGS_LINES)
                self.assertLessEqual(len(raw_bytes), MAX_MEMBER_LOGS_BYTES)
                self.assertTrue(data["truncated"])
                decoded = raw_bytes.decode("utf-8")
                self.assertNotIn(secret_tok, decoded)
                self.assertNotIn("/home/alice", decoded)

                # Small focused request includes sanitized metadata stderr excerpts
                db.upsert_member(
                    "flt_logs", "w-small", node_alias="steamdeck", state="stopped", model="gemini-4-helium",
                    activity="suspended: check",
                    metadata={"stderr": f"ERR Bearer {secret_tok} /home/bob/app.py", "suspend_reason": "check"},
                )
                db.post_message("flt_logs", "operator", "[control:suspend] @w-small (check)", kind="control")
                st_sm, d_sm, raw_sm = _http_req(srv.port, "GET", "/api/member/logs?fleet_id=flt_logs&member=w-small&lines=20", headers=hdrs)
                self.assertEqual(st_sm, 200)
                self.assertLessEqual(len(raw_sm), MAX_MEMBER_LOGS_BYTES)
                joined = "\n".join(d_sm["lines"])
                self.assertIn("[stderr]", joined)
                self.assertIn("[control:suspend] @w-small", joined)
                self.assertNotIn(secret_tok, joined)
                self.assertNotIn("/home/bob", joined)

    def test_frontend_html_css_and_app_js_controls_wiring_and_xss_safety(self) -> None:
        html = (BOARD_DIR / "index.html").read_text(encoding="utf-8")
        css = (BOARD_DIR / "styles.css").read_text(encoding="utf-8")
        for needle in (
            'id="insp-model-form"', 'id="insp-model-input"', 'id="insp-model-effort"',
            'id="insp-model-apply"', 'id="insp-logs-section"', 'id="insp-logs-output"', 'id="insp-logs-refresh"',
        ):
            self.assertIn(needle, html)
        for css_needle in (":focus-visible", ".btn-warn", ".btn-ok", ".insp-model-form", ".insp-logs-output", "scrollbar-color"):
            self.assertIn(css_needle, css)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for app.js UI control tests")
        assert node_bin is not None

        script = r"""
require("./bridge.js");
require("./dom.js");
require("./hive.js");
require("./graph.js");
require("./raw.js");
require("./app.js");
const { createFleetBoardApp } = globalThis.FleetBoardApp;

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.style = {}; this.dataset = {};
    this._text = ""; this.className = ""; this.listeners = {}; this.value = ""; this.disabled = false; this.focused = false;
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
  set innerHTML(_v) { throw new Error("innerHTML forbidden — XSS violation!"); }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; }
  insertBefore(c, r) { const i = r ? this.children.indexOf(r) : -1; if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === "class") { this.className = String(v); this.classList._set = new Set(String(v).split(/\s+/).filter(Boolean)); } }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  removeEventListener() {}
  focus() { this.focused = true; }
  click() { for (const fn of this.listeners.click || []) fn({ preventDefault() {}, stopPropagation() {}, target: this }); }
  submit() { for (const fn of this.listeners.submit || []) fn({ preventDefault() {}, stopPropagation() {}, target: this }); }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}
const findAll = (n, pred, out = []) => { if (!n) return out; if (pred(n)) out.push(n); for (const c of n.children || []) findAll(c, pred, out); return out; };
const byId = {};
for (const id of [
  "loading","empty-state","board","fleet-select","live-pill","live-label","quota-pill","nodes-pill",
  "tab-count-board","tab-count-members","ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots",
  "channel-pills","feed","members-list","m-summary","toast",
  "inspector-drawer","insp-title","insp-badges","insp-close","insp-meta","insp-shimmer","insp-actions",
  "insp-model-form","insp-model-input","insp-model-effort","insp-model-apply","insp-model-status",
  "insp-logs-section","insp-logs-meta","insp-logs-refresh","insp-logs-output",
  "insp-subworkers","insp-feed","insp-shots","insp-steer-form","insp-steer-target","insp-steer-input","insp-steer-dryrun","insp-steer-send","insp-steer-status",
]) byId[id] = new El("div");
byId["inspector-drawer"].classList.add("hidden");
byId["insp-model-form"].classList.add("hidden");
byId["insp-logs-section"].classList.add("hidden");

const doc = { documentElement: new El("html"), hidden: false, title: "", getElementById: (id) => byId[id] || null, createElement: (t) => new El(t), createElementNS: (_n, t) => new El(t), createTextNode: (t) => ({ textContent: String(t) }), querySelectorAll: () => [], addEventListener() {}, removeEventListener() {} };
const win = { addEventListener() {}, removeEventListener() {} };
const posts = [], gets = [];
const bridge = {
  getJson: async (url) => {
    gets.push(url);
    if (url.startsWith("/api/member/logs")) {
      return { ok: true, member: "w-run", lines: ["[activity] running", "[stderr] <img src=x onerror=alert(1)>"], line_count: 2, truncated: false };
    }
    return { unchanged: true };
  },
  postJson: async (url, payload) => { posts.push({ url, payload }); return { ok: true }; },
  onWorkspaceChange: () => () => {},
  onFocusFleet: () => () => {},
};

const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });
app.applySnapshot({
  etag: "e1",
  fleet: { fleet_id: "flt_ui", title: "Phase 3C", status: "active" },
  fleets: [{ fleet_id: "flt_ui", title: "Phase 3C", status: "active" }],
  nodes: [{ alias: "steamdeck", role: "worker", reachable: true }],
  members: [
    { name: "coordinator", role: "coordinator", node_alias: "anchor", local: true, state: "waiting" },
    { name: "w-run", role: "worker", node_alias: "steamdeck", state: "working", model: "gemini-4-neon", activity: "editing" },
    { name: "w-stop", role: "worker", node_alias: "steamdeck", state: "stopped", model: "gemini-4-helium" },
    { name: "w-kill", role: "worker", node_alias: "steamdeck", state: "killed" },
  ],
  messages: [], harvests: [], screenshots: [], alerts: [],
});

(async () => {
const cards = findAll(byId["members-list"], (n) => n.className.startsWith("member-card"));
const cardBy = (nm) => cards.find((c) => c._m && c._m.name === nm);
const btnOf = (card, act) => findAll(card, (n) => n.getAttribute("data-action") === act)[0];
const vis = (b) => Boolean(b && !b.classList.contains("hidden"));

// Working worker: Suspend + Model + Logs visible, Revive hidden
const cRun = cardBy("w-run");
if (!vis(btnOf(cRun, "suspend")) || vis(btnOf(cRun, "revive")) || !vis(btnOf(cRun, "model-open")) || !vis(btnOf(cRun, "logs"))) {
  throw new Error("w-run button visibility mismatch");
}
// Stopped worker: Revive + Model + Logs visible, Suspend hidden
const cStop = cardBy("w-stop");
if (vis(btnOf(cStop, "suspend")) || !vis(btnOf(cStop, "revive")) || !vis(btnOf(cStop, "model-open"))) {
  throw new Error("w-stop button visibility mismatch");
}
// Killed worker & coordinator: Suspend/Revive/Model/Kill all hidden
const cKill = cardBy("w-kill"), cCoord = cardBy("coordinator");
for (const act of ["suspend", "revive", "model-open", "kill"]) {
  if (vis(btnOf(cKill, act))) throw new Error("killed member exposed " + act);
  if (vis(btnOf(cCoord, act))) throw new Error("coordinator exposed " + act);
}

// Click Suspend on w-run -> POST /api/action {action:"suspend", ...}
btnOf(cRun, "suspend").click();
await Promise.resolve(); await Promise.resolve();
if (!posts.some((p) => p.url === "/api/action" && p.payload.action === "suspend" && p.payload.member_name === "w-run")) {
  throw new Error("Suspend click did not post suspend action: " + JSON.stringify(posts));
}

// Click Revive on w-stop -> POST /api/action {action:"revive", ...}
btnOf(cStop, "revive").click();
await Promise.resolve(); await Promise.resolve();
if (!posts.some((p) => p.url === "/api/action" && p.payload.action === "revive" && p.payload.member_name === "w-stop")) {
  throw new Error("Revive click did not post revive action: " + JSON.stringify(posts));
}

// Click Model on w-run -> opens Inspector + seeds & focuses model input; submit calls action:"model"
btnOf(cRun, "model-open").click();
if (byId["inspector-drawer"].classList.contains("hidden") || !byId["insp-model-input"].focused) {
  throw new Error("Model trigger did not open inspector & focus input");
}
if (!byId["insp-model-input"].value) {
  throw new Error("Model input was not seeded with member.model");
}
byId["insp-model-input"].value = "gemini-4-hydrogen";
byId["insp-model-effort"].value = "medium";
byId["insp-model-form"].submit();
await Promise.resolve(); await Promise.resolve();
if (!posts.some((p) => p.url === "/api/action" && p.payload.action === "model" && p.payload.model === "gemini-4-hydrogen" && p.payload.effort === "medium")) {
  throw new Error("Model submit did not post model action: " + JSON.stringify(posts));
}

// Click Logs on w-run -> GET /api/member/logs rendered strictly via textContent (innerHTML setter throws on XSS)
btnOf(cRun, "logs").click();
await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
if (!gets.some((u) => u.startsWith("/api/member/logs?") && u.includes("member=w-run"))) {
  throw new Error("Logs button did not fetch /api/member/logs: " + JSON.stringify(gets));
}
if (!byId["insp-logs-output"].textContent.includes("<img src=x onerror=alert(1)>")) {
  throw new Error("Logs output missing sanitized textContent: " + byId["insp-logs-output"].textContent);
}
if (byId["insp-logs-section"].classList.contains("hidden")) {
  throw new Error("Logs section remained hidden after Logs click");
}

app.destroy();
console.log("OK_PHASE3C_SIDECAR_UI");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        res = subprocess.run([node_bin, "-e", script], cwd=str(BOARD_DIR), capture_output=True, text=True, timeout=5.0)
        self.assertEqual(res.returncode, 0, f"app.js Phase 3C test failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
        self.assertIn("OK_PHASE3C_SIDECAR_UI", res.stdout)

    def test_sidecar_control_model_post_parses_via_parse_control_directive(self) -> None:
        """Cross-branch regression: `_handle_action_model` post parses cleanly without `->` token."""
        from harness.fleet.board_revive import parse_control_directive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Directive Fleet", fleet_id="flt_dir")
            db.upsert_member("flt_dir", "author-1", node_alias="anchor", state="working", model="gemini-4-helium")
            hdrs = {"X-Sidecar-Token": "ui_tok_dir"}

            with FleetBoardServer(
                board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_tok_dir",
            ) as srv:
                st, data, _ = _http_req(
                    srv.port, "POST", "/api/action", headers=hdrs,
                    body={
                        "action": "model",
                        "fleet_id": "flt_dir",
                        "member_name": "author-1",
                        "model": "gemini-4-neon",
                        "effort": "high",
                        "reason": "quota rebalance",
                    },
                )
                self.assertEqual(st, 200)
                self.assertTrue(data["ok"])
                ctrl_msg = data["control_message"]
                parsed = parse_control_directive(ctrl_msg, "author-1", members=db.list_members("flt_dir"))
                self.assertIsNotNone(parsed)
                assert parsed is not None
                self.assertEqual(parsed["action"], "model")
                self.assertEqual(parsed["model"], "gemini-4-neon")
                self.assertEqual(parsed["effort"], "high")
                self.assertEqual(parsed["reason"], "quota rebalance")


if __name__ == "__main__":
    unittest.main()
