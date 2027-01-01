# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic Wave 13 QA regression tests for Watchtower v2 visual/UX and Fleet HTTP link fixes."""

from __future__ import annotations

import http.client
import importlib.resources
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import unittest

import pytest

from harness.fleet.board_server import FleetBoardServer
from harness.gui.server import TrajectoryServer
from harness.watchtower.fleet_cloud import collect_watchtower_fleet_cloud, load_live_board_http_url
from tests.helpers.env import isolated_feature_env
from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration

_MOCK_DOM_JS = json.dumps(str(Path(__file__).resolve().parents[1] / "fixtures" / "mock_dom.js"))


def _read_gui_asset(name: str) -> str:
    return importlib.resources.files("harness.gui.assets").joinpath(name).read_text(encoding="utf-8")


def _hex_lum(hex_color: str) -> float:
    raw = hex_color.lstrip("#")
    r, g, b = (int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    lin = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _hex_lum(fg), _hex_lum(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _mix_srgb(fg: str, bg: str, pct: float) -> str:
    f, b = fg.lstrip("#"), bg.lstrip("#")
    rgb = [round(int(f[i : i + 2], 16) * pct + int(b[i : i + 2], 16) * (1.0 - pct)) for i in (0, 2, 4)]
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _extract_css_block(css_text: str, selector: str) -> str:
    m = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", css_text, re.DOTALL)
    assert m is not None, f"CSS block not found for selector: {selector}"
    return m.group(1)


class TestWatchtowerV2QaFixes(unittest.TestCase):
    """Contract, DOM runtime, and live HTTP server tests for Wave 13 Watchtower QA fixes."""

    def test_css_and_shell_qa_contracts_and_wcag_aa_amber(self) -> None:
        css = _read_gui_asset("watchtower_v2.css")
        shell = _read_gui_asset("watchtower_shell.html")
        js = _read_gui_asset("watchtower_v2.js")
        mcp_html = _read_gui_asset("mcp_app_hud.html")

        # Strict safety & budget invariants
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("outerHTML", js)
        self.assertNotIn("2.1.0", shell)
        self.assertNotIn("2.1.0", js)
        self.assertIn("sidecar://agyis-harness/fleet_board/", shell)
        self.assertIn("sidecar://agyis-harness/fleet_board/", js)
        self.assertIn("Open Fleet Board", shell)
        self.assertIn("Open Fleet Board", js)

        assets_dir = importlib.resources.files("harness.gui.assets")
        total_bytes = sum(
            item.read_bytes().__len__()
            for item in assets_dir.iterdir()
            if item.is_file() and item.name.endswith((".html", ".js", ".css"))
        )
        self.assertLess(total_bytes, 920 * 1024, f"GUI bundle exceeded 920 KiB: {total_bytes} B")

        # P0 #1: Non-empty Ring 3 CPU/RAM/DSK micro-bars on single nowrap line (Watchtower + MCP HUD parity)
        for label, src in (("watchtower_v2.css", css), ("mcp_app_hud.html", mcp_html)):
            hw_bars = _extract_css_block(src, ".wt-hw-bars")
            hw_track = _extract_css_block(src, ".wt-hw-track")
            hw_fill = _extract_css_block(src, ".wt-hw-fill")
            self.assertIn("flex-wrap: nowrap", hw_bars, label)
            self.assertIn("display: inline-block", hw_track, label)
            self.assertIn("display: block", hw_fill, label)
            self.assertIn("width: 100%", hw_fill, label)
            self.assertIn("height: 100%", hw_fill, label)
            self.assertIn("transform-origin: left center", hw_fill, label)

        # P0 #2: MACRO banner wrap + 2-line clamp + overflow-wrap (no 680px collision or mid-word 1-line cut)
        for label, src in (("watchtower_v2.css", css), ("mcp_app_hud.html", mcp_html)):
            banner = _extract_css_block(src, ".wt-macro-banner")
            left = _extract_css_block(src, ".wt-macro-left")
            verdict = _extract_css_block(src, ".wt-macro-verdict")
            self.assertIn("flex-wrap: wrap", banner, label)
            self.assertIn("flex-wrap: wrap", left, label)
            self.assertIn("min-width: 0", verdict, label)
            self.assertIn("overflow-wrap: anywhere", verdict, label)
            self.assertIn("-webkit-line-clamp: 2", verdict, label)
            self.assertNotIn("white-space: nowrap", verdict, label)
        self.assertIn("flex: 1 1 240px", _extract_css_block(css, ".wt-macro-verdict"))

        # P1 #3: Footer theme label hook + Light-theme WCAG AA (>=4.5:1) amber contrast
        self.assertIn('id="wt-theme-label"', shell)
        self.assertIn("Clinical Lightbox", js)
        self.assertIn("Radiograph Obsidian", js)

        light_wt = _extract_css_block(css, ':root[data-theme="light"]')
        m_wt_warn = re.search(r"--wt-warn:\s*(#[0-9a-fA-F]{6})", light_wt)
        self.assertIsNotNone(m_wt_warn)
        assert m_wt_warn is not None
        wt_warn_hex = m_wt_warn.group(1)
        self.assertGreaterEqual(_contrast_ratio(wt_warn_hex, "#ffffff"), 4.5)
        self.assertGreaterEqual(_contrast_ratio(wt_warn_hex, "#e6f3f1"), 4.5)
        self.assertGreaterEqual(_contrast_ratio(wt_warn_hex, _mix_srgb(wt_warn_hex, "#ffffff", 0.11)), 4.5)

        light_mcp = _extract_css_block(mcp_html, ':root[data-theme="light"]')
        m_mcp_warn = re.search(r"--accent-amber:\s*(#[0-9a-fA-F]{6})", light_mcp)
        self.assertIsNotNone(m_mcp_warn)
        assert m_mcp_warn is not None
        self.assertGreaterEqual(_contrast_ratio(m_mcp_warn.group(1), "#e6f3f1"), 4.5)

        # P1/P2 #4: Nowrap status/node pills, capped GPU cell, responsive sub-swarm grid, sticky chrome, zero tab lag
        self.assertIn("white-space: nowrap", _extract_css_block(css, ".wt-pill"))
        self.assertIn("white-space: nowrap", _extract_css_block(css, ".wt-node-name"))
        gpu_blk = _extract_css_block(css, ".wt-gpu-cell")
        for tok in ("max-width: 240px", "overflow: hidden", "text-overflow: ellipsis", "white-space: nowrap"):
            self.assertIn(tok, gpu_blk)

        grid_blk = _extract_css_block(css, ".wt-subswarm-grid")
        self.assertIn("repeat(auto-fit, minmax(250px, 1fr))", grid_blk)
        self.assertIn("repeat(auto-fit, minmax(310px, 1fr))", css)

        hdr_blk = _extract_css_block(css, ".wt-header")
        tabs_blk = _extract_css_block(css, ".wt-tabs")
        tab_blk = _extract_css_block(css, ".wt-tab")
        self.assertIn("position: sticky", hdr_blk)
        self.assertIn("top: 0", hdr_blk)
        self.assertIn("background: var(--wt-surface)", hdr_blk)
        self.assertIn("position: sticky", tabs_blk)
        self.assertIn("z-index: 20", tabs_blk)
        self.assertIn("background: var(--wt-surface)", tabs_blk)
        self.assertIn("transition: none", tab_blk)
        self.assertIn("transition: none", _extract_css_block(mcp_html, ".tab-btn"))

    def test_node_dom_theme_footer_table_cells_and_standalone_board_http_url(self) -> None:
        node_bin = require_node()

        wt_js = _read_gui_asset("watchtower_v2.js")
        driver = (
            f"const __mockDom = require({_MOCK_DOM_JS});\n"
            "const __timers = __mockDom.createFakeTimers();\n"
            "const __flushAsync = async () => { __timers.flushTimers(); await __timers.flushMicrotasks(10); };\n"
            "const WT_JS = "
        ) + json.dumps(wt_js) + r""";
const vm = require("vm");

function runScenario(protocol, boardHttpUrl) {
  const elements = {}, listeners = {}, copied = [], cssVars = {};
  function mkClassList() {
    const s = new Set();
    return {
      add(c){ if (c) s.add(c); },
      remove(c){ s.delete(c); },
      toggle(c, f){ if (f === undefined) { s.has(c) ? s.delete(c) : s.add(c); } else if (f) s.add(c); else s.delete(c); },
      contains(c){ return s.has(c); },
    };
  }
  function mkNode(tag, id = "") {
    const attrs = {};
    const node = {
      nodeType: 1, tagName: String(tag || "div").toUpperCase(), id, textContent: "",
      className: "", value: "", checked: false, href: "", target: "", rel: "", title: "",
      dataset: {}, children: [],
      style: { setProperty(k, v){ cssVars[k] = v; }, getPropertyValue(k){ return cssVars[k] || ""; } },
      classList: mkClassList(),
      get firstChild(){ return this.children[0] || null; },
      appendChild(c){ this.children.push(c); return c; },
      removeChild(c){ const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
      setAttribute(k, v){ attrs[k] = String(v); if (k === "id") { node.id = String(v); elements[node.id] = node; } },
      getAttribute(k){ return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
      removeAttribute(k){ delete attrs[k]; },
      getBoundingClientRect(){ return { height: id === "hdr" ? 45.8 : 20 }; },
      addEventListener(ev, fn){ (listeners[(id || node.tagName) + ":" + ev] ||= []).push(fn); },
      dispatch(ev){ for (const fn of (listeners[(id || node.tagName) + ":" + ev] || [])) fn({ preventDefault(){} }); },
    };
    if (id) elements[id] = node;
    return node;
  }
  const hdrEl = mkNode("header", "hdr");
  const rootEl = mkNode("html", "root");
  const fleetTab = mkNode("button", "tab-fleet");
  fleetTab.setAttribute("data-tab", "fleet");
  const fcTab = mkNode("button", "tab-fleet_cloud");
  fcTab.setAttribute("data-tab", "fleet_cloud");
  const themeBtn = mkNode("button", "wt-theme-toggle");
  const themeLbl = mkNode("span", "wt-theme-label");
  themeLbl.textContent = "Radiograph Obsidian";
  const headerLink = mkNode("a", "wt-fleet-board-link");
  headerLink.href = "sidecar://agyis-harness/fleet_board/";

  const statePayload = {
    schema_version: "watchtower.v2",
    counts: { p0: 0, p1: 1, p2: 0, retired: 0, priority: 1 },
    items: [],
    fleet_cloud: {
      configured: true,
      board_http_url: boardHttpUrl,
      board_summary: { available: true, active_fleets: 1, total_fleets: 1, working_members: 2, total_members: 3 },
      sub_swarms: {
        available: true, active_subswarms: 2, total_subswarms: 6, active_subworkers: 4,
        swarms: [1, 2, 3, 4, 5, 6].map((i) => ({ swarm_id: "sw-" + i, surface: "desktop", title: "Swarm " + i, active_count: i <= 2 ? 1 : 0, total_count: 2, head: i * 10 })),
      },
      summary: { total_nodes: 1, reachable_nodes: 1 },
      nodes: [{
        alias: "steamdeck", role: "handheld", reachable: true, latency_ms: 329.4,
        cpu_cores: 8, cpu_load: "2.40", ram_used_mb: 8192, ram_total_mb: 16384,
        gpu: "AMD Custom GPU 0405 VanGogh Integrated Graphics Controller Extra Long Name",
        disk_root: "120G/512G (23%)", remote_control_daemon: "active", active_ls_count: 1, git_repos: [],
      }],
      jobs: [], ring4a: { available: false, sessions: [] }, quota: { available: true, decision: "allow", remaining_pct: 82.0 },
      cache_ttl: {}, anchor_ledger: { gate2_passed: 0, gate2_failed: 0, pending_harvest: 0 },
    },
  };

  let lastObserver = null;
  class MockMutationObserver {
    constructor(cb){ this.cb = cb; this.observeTarget = null; this.observeOpts = null; lastObserver = this; }
    observe(target, opts){ this.observeTarget = target; this.observeOpts = opts; }
  }
  const sandbox = {
    console,
    setTimeout: __timers.setTimeout, clearTimeout: __timers.clearTimeout,
    setInterval: () => 1, clearInterval: () => {},
    MutationObserver: MockMutationObserver,
    navigator: { clipboard: { writeText(t){ copied.push(t); return Promise.resolve(); } } },
    document: {
      documentElement: rootEl,
      body: mkNode("body", "body"),
      getElementById(id){ return elements[id] || (elements[id] = mkNode("div", id)); },
      createElement(tag){ return mkNode(tag); },
      querySelector(sel){ return sel === ".wt-header" ? hdrEl : null; },
      querySelectorAll(sel){ return sel === ".wt-tab" ? [fleetTab, fcTab] : []; },
    },
    fetch: async (url) => ({
      ok: true, status: 200,
      async json() {
        const u = String(url);
        if (u.includes("/api/watchtower/summary")) return { version: "2.2.0", fleet_board_summary: { active_fleets: 1, active_subswarms: 2, reachable_nodes: 1, total_nodes: 1, board_http_url: boardHttpUrl } };
        if (u.includes("/api/watchtower/fleet")) return { dag: { available: false, nodes: [] }, subagents: [], board_http_url: boardHttpUrl };
        if (u.includes("/api/v2/watchtower/state")) return statePayload;
        return {};
      },
    }),
  };
  sandbox.window = {
    location: { protocol, port: "40624", search: "?tab=fleet_cloud", hash: "" },
    addEventListener(){},
  };
  vm.runInNewContext(WT_JS, sandbox, { filename: "watchtower_v2.js" });
  return { elements, listeners, copied, cssVars, rootEl, themeBtn, themeLbl, headerLink, getObserver: () => lastObserver };
}

function walk(n, out = []) { out.push(n); for (const c of n.children || []) walk(c, out); return out; }

(async () => {
  // 1) Standalone HTTP browser with live loopback board_http_url
  const s1 = runScenario("http:", "http://127.0.0.1:41234/");
  await __flushAsync();

  if (s1.cssVars["--wt-header-h"] !== "45px") throw new Error("Expected --wt-header-h=45px, got: " + s1.cssVars["--wt-header-h"]);
  if (s1.themeLbl.textContent !== "Radiograph Obsidian") throw new Error("Initial dark footer label mismatch");
  s1.themeBtn.dispatch("click");
  if (s1.rootEl.dataset.theme !== "light" || s1.themeLbl.textContent !== "Clinical Lightbox" || s1.themeBtn.textContent !== "Dark") {
    throw new Error("Light theme toggle failed: " + JSON.stringify({ theme: s1.rootEl.dataset.theme, lbl: s1.themeLbl.textContent, btn: s1.themeBtn.textContent }));
  }
  s1.themeBtn.dispatch("click");
  if (s1.rootEl.dataset.theme !== "dark" || s1.themeLbl.textContent !== "Radiograph Obsidian" || s1.themeBtn.textContent !== "Light") {
    throw new Error("Dark theme restore failed");
  }
  // External attribute mutation observer also syncs footer label and watches expected attributes
  const obs = s1.getObserver();
  if (!obs || obs.observeTarget !== s1.rootEl || !obs.observeOpts || obs.observeOpts.attributes !== true) {
    throw new Error("MutationObserver must observe documentElement with attributes: true, got: " + JSON.stringify(obs && obs.observeOpts));
  }
  const attrFilter = Array.isArray(obs.observeOpts.attributeFilter) ? obs.observeOpts.attributeFilter : [];
  if (!attrFilter.includes("data-theme") || !attrFilter.includes("data-agyis-palette")) {
    throw new Error("MutationObserver attributeFilter missing data-theme/data-agyis-palette: " + JSON.stringify(attrFilter));
  }
  s1.rootEl.dataset.theme = "light";
  obs.cb();
  if (s1.themeLbl.textContent !== "Clinical Lightbox") throw new Error("MutationObserver did not sync Clinical Lightbox");

  // Header & Hive card links point to live loopback HTTP URL with _blank + noopener; Copy URI still copies sidecar://
  const cardLink = walk(s1.elements["panel-fleet-cloud"]).find((n) => n.id === "wt-fc-board-link");
  for (const [name, lnk] of [["header", s1.headerLink], ["card", cardLink]]) {
    if (!lnk || lnk.href !== "http://127.0.0.1:41234/" || lnk.target !== "_blank" || !String(lnk.rel).includes("noopener")) {
      throw new Error(`Standalone browser ${name} link mismatch: ${JSON.stringify(lnk && { href: lnk.href, target: lnk.target, rel: lnk.rel })}`);
    }
  }
  const copyBtn = walk(s1.elements["panel-fleet-cloud"]).find((n) => n.getAttribute && n.getAttribute("data-testid") === "wt-copy-cmd");
  if (!copyBtn || copyBtn.getAttribute("data-copy-cmd") !== "sidecar://agyis-harness/fleet_board/") {
    throw new Error("Copy URI button lost primary sidecar:// URI");
  }

  // Ring 3 table nowrap node + status pill + capped GPU cell with full title + 3 HW micro-bars + 6 sub-swarms
  const fcNodes = walk(s1.elements["panel-fleet-cloud"]);
  const nodeCell = fcNodes.find((n) => String(n.className).includes("wt-node-name"));
  if (!nodeCell || nodeCell.textContent !== "steamdeck (handheld)") throw new Error("Missing .wt-node-name cell");
  const gpuCell = fcNodes.find((n) => String(n.className).includes("wt-gpu-cell"));
  if (!gpuCell || !gpuCell.title.includes("AMD Custom GPU 0405 VanGogh Integrated Graphics Controller Extra Long Name")) {
    throw new Error("Missing .wt-gpu-cell title with full GPU string");
  }
  const hwFills = fcNodes.filter((n) => String(n.className).includes("wt-hw-fill"));
  if (hwFills.length !== 3) throw new Error("Expected 3 HW micro-bars (CPU/RAM/DSK), got " + hwFills.length);
  const swarmChips = fcNodes.filter((n) => String(n.className).includes("wt-subswarm-chip"));
  if (swarmChips.length !== 6) throw new Error("Expected 6 sub-swarm cards, got " + swarmChips.length);

  // 2) Non-loopback evil URL is rejected & reverts to sidecar://
  const s2 = runScenario("http:", "https://evil.example/");
  await __flushAsync();
  if (s2.headerLink.href !== "sidecar://agyis-harness/fleet_board/" || s2.headerLink.target) {
    throw new Error("Non-loopback board_http_url was not rejected: " + s2.headerLink.href);
  }

  // 3) Desktop/MCP non-HTTP protocol keeps sidecar:// even when board_http_url is live
  const s3 = runScenario("vscode-webview:", "http://127.0.0.1:41234/");
  await __flushAsync();
  if (s3.headerLink.href !== "sidecar://agyis-harness/fleet_board/") {
    throw new Error("Non-HTTP protocol overwrote sidecar:// URI: " + s3.headerLink.href);
  }

  console.log("WT_V2_QA_DOM_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            [node_bin, "-"],
            input=driver,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5.0,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("WT_V2_QA_DOM_OK", proc.stdout)

    def test_live_broker_http_url_exposed_safely_on_watchtower_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            ws.mkdir()
            state_dir.mkdir()
            brain_dir.mkdir()
            fleet_dir = root / ".local" / "share" / "agyis" / "fleet"
            broker_file = fleet_dir / "broker.json"
            board_db = fleet_dir / "board.db"
            token_file = fleet_dir / "broker_tokens.json"

            board_srv = FleetBoardServer(
                port=0,
                db_path=board_db,
                brain_root=brain_dir,
                broker_file=broker_file,
                token_file=token_file,
                operator_token="secret_op_token_never_leak",
            )
            board_srv.start()
            expected_url = f"http://127.0.0.1:{board_srv.port}/"
            try:
                self.assertEqual(
                    load_live_board_http_url(home_dir=root, home_dir_is_explicit=True),
                    expected_url,
                )
                fc = collect_watchtower_fleet_cloud(
                    watchtower_state_dir=state_dir,
                    now_ts=time.time(),
                    home_dir=root,
                    state_dir_is_explicit=True,
                    home_dir_is_explicit=True,
                )
                self.assertEqual(fc["board_http_url"], expected_url)
                self.assertNotIn("secret_op_token_never_leak", json.dumps(fc))

                with isolated_feature_env(
                    root / "cfg",
                    {"AGYIS_HARNESS_STATE_DIR": str(state_dir), "AGYIS_FLEET_BROKER_FILE": str(broker_file)},
                ):
                    wt_srv = TrajectoryServer(
                        ("127.0.0.1", 0), brain_dir=brain_dir, workspace_root=ws, state_dir=state_dir,
                    )
                    wt_port = wt_srv.server_port
                    t = threading.Thread(target=wt_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                    t.start()
                    try:
                        for route, extractor in (
                            ("/api/watchtower/fleet", lambda d: d.get("board_http_url")),
                            ("/api/watchtower/summary", lambda d: (d.get("fleet_board_summary") or {}).get("board_http_url")),
                        ):
                            conn = http.client.HTTPConnection("127.0.0.1", wt_port, timeout=3.0)
                            try:
                                conn.request("GET", route)
                                resp = conn.getresponse()
                                raw = resp.read().decode("utf-8")
                            finally:
                                conn.close()
                            self.assertEqual(resp.status, 200)
                            self.assertNotIn("secret_op_token_never_leak", raw)
                            self.assertEqual(extractor(json.loads(raw)), expected_url)

                        # Stop live broker -> fail-open None
                        board_srv.stop()
                        conn = http.client.HTTPConnection("127.0.0.1", wt_port, timeout=3.0)
                        try:
                            conn.request("GET", "/api/watchtower/fleet")
                            resp = conn.getresponse()
                            body = json.loads(resp.read().decode("utf-8"))
                        finally:
                            conn.close()
                        self.assertEqual(resp.status, 200)
                        self.assertIsNone(body.get("board_http_url"))
                    finally:
                        wt_srv.shutdown()
                        wt_srv.server_close()
                        t.join(timeout=2.0)
            finally:
                board_srv.stop()


if __name__ == "__main__":
    unittest.main()
