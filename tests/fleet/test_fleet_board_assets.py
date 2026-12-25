#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic asset, syntax, CSP, XSS, and Node DOM tests for Fleet Board UI & Watchtower link."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARD_DIR = REPO_ROOT / "harness" / "fleet" / "assets" / "board"
GUI_ASSETS_DIR = REPO_ROOT / "harness" / "gui" / "assets"

_EXTERNAL_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_PERSONAL_PATH_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/")
_BANNED_HEX_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b",
    re.IGNORECASE,
)


def _sample_fleet_snapshot() -> dict:
    return {
        "unchanged": False,
        "delta": False,
        "etag": "abcdef0123456789abcdef0123456789",
        "fleets": [
            {"fleet_id": "flt-1", "title": "Wave 6 Fleet <script>alert(1)</script>", "status": "active"},
            {"fleet_id": "flt-0", "title": "Past Fleet", "status": "done"},
        ],
        "fleet": {
            "fleet_id": "flt-1",
            "title": "Wave 6 Fleet <script>alert(1)</script>",
            "coordinator_cid": "cid-coord-1",
            "status": "active",
        },
        "plan": {
            "goal": {"title": "Ship /fleet v2.2", "line": "Native board + Ring 3/4 orchestration"},
            "tasks": {
                "worker-gpu": "Build CUDA benchmark",
                "worker-cloud": "Audit <img src=x onerror=alert(2)>",
            },
            "threads": [
                {"id": "t-1", "title": "Core Pipeline", "goal": "Parallel execution", "tasks": ["worker-gpu", "worker-cloud"]},
            ],
        },
        "channels": [
            {"name": "main", "topic": "Primary board", "archived": 0},
            {"name": "ring3-gpu", "topic": "CUDA workers", "archived": 0},
        ],
        "nodes": [
            {"alias": "anchor-node", "role": "anchor", "ring": "ring1", "reachable": True, "gpu": "RX 6600 XT", "ram_used_mb": 16384, "ram_total_mb": 65536, "cpu_load": "1.10"},
            {"alias": "laptop-node", "role": "worker", "ring": "ring3", "reachable": True, "gpu": "RTX 3050 Mobile", "ram_used_mb": 8192, "ram_total_mb": 32768, "cpu_load": "0.85"},
            {"alias": "deck-node", "role": "worker", "ring": "ring3", "reachable": False, "error": "SSH timeout"},
        ],
        "quota": {"available": True, "decision": "soft_warn", "remaining_pct": 18.0, "recommended_effort": "medium"},
        "members": [
            {
                "name": "coordinator",
                "node_alias": "anchor-node",
                "host_label": "anchor-node",
                "role": "coordinator",
                "ring": "ring1",
                "transport": "local",
                "workspace_mode": "inherit",
                "state": "working",
                "local": 1,
                "conversation_id": "cid-coord-1",
                "activity": "Coordinating fleet",
                "steps": 12,
                "tokens_used": 45000,
            },
            {
                "name": "worker-gpu",
                "node_alias": "laptop-node",
                "host_label": "laptop-node",
                "role": "worker",
                "ring": "ring3",
                "transport": "headless_stream",
                "workspace_mode": "share",
                "workspace_path": "/srv/my repo/.worktrees/fleet-flt-1-worker-gpu",
                "state": "working",
                "local": 0,
                "activity": "Running suite",
                "steps": 9,
                "tokens_used": 28000,
            },
            {
                "name": "worker-cloud",
                "node_alias": "cloud-4b",
                "host_label": "cloud-4b",
                "role": "verifier",
                "ring": "ring4b",
                "transport": "cloud-4b",
                "workspace_mode": "branch",
                "state": "stalled",
                "local": 0,
                "activity": "Awaiting retry",
                "steps": 4,
                "tokens_used": 12000,
            },
        ],
        "messages": [
            {
                "seq": 1,
                "agent": "coordinator",
                "node_alias": "anchor-node",
                "channel": "main",
                "kind": "brief",
                "text": "@worker-gpu start build; see @all",
                "mentions": ["worker-gpu"],
                "all": True,
                "ts": 1798260000000,
            },
            {
                "seq": 2,
                "agent": "worker-gpu",
                "node_alias": "laptop-node",
                "channel": "ring3-gpu",
                "kind": "done",
                "text": "@coordinator [done] finished #1 <img src=x onerror=alert(9)>",
                "mentions": ["coordinator"],
                "ts": 1798260060000,
            },
        ],
        "harvests": [
            {
                "id": 1,
                "worker_name": "worker-gpu",
                "branch_name": "fleet/flt-1/worker-gpu",
                "status": "ready",
                "gate2_verdict": "PASS",
                "merge_command": "git merge --no-ff -S fleet/harvest/flt-1/worker-gpu",
            }
        ],
        "screenshots": [
            {"seq": 2, "agent": "worker-gpu", "url": "/api/frame?path=%2Ftmp%2Fok.png", "caption": "Aux Pane Dark"},
            {"seq": 2, "agent": "worker-gpu", "url": "javascript:alert(3)", "caption": "Blocked XSS URL"},
        ],
        "alerts": [
            {"id": "srv-1", "severity": "warn", "kind": "stall_post", "title": "Watchdog", "message": "Check #2", "seq": 2},
            {"kind": "stall", "severity": "warning", "member": "worker-cloud", "node_alias": "cloud-4b", "message": "Awaiting retry"},
        ],
    }


class TestFleetBoardAssets(unittest.TestCase):
    """Static budgets, CSP hygiene, manifest validation, and Node DOM execution for Fleet Board."""

    def test_asset_budgets_csp_and_plugin_manifest(self) -> None:
        pkg = importlib.resources.files("harness.fleet.assets.board")
        expected_files = ("index.html", "styles.css", "bridge.js", "app.js", "graph.js")
        total_board_bytes = 0
        texts: dict[str, str] = {}
        for name in expected_files:
            item = pkg.joinpath(name)
            self.assertTrue(item.is_file(), f"Missing board asset: {name}")
            raw = item.read_bytes()
            total_board_bytes += len(raw)
            texts[name] = raw.decode("utf-8")

        self.assertLess(total_board_bytes, 80 * 1024, f"Board sidecar assets exceeded 80 KiB: {total_board_bytes} B")

        # Strict CSP & zero inline script/style, zero CDN URLs, zero personal paths, zero innerHTML in JS
        index_html = texts["index.html"]
        self.assertIn("Content-Security-Policy", index_html)
        self.assertNotRegex(index_html, re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE))
        self.assertNotRegex(index_html, re.compile(r"<style\b", re.IGNORECASE))
        self.assertNotRegex(index_html, re.compile(r"\son[a-z]+\s*=", re.IGNORECASE))
        for name, content in texts.items():
            scrubbed = content.replace("http://www.w3.org/2000/svg", "")
            self.assertIsNone(_EXTERNAL_URL_RE.search(scrubbed), f"External URL found in {name}")
            self.assertIsNone(_PERSONAL_PATH_RE.search(content), f"Personal path found in {name}")
            self.assertIsNone(_BANNED_HEX_RE.search(content), f"Banned hex found in {name}")
            self.assertNotIn("transition: all", content.lower(), f"transition: all found in {name}")
        for js_name in ("bridge.js", "app.js", "graph.js"):
            self.assertNotIn("innerHTML", texts[js_name], f"innerHTML forbidden in {js_name}")

        # GUI bundle budget strictly <920 KiB + Watchtower Fleet Board launcher markers
        gui_bytes = sum(
            p.stat().st_size
            for p in GUI_ASSETS_DIR.iterdir()
            if p.is_file() and p.name.endswith((".html", ".js", ".css"))
        )
        self.assertLess(gui_bytes, 920 * 1024, f"harness/gui/assets exceeded 920 KiB: {gui_bytes} B")
        for gui_file in ("mcp_app_hud.html", "watchtower_shell.html", "watchtower_v2.js"):
            gtxt = (GUI_ASSETS_DIR / gui_file).read_text(encoding="utf-8")
            self.assertIn("sidecar://agyis-harness/fleet_board/", gtxt, f"Missing sidecar launcher URI in {gui_file}")
            self.assertIn("Open Fleet Board", gtxt, f"Missing launcher label in {gui_file}")

        # plugin.json local logo check
        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("logo"), "assets/logo.svg")
        self.assertTrue((REPO_ROOT / "assets" / "logo.svg").is_file())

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
            val = json.loads(proc.stdout)
            self.assertEqual(val.get("findings"), [])

    def test_node_syntax_check_on_all_js_assets(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for JS syntax validation")
        assert node_bin is not None
        for path in (
            BOARD_DIR / "bridge.js",
            BOARD_DIR / "app.js",
            BOARD_DIR / "graph.js",
            GUI_ASSETS_DIR / "watchtower_v2.js",
        ):
            res = subprocess.run([node_bin, "--check", str(path)], capture_output=True, text=True, timeout=5.0)
            self.assertEqual(res.returncode, 0, f"node --check failed on {path.name}: {res.stderr}")

    def test_node_dom_harness_xss_safety_polling_and_actions(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for DOM harness tests")
        assert node_bin is not None

        snap = _sample_fleet_snapshot()
        driver = (
            f"const SNAP = {json.dumps(snap)};\n"
            f"const BRIDGE_URL = {json.dumps((BOARD_DIR / 'bridge.js').resolve().as_uri())};\n"
            f"const APP_URL = {json.dumps((BOARD_DIR / 'app.js').resolve().as_uri())};\n"
            r"""
function mkClassList(init = "") {
  const s = new Set(String(init).split(/\s+/).filter(Boolean));
  return {
    add(...cs){ cs.forEach((c) => s.add(c)); },
    remove(...cs){ cs.forEach((c) => s.delete(c)); },
    contains(c){ return s.has(c); },
    toggle(c, f){ if (f === undefined) { s.has(c) ? s.delete(c) : s.add(c); } else if (f) s.add(c); else s.delete(c); },
  };
}
function mkNode(tag, id = "") {
  const attrs = {}, listeners = {}, styleProps = {};
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), id, textContent: "", value: "", checked: false,
    disabled: false, src: "", alt: "", selected: false, max: "0", scrollTop: 0, scrollHeight: 100, clientHeight: 100,
    dataset: {}, children: [],
    style: { position: "", opacity: "", setProperty(k, v){ styleProps[k] = v; }, _props: styleProps },
    classList: mkClassList(""),
    get className(){ return [...Array.from(this._cls || [])].join(" "); },
    set className(v){ const parts = String(v || "").split(/\s+/).filter(Boolean); this._cls = new Set(parts); this.classList = mkClassList(v); },
    get firstChild(){ return this.children[0] || null; },
    appendChild(c){ this.children.push(c); c.parentNode = this; return c; },
    removeChild(c){ const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
    setAttribute(k, v){ attrs[k] = String(v); },
    getAttribute(k){ return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    addEventListener(ev, fn){ (listeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn){ listeners[ev] = (listeners[ev] || []).filter((f) => f !== fn); },
    dispatch(ev, payload = {}){ for (const fn of (listeners[ev] || []).slice()) fn({ preventDefault(){}, target: node, ...payload }); },
    querySelector(sel){
      const m = sel.match(/^\[([^=]+)="([^"]+)"\]$/);
      if (!m) return null;
      const hit = walk(node).find((x) => x.getAttribute && x.getAttribute(m[1]) === m[2]);
      return hit || null;
    },
    scrollIntoView(){ node._scrolled = true; },
  };
  return node;
}
function walk(n, out = []) {
  out.push(n);
  for (const c of n.children || []) walk(c, out);
  return out;
}
function collectText(n) {
  return walk(n).map((x) => x.textContent || "").join(" ");
}

const byId = {};
const ids = [
  "loading","empty-state","board","fleet-select","live-pill","live-label","quota-pill","nodes-pill",
  "workspace-strip","workspace-label","workspace-clear","tab-badge-overview","tab-count-board","tab-count-members",
  "tab-overview","tab-board","tab-members","tab-graph","tab-raw",
  "ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots",
  "f-search","f-follow","channel-pills","feed","btn-jump-latest",
  "composer","composer-channel","composer-input","composer-send","composer-status",
  "m-summary","m-hide-killed","members-list",
  "fleet-graph","g-slider","g-step-start","g-step-back","g-play","g-step-fwd","g-live","g-expand-all","g-hide-killed","g-replay-label","g-caption",
  "raw-meta","raw-copy","raw-json","lightbox","lightbox-img","lightbox-caption","lightbox-seq","lightbox-close","toast",
  "qs-copy-slash","qs-copy-cli","empty-retry"
];
for (const id of ids) byId[id] = mkNode(id === "fleet-graph" ? "svg" : "div", id);
byId["board"].appendChild(byId["fleet-select"]);
byId["board"].appendChild(byId["tab-overview"]);
byId["board"].appendChild(byId["tab-board"]);
byId["board"].appendChild(byId["tab-members"]);
byId["board"].appendChild(byId["tab-graph"]);
byId["board"].appendChild(byId["tab-raw"]);
for (const cid of ["ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots"]) byId["tab-overview"].appendChild(byId[cid]);
for (const cid of ["channel-pills","feed","composer","composer-status"]) byId["tab-board"].appendChild(byId[cid]);
byId["tab-members"].appendChild(byId["members-list"]);
byId["tab-graph"].appendChild(byId["fleet-graph"]);
byId["tab-raw"].appendChild(byId["raw-json"]);
byId["f-follow"].checked = true;
const tabBtns = ["overview","board","members","graph","raw"].map((t) => {
  const b = mkNode("button", "tabbtn-" + t); b.setAttribute("data-tab", t); return b;
});

const hostPosts = [], winListeners = {}, docListeners = {}, copied = [];
const doc = {
  hidden: false,
  documentElement: mkNode("html", "root"),
  body: mkNode("body", "body"),
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => mkNode(tag),
  createElementNS: (_ns, tag) => mkNode(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t), children: [] }),
  querySelectorAll: (sel) => (sel === ".tab" ? tabBtns : []),
  addEventListener: (ev, fn) => { (docListeners[ev] ||= []).push(fn); },
  removeEventListener: () => {},
  execCommand: (cmd) => { if (cmd === "copy") { copied.push(doc.body.children.slice(-1)[0]?.value || ""); return true; } return false; },
};
const win = {
  location: { search: "?token=tok_xyz_99&conversationId=cid-coord-1" },
  parent: { postMessage(m){ hostPosts.push(m); } },
  navigator: { clipboard: { async writeText(t){ copied.push(t); } } },
  addEventListener: (ev, fn) => { (winListeners[ev] ||= []).push(fn); },
  removeEventListener: () => {},
};

const fetchCalls = [];
let nextResponse = { fleet: null, fleets: [], members: [], messages: [] };
async function mockFetch(url, init) {
  fetchCalls.push({ url, method: init?.method || "GET", headers: init?.headers || {}, body: init?.body ? JSON.parse(init.body) : null });
  return { ok: true, status: 200, async json(){ return nextResponse; } };
}

const { createFleetBridge } = await import(BRIDGE_URL);
const { createFleetBoardApp } = await import(APP_URL);

const bridge = createFleetBridge(win, doc, mockFetch);
if (bridge.getToken() !== "tok_xyz_99") throw new Error("Token mismatch");

// 1) Bridge host IPC: theme-change (incl. null cssVariables guard), workspace-change, toggleConversation, openExternal sanitization
winListeners.message.forEach((fn) => fn({ data: { type: "theme-change", payload: { cssVariables: null } } }));
winListeners.message.forEach((fn) => fn({ data: { type: "theme-change", payload: { cssVariables: { "--background": "#ffffff", "--primary": "#dc143c" } } } }));
if (doc.documentElement.dataset.theme !== "light") throw new Error("Expected light theme");
if (doc.documentElement.style._props["--primary"] !== "#dc143c") throw new Error("CSS var not applied");
if (bridge.openExternal("javascript:alert(1)") !== false) throw new Error("openExternal accepted javascript: URL");
if (bridge.openExternal("https://example.org/docs") !== true) throw new Error("openExternal rejected valid https URL");
bridge.toggleConversation("cid-coord-1");
if (!hostPosts.some((p) => p.type === "toggle-conversation" && p.payload.conversationId === "cid-coord-1")) {
  throw new Error("toggle-conversation not posted");
}

// 2) App empty onboarding state -> /fleet quickstart
const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });
await app.pollOnce();
if (byId["empty-state"].classList.contains("hidden")) throw new Error("Empty state should be visible");
if (!byId["board"].classList.contains("hidden")) throw new Error("Board should be hidden when empty");

// 3) Full multi-ring snapshot + XSS checks + adaptive polling intervals
nextResponse = SNAP;
await app.pollOnce();
if (byId["board"].classList.contains("hidden")) throw new Error("Board should be visible after snapshot");
if (app.nextPollDelayMs() !== 1500) throw new Error("Expected 1500ms active poll, got " + app.nextPollDelayMs());
doc.hidden = true;
if (app.nextPollDelayMs() !== 60000) throw new Error("Expected 60000ms hidden poll");
doc.hidden = false;

// Check Overview, Board, Members, Graph, Raw rendered safely without XSS elements
const ovText = collectText(byId["tab-overview"]);
for (const tok of ["Ship /fleet v2.2", "Core Pipeline", "worker-gpu", "Gate 2: PASS", "Quota Soft Warning", "Node Unreachable: deck-node", "Aux Pane Dark", "stall (worker-cloud):"]) {
  if (!ovText.includes(tok)) throw new Error("Missing Overview token: " + tok);
}
// Regression #1: server stall alert for worker-cloud must deduplicate against client-derived stall:worker-cloud
const stallRows = byId["ov-alerts"].children.filter((r) => collectText(r).includes("worker-cloud"));
if (stallRows.length !== 1) throw new Error("Duplicate stall alerts for worker-cloud: " + stallRows.length);
if (byId["tab-badge-overview"].textContent !== String(byId["ov-alerts"].children.length)) {
  throw new Error("Overview badge count mismatch with deduplicated alerts");
}
if (ovText.includes("Blocked XSS URL")) throw new Error("Unsafe javascript: screenshot URL was not filtered");
const allDomNodes = walk(byId["board"]);
if (allDomNodes.some((n) => n.tagName === "SCRIPT")) throw new Error("XSS injected <script> node");
const imgNodes = allDomNodes.filter((n) => n.tagName === "IMG");
if (imgNodes.some((img) => !String(img.src).startsWith("/api/"))) throw new Error("Unsafe IMG src rendered");

// Verify Board #seq jump & channel filtering & composer POST with X-Sidecar-Token
const seqBtn = walk(byId["feed"]).find((n) => n.getAttribute && n.getAttribute("data-seq-ref") === "1");
if (!seqBtn) throw new Error("Missing clickable #1 seq pill");
seqBtn.dispatch("click");
if (app.state.highlightSeq !== 1) throw new Error("#seq jump did not highlight seq 1");

byId["composer-input"].value = "@worker-gpu status?";
byId["composer-channel"].value = "ring3-gpu";
nextResponse = { unchanged: true };
byId["composer"].dispatch("submit");
await new Promise((r) => setTimeout(r, 10));
const postCall = fetchCalls.find((c) => c.url === "/api/board/post");
if (!postCall || postCall.headers["X-Sidecar-Token"] !== "tok_xyz_99" || postCall.body.channel !== "ring3-gpu") {
  throw new Error("Composer POST missing token or payload: " + JSON.stringify(postCall));
}

// Verify Gate 2 Land action POSTs /api/action with X-Sidecar-Token
const landBtn = walk(byId["ov-harvests"]).find((n) => n.getAttribute && n.getAttribute("data-action") === "land");
if (!landBtn) throw new Error("Missing Land / Gate 2 button");
landBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 10));
const actionCall = fetchCalls.find((c) => c.url === "/api/action" && c.body?.action === "land");
if (!actionCall || actionCall.headers["X-Sidecar-Token"] !== "tok_xyz_99") {
  throw new Error("Land action POST failed: " + JSON.stringify(actionCall));
}

// Verify Members local Open Thread + remote SSH copy (-t + single-quoted remote $SHELL) + machine grouping
const memText = collectText(byId["members-list"]);
for (const tok of ["anchor-node", "laptop-node", "RTX 3050 Mobile", "coordinator@anchor-node", "worker-gpu@laptop-node", "headless_stream", "cloud-4b"]) {
  if (!memText.includes(tok)) throw new Error("Missing Members token: " + tok);
}
const sshBtn = walk(byId["members-list"]).find((n) => n.tagName === "BUTTON" && n.textContent === "Copy SSH Attach");
if (!sshBtn) throw new Error("Missing Copy SSH Attach button");
copied.length = 0;
sshBtn.dispatch("click");
await new Promise((r) => setTimeout(r, 10));
const expectedSsh = "ssh -t laptop-node 'cd '\\''/srv/my repo/.worktrees/fleet-flt-1-worker-gpu'\\'' && exec \"$SHELL\" -l'";
if (copied[0] !== expectedSsh) throw new Error("Unexpected SSH attach cmd: " + JSON.stringify(copied[0]));

// Verify Delta append merges seq 3 cleanly (using board_db mentions_json {mentions, broadcast} schema)
app.applySnapshot({
  delta: true,
  etag: "etag-delta-3",
  messages: [{ seq: 3, agent: "coordinator", channel: "main", text: "@worker-cloud ping", mentions_json: JSON.stringify({ mentions: ["worker-cloud"], broadcast: false }) }],
});
if (app.state.snap.messages.length !== 3 || app.state.lastSeq !== 3) throw new Error("Delta merge failed");

// Verify Graph tab renders Rings 1/3/4 and directed @mention edges (including mentions_json schema)
app.switchTab("graph");
const svgNodes = walk(byId["fleet-graph"]);
const svgText = collectText(byId["fleet-graph"]);
for (const tok of ["Ring 1", "Ring 3", "Ring 4", "coordinator", "worker-gpu", "worker-cloud"]) {
  if (!svgText.includes(tok)) throw new Error("Missing Graph token: " + tok);
}
if (!svgNodes.some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-gpu")) {
  throw new Error("Missing directed @mention SVG edge coordinator->worker-gpu");
}
if (!svgNodes.some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-cloud")) {
  throw new Error("Missing directed @mention SVG edge from mentions_json.mentions: coordinator->worker-cloud");
}

// Verify idle poll interval when no member is working
app.applySnapshot({ ...SNAP, members: SNAP.members.map((m) => ({ ...m, state: "waiting" })) });
if (app.nextPollDelayMs() !== 5000) throw new Error("Expected 5000ms idle poll, got " + app.nextPollDelayMs());

app.destroy();
bridge.destroy();
console.log("FLEET_BOARD_DOM_OK");
"""
        )

        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "run_board_dom.mjs"
            script.write_text(driver, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=8.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("FLEET_BOARD_DOM_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
