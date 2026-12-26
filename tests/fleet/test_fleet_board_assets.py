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
_TYPE_MODULE_RE = re.compile(r'type\s*=\s*["\']module["\']', re.IGNORECASE)
_CSP_META_RE = re.compile(
    r"""<meta\s+http-equiv=(["'])Content-Security-Policy\1\s+content=(["'])(.*?)\2""",
    re.IGNORECASE,
)
_ESM_LINE_RE = re.compile(r"^\s*(?:import|export)\b", re.MULTILINE)
_ESM_INLINE_RE = re.compile(
    r"(?:^|[;\n])\s*(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?['\"]|export\s+(?:default\b|function\b|async\s+function\b|const\b|let\b|var\b|class\b|\{|\*))",
    re.MULTILINE,
)

_MOCK_DOM_FACTORY_JS = r"""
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
function createBoardDom(search = "?token=tok_xyz_99&conversationId=cid-coord-1") {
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
  byId["loading"].className = "loading";
  byId["empty-state"].className = "empty-state hidden";
  byId["board"].className = "board hidden";
  byId["lightbox"].className = "lightbox hidden";
  byId["toast"].className = "toast hidden";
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
    title: "Fleet Board",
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
    location: { search },
    parent: { postMessage(m){ hostPosts.push(m); } },
    navigator: { clipboard: { async writeText(t){ copied.push(t); } } },
    addEventListener: (ev, fn) => { (winListeners[ev] ||= []).push(fn); },
    removeEventListener: (ev, fn) => { winListeners[ev] = (winListeners[ev] || []).filter((f) => f !== fn); },
  };
  return { byId, tabBtns, hostPosts, winListeners, docListeners, copied, doc, win };
}
"""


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
                "text": "@worker-gpu start build; reply `@coordinator [done]` or `[stall]`; see @all",
                "is_done": False,
                "is_stall": False,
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
                "merge_command": "git merge --no-ff -S refs/remotes/fleet/flt-1/worker-gpu",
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

        # Swarm-board CSP, classic non-module scripts in order, zero inline script/style/CDN/personal paths/innerHTML
        index_html = texts["index.html"]
        csp_match = _CSP_META_RE.search(index_html)
        self.assertIsNotNone(csp_match, "Missing Content-Security-Policy meta tag in index.html")
        assert csp_match is not None
        self.assertEqual(csp_match.group(3), "frame-src 'none'; child-src 'none'")
        self.assertIsNone(_TYPE_MODULE_RE.search(index_html), 'index.html must not contain type="module"')

        head_end = index_html.lower().find("</head>")
        body_end = index_html.lower().find("</body>")
        self.assertGreater(head_end, 0)
        self.assertGreater(body_end, head_end)
        head_html = index_html[:head_end]
        body_html = index_html[head_end:body_end]
        self.assertIn('<link rel="stylesheet" href="/styles.css">', head_html)
        self.assertNotIn("<script", head_html.lower(), "Classic board scripts must load at bottom of <body>, not <head>")

        bridge_tag = '<script src="/bridge.js"></script>'
        graph_tag = '<script src="/graph.js"></script>'
        app_tag = '<script src="/app.js"></script>'
        idx_bridge = body_html.find(bridge_tag)
        idx_graph = body_html.find(graph_tag)
        idx_app = body_html.find(app_tag)
        self.assertGreater(idx_bridge, -1, f"Missing {bridge_tag} in <body>")
        self.assertGreater(idx_graph, idx_bridge, f"{graph_tag} must follow {bridge_tag}")
        self.assertGreater(idx_app, idx_graph, f"{app_tag} must follow {graph_tag}")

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
            self.assertIsNone(_ESM_LINE_RE.search(texts[js_name]), f"ES-module import/export forbidden in {js_name}")
            self.assertIsNone(_ESM_INLINE_RE.search(texts[js_name]), f"ES-module import/export syntax forbidden in {js_name}")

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

    def test_node_vm_classic_script_execution_and_cjs_dom_harness(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for DOM harness tests")
        assert node_bin is not None

        snap = _sample_fleet_snapshot()
        driver = (
            f"const fs = require('fs');\n"
            f"const vm = require('vm');\n"
            f"const SNAP = {json.dumps(snap)};\n"
            f"const BRIDGE_PATH = {json.dumps(str((BOARD_DIR / 'bridge.js').resolve()))};\n"
            f"const GRAPH_PATH = {json.dumps(str((BOARD_DIR / 'graph.js').resolve()))};\n"
            f"const APP_PATH = {json.dumps(str((BOARD_DIR / 'app.js').resolve()))};\n"
            + _MOCK_DOM_FACTORY_JS
            + r"""
async function runClassicBrowserVmScenario(responsePayload, label) {
  const { byId, tabBtns, hostPosts, winListeners, copied, doc, win } = createBoardDom("?token=tok_vm_1&conversationId=cid-coord-1");
  const fetchCalls = [], scheduledDelays = [];
  async function mockFetch(url, init) {
    fetchCalls.push({ url, method: init?.method || "GET", headers: init?.headers || {}, body: init?.body ? JSON.parse(init.body) : null });
    return { ok: true, status: 200, async json(){ return responsePayload; } };
  }
  const sandbox = {
    document: doc,
    location: win.location,
    parent: win.parent,
    navigator: win.navigator,
    addEventListener: win.addEventListener,
    removeEventListener: win.removeEventListener,
    fetch: mockFetch,
    URL,
    URLSearchParams,
    console,
    setTimeout: (_fn, ms) => { scheduledDelays.push(ms); return scheduledDelays.length; },
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
  };
  sandbox.window = sandbox;
  const ctx = vm.createContext(sandbox);

  const bridgeSrc = fs.readFileSync(BRIDGE_PATH, "utf8");
  const graphSrc = fs.readFileSync(GRAPH_PATH, "utf8");
  const appSrc = fs.readFileSync(APP_PATH, "utf8");

  // Execute classic scripts in exact index.html order (+ duplicate bridge/preload resilience)
  vm.runInContext(bridgeSrc, ctx, { filename: "preload.js" });
  const firstBridge = ctx.FleetBridge;
  if (!firstBridge || !ctx.sidecar || !ctx.FleetBoardBridge?.createFleetBridge || !ctx.FleetBoardBridge?.getFleetBridge) {
    throw new Error(`[${label}] bridge.js failed to expose FleetBoardBridge/FleetBridge/sidecar`);
  }
  vm.runInContext(bridgeSrc, ctx, { filename: "bridge.js" });
  if (ctx.FleetBridge !== firstBridge || (winListeners.message || []).length !== 1) {
    throw new Error(`[${label}] duplicate bridge.js load broke FleetBridge singleton or duplicated listeners`);
  }

  vm.runInContext(graphSrc, ctx, { filename: "graph.js" });
  if (!ctx.FleetBoardGraph?.computeTopologyModel || !ctx.FleetBoardGraph?.renderFleetGraph || !ctx.FleetBoardGraph?.createGraphController) {
    throw new Error(`[${label}] graph.js failed to expose FleetBoardGraph`);
  }

  vm.runInContext(appSrc, ctx, { filename: "app.js" });
  if (!ctx.FleetBoardApp?.createFleetBoardApp) {
    throw new Error(`[${label}] app.js failed to expose FleetBoardApp`);
  }

  // Drain async microtasks for auto-boot pollOnce()
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  if (!fetchCalls.length || !fetchCalls[0].url.startsWith("/api/fleet?") || fetchCalls[0].headers["X-Sidecar-Token"] !== "tok_vm_1") {
    throw new Error(`[${label}] classic auto-boot did not poll /api/fleet with token: ` + JSON.stringify(fetchCalls));
  }
  if (!byId["loading"].classList.contains("hidden")) {
    throw new Error(`[${label}] #loading was not cleared after classic script boot`);
  }
  return { byId, tabBtns, hostPosts, copied, doc, scheduledDelays, ctx };
}

(async () => {
  // === Part A: Classic browser script execution via vm.runInContext ===
  // 1) Active fleet boot: clears #loading, renders #board, hides #empty-state, updates tab title, renders Graph
  const activeVm = await runClassicBrowserVmScenario(SNAP, "vm-active");
  if (activeVm.byId["board"].classList.contains("hidden")) throw new Error("[vm-active] #board stayed hidden");
  if (!activeVm.byId["empty-state"].classList.contains("hidden")) throw new Error("[vm-active] #empty-state should be hidden");
  const expectedTitle = "Fleet · " + SNAP.fleet.title;
  if (!activeVm.hostPosts.some((p) => p.type === "set-tab-title" && p.payload?.title === expectedTitle)) {
    throw new Error("[vm-active] set-tab-title IPC not posted: " + JSON.stringify(activeVm.hostPosts));
  }
  if (activeVm.doc.title !== expectedTitle) throw new Error("[vm-active] document.title not updated: " + activeVm.doc.title);
  if (!activeVm.scheduledDelays.includes(1500)) throw new Error("[vm-active] expected 1500ms active poll schedule");
  const graphTabBtn = activeVm.tabBtns.find((b) => b.getAttribute("data-tab") === "graph");
  graphTabBtn.dispatch("click");
  if (!walk(activeVm.byId["fleet-graph"]).some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-gpu")) {
    throw new Error("[vm-active] graph tab failed to render SVG edge under classic scripts");
  }

  // 2) Empty fleet boot: clears #loading, renders #empty-state, keeps #board hidden
  const emptyVm = await runClassicBrowserVmScenario({ fleet: null, fleets: [], members: [], messages: [] }, "vm-empty");
  if (emptyVm.byId["empty-state"].classList.contains("hidden")) throw new Error("[vm-empty] #empty-state stayed hidden");
  if (!emptyVm.byId["board"].classList.contains("hidden")) throw new Error("[vm-empty] #board should stay hidden when empty");
  if (!emptyVm.scheduledDelays.includes(5000)) throw new Error("[vm-empty] expected 5000ms idle poll schedule");

  // === Part B: CommonJS require(...) DOM harness checks (XSS safety, polling, actions) ===
  // Require ./app.js first from the CJS temp dir to verify CommonJS fallback to require("./bridge.js") & require("./graph.js")
  const { createFleetBoardApp } = require("./app.js");
  const { createFleetBridge, getFleetBridge } = require("./bridge.js");
  const { computeTopologyModel, renderFleetGraph, createGraphController } = require("./graph.js");
  if (typeof createFleetBoardApp !== "function" || typeof createFleetBridge !== "function" || typeof getFleetBridge !== "function") {
    throw new Error("Missing CJS exports on bridge.js / app.js");
  }
  if (typeof computeTopologyModel !== "function" || typeof renderFleetGraph !== "function" || typeof createGraphController !== "function") {
    throw new Error("Missing CJS exports on graph.js");
  }
  if (!globalThis.FleetBoardBridge || !globalThis.FleetBoardGraph || !globalThis.FleetBoardApp) {
    throw new Error("Missing globalThis.FleetBoard* namespace exports");
  }

  const { byId, hostPosts, winListeners, copied, doc, win } = createBoardDom("?token=tok_xyz_99&conversationId=cid-coord-1");
  const fetchCalls = [];
  let nextResponse = { fleet: null, fleets: [], members: [], messages: [] };
  async function mockFetch(url, init) {
    fetchCalls.push({ url, method: init?.method || "GET", headers: init?.headers || {}, body: init?.body ? JSON.parse(init.body) : null });
    return { ok: true, status: 200, async json(){ return nextResponse; } };
  }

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
  if (!byId["loading"].classList.contains("hidden")) throw new Error("Loading should be hidden after empty poll");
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

  // Verify Board tag pills: kind:"brief" mentioning `@coordinator [done]`/`[stall]` (is_done:false) renders zero [done]/[stall] pills; genuine kind:"done" still renders [done]
  const cardPills = (seq) => {
    const card = byId["feed"].querySelector(`[data-seq="${seq}"]`);
    if (!card) throw new Error("Missing message card for seq " + seq);
    return walk(card).filter((n) => n.tagName === "SPAN" && n.classList.contains("pill")).map((n) => n.textContent);
  };
  const briefPills = cardPills(1);
  if (briefPills.includes("[done]") || briefPills.includes("[stall]")) {
    throw new Error("Brief message rendered false [done]/[stall] pill: " + JSON.stringify(briefPills));
  }
  const donePills = cardPills(2);
  if (!donePills.includes("[done]")) {
    throw new Error("Genuine done message missing [done] pill: " + JSON.stringify(donePills));
  }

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

  // Verify Gate 2 Land action POSTs /api/action with X-Sidecar-Token + GPG merge copy uses refs/remotes/fleet/...
  const landBtn = walk(byId["ov-harvests"]).find((n) => n.getAttribute && n.getAttribute("data-action") === "land");
  if (!landBtn) throw new Error("Missing Land / Gate 2 button");
  landBtn.dispatch("click");
  await new Promise((r) => setTimeout(r, 10));
  const actionCall = fetchCalls.find((c) => c.url === "/api/action" && c.body?.action === "land");
  if (!actionCall || actionCall.headers["X-Sidecar-Token"] !== "tok_xyz_99") {
    throw new Error("Land action POST failed: " + JSON.stringify(actionCall));
  }
  const mergeCopyBtn = walk(byId["ov-harvests"]).find((n) => n.tagName === "BUTTON" && n.textContent === "Copy GPG Merge");
  if (!mergeCopyBtn) throw new Error("Missing Copy GPG Merge button");
  copied.length = 0;
  mergeCopyBtn.dispatch("click");
  await new Promise((r) => setTimeout(r, 10));
  if (copied[0] !== "git merge --no-ff -S refs/remotes/fleet/flt-1/worker-gpu") {
    throw new Error("Unexpected GPG merge cmd: " + JSON.stringify(copied[0]));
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
  // Also verify kind:"brief" without boolean flags and kind:"post" with code-span `[done]` + is_done:false suppress false pills
  app.applySnapshot({
    delta: true,
    etag: "etag-delta-3",
    messages: [
      { seq: 3, agent: "coordinator", channel: "main", text: "@worker-cloud ping", mentions_json: JSON.stringify({ mentions: ["worker-cloud"], broadcast: false }) },
      { seq: 4, agent: "coordinator", channel: "main", kind: "brief", text: "@worker-cloud reply `@coordinator [done]` or `[stall]`" },
      { seq: 5, agent: "worker-gpu", channel: "main", kind: "post", is_done: false, is_stall: false, text: "Documented `[done]` and `[stall]` markers" },
      { seq: 6, agent: "worker-gpu", channel: "main", kind: "post", is_done: true, is_stall: false, text: "@coordinator [done] ready" },
    ],
  });
  if (app.state.snap.messages.length !== 6 || app.state.lastSeq !== 6) throw new Error("Delta merge failed");
  for (const seq of [4, 5]) {
    const pills = cardPills(seq);
    if (pills.includes("[done]") || pills.includes("[stall]")) {
      throw new Error(`False [done]/[stall] pill on seq ${seq}: ` + JSON.stringify(pills));
    }
  }
  if (!cardPills(6).includes("[done]")) {
    throw new Error("Missing [done] pill on seq 6 with is_done:true: " + JSON.stringify(cardPills(6)));
  }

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

  // Regression Polish 2.1: Overview plan.json object normalization (goal.summary/description/string, object tasks, object th.goal)
  app.applySnapshot({
    ...SNAP,
    etag: "etag-plan-obj-1",
    plan: {
      goal: { title: "3-Node Smoke", summary: "Verify 3 nodes" },
      tasks: {
        "deck-check": { title: "Check PATH", node: "steamdeck", status: "done" },
        "gpu-probe": { description: "Probe GPU", node: "laptop" },
        "worker-gpu": {},
      },
      threads: [
        {
          id: "t-smoke",
          title: "Node Probes",
          goal: { summary: "Cross-node verification" },
          tasks: ["deck-check", "gpu-probe", "worker-gpu"],
        },
        {
          id: "t-empty-goal",
          title: "Fallback Thread",
          goal: {},
          tasks: [],
        },
      ],
    },
  });
  const ovGoalText = collectText(byId["ov-goal"]);
  if (!ovGoalText.includes("3-Node Smoke") || !ovGoalText.includes("Verify 3 nodes")) {
    throw new Error("Expected #ov-goal to render goal.title and goal.summary, got: " + ovGoalText);
  }
  if (ovGoalText.includes("No plan.json goal recorded yet") || ovGoalText.includes("[object Object]")) {
    throw new Error("Unexpected fallback or [object Object] in #ov-goal: " + ovGoalText);
  }
  const taskDescs = walk(byId["ov-threads"])
    .filter((n) => n.classList && n.classList.contains("task-desc"))
    .map((n) => n.textContent);
  if (!taskDescs.includes("Check PATH · @steamdeck · [done]")) {
    throw new Error("Expected normalized .task-desc for deck-check, got: " + JSON.stringify(taskDescs));
  }
  if (!taskDescs.includes("Probe GPU · @laptop")) {
    throw new Error("Expected normalized .task-desc for gpu-probe, got: " + JSON.stringify(taskDescs));
  }
  if (!taskDescs.includes("Running suite")) {
    throw new Error("Expected empty task object to fall back to member activity, got: " + JSON.stringify(taskDescs));
  }
  const ovThreadsText = collectText(byId["ov-threads"]);
  if (!ovThreadsText.includes("Cross-node verification")) {
    throw new Error("Expected normalized object th.goal in #ov-threads, got: " + ovThreadsText);
  }
  if (ovThreadsText.includes("[object Object]") || collectText(byId["tab-overview"]).includes("[object Object]")) {
    throw new Error("Rendered [object Object] in Overview: " + collectText(byId["tab-overview"]));
  }

  // Also verify string plan.goal and goal.description fallbacks
  app.applySnapshot({ ...SNAP, etag: "etag-plan-str-2", plan: { goal: "Direct string fleet goal", tasks: {}, threads: [] } });
  const strGoalText = collectText(byId["ov-goal"]);
  if (!strGoalText.includes("Direct string fleet goal") || strGoalText.includes("No plan.json goal recorded yet")) {
    throw new Error("Expected string plan.goal to render in #ov-goal, got: " + strGoalText);
  }
  app.applySnapshot({ ...SNAP, etag: "etag-plan-desc-3", plan: { goal: { description: "Goal description fallback" }, tasks: {}, threads: [] } });
  const descGoalText = collectText(byId["ov-goal"]);
  if (!descGoalText.includes("Goal description fallback")) {
    throw new Error("Expected goal.description to render in #ov-goal, got: " + descGoalText);
  }

  // Regression Wave 8A: Members tab host header resolves anchor telemetry via resolved_node and m.hw fallback
  app.applySnapshot({
    ...SNAP,
    etag: "etag-anchor-hw-1",
    nodes: [
      { alias: "laptop", is_local: true, role: "anchor", reachable: true, gpu: "AMD Radeon 780M", ram_used_mb: 10240, ram_total_mb: 32768, cpu_load: "0.42" },
    ],
    members: [
      {
        name: "coordinator",
        node_alias: "anchor",
        host_label: "anchor",
        resolved_node: "laptop",
        hw: { gpu: "AMD Radeon 780M", ram_used_mb: 10240, ram_total_mb: 32768, cpu_load: "0.42", reachable: true },
        role: "coordinator",
        ring: "ring1",
        transport: "local",
        state: "working",
        local: 1,
        conversation_id: "cid-coord-1",
      },
      {
        name: "worker-unprobed",
        node_alias: "missing-box",
        host_label: "missing-box",
        hw: null,
        role: "worker",
        ring: "ring3",
        transport: "headless_stream",
        state: "working",
        local: 0,
      },
    ],
  });
  const hostGroups = walk(byId["members-list"]).filter((n) => n.classList && n.classList.contains("host-group"));
  const anchorGroup = hostGroups.find((g) => collectText(g).includes("coordinator@anchor"));
  if (!anchorGroup) throw new Error("Missing anchor host group in #members-list");
  const anchorHwEl = walk(anchorGroup).find((n) => n.classList && n.classList.contains("host-hw"));
  const anchorHwText = anchorHwEl ? anchorHwEl.textContent : "";
  if (anchorHwText.includes("telemetry pending") || !anchorHwText.includes("AMD Radeon 780M") || !anchorHwText.includes("10.0/32G") || !anchorHwText.includes("load 0.42")) {
    throw new Error("Anchor host header failed resolved_node/hw fallback: " + JSON.stringify(anchorHwText));
  }
  const missingGroup = hostGroups.find((g) => collectText(g).includes("worker-unprobed@missing-box"));
  const missingHwEl = missingGroup ? walk(missingGroup).find((n) => n.classList && n.classList.contains("host-hw")) : null;
  if (!missingHwEl || missingHwEl.textContent !== "telemetry pending") {
    throw new Error("Expected unprobed host to retain telemetry pending, got: " + JSON.stringify(missingHwEl?.textContent));
  }
  // Direct m.hw fallback even when nodes[] lacks the resolved alias
  app.applySnapshot({
    ...SNAP,
    etag: "etag-anchor-hw-2",
    nodes: [],
    members: [
      {
        name: "coordinator",
        node_alias: "anchor",
        host_label: "anchor",
        resolved_node: "laptop",
        hw: { gpu: "RTX 4090", ram_used_mb: 16384, ram_total_mb: 65536, cpu_load: "0.42", reachable: true },
        role: "coordinator",
        ring: "ring1",
        transport: "local",
        state: "working",
        local: 1,
      },
    ],
  });
  const directHwEl = walk(byId["members-list"]).find((n) => n.classList && n.classList.contains("host-hw"));
  const directHwText = directHwEl ? directHwEl.textContent : "";
  if (directHwText.includes("telemetry pending") || !directHwText.includes("RTX 4090") || !directHwText.includes("16.0/64G") || !directHwText.includes("load 0.42")) {
    throw new Error("Anchor host header failed direct m.hw fallback: " + JSON.stringify(directHwText));
  }

  app.destroy();
  bridge.destroy();
  console.log("FLEET_BOARD_DOM_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "package.json").write_text('{"type":"commonjs"}\n', encoding="utf-8")
            for js_name in ("bridge.js", "graph.js", "app.js"):
                shutil.copy2(BOARD_DIR / js_name, td_path / js_name)
            script = td_path / "run_board_dom.cjs"
            script.write_text(driver, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=8.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("FLEET_BOARD_DOM_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
