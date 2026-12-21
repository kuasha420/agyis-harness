# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic asset, CSP, and runtime DOM tests for Watchtower Phase 3 Fleet HUD UI."""

from __future__ import annotations

import importlib.resources
import json
import re
import shutil
import subprocess
import unittest

_BANNED_HEX_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b",
    re.IGNORECASE,
)

_BANNED_MCP_ASSET_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b"
    r"|Roboto|transition:\s*all|Math\.random|\bfetch\s*\(|localStorage|indexedDB",
    re.IGNORECASE,
)

_PERSONAL_PATH_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/")


def _read_asset(name: str) -> str:
    return importlib.resources.files("harness.gui.assets").joinpath(name).read_text(encoding="utf-8")


def _sample_watchtower_fixture() -> dict:
    return {
        "schema_version": "watchtower.v2",
        "generated_local": "2026-12-15 20:36:20 +06",
        "generated_ts": 1797345380,
        "counts": {"priority": 3, "p0": 2, "p1": 1, "p2": 1, "retired": 1},
        "items": [
            {
                "id": "health:telemetry_db_stall",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALING",
                "title": "telemetry.db ingestion stalled",
                "sub": "Last row 44h25m behind latest transcript",
                "age_s": 159900,
                "age": "44h25m",
                "href": "file:///workspace/telemetry.db",
                "gen": 1,
                "dispatch": {
                    "status": "DISPATCHED",
                    "conversation_id": "f88116bb-45dd-490c-bac2-d12d60c8523e",
                    "dispatched_local": "20:20 +06",
                    "href": "conversation://f88116bb-45dd-490c-bac2-d12d60c8523e",
                },
            },
            {
                "id": "xss:probe",
                "kind": "env",
                "tier": "p0",
                "badge": "P0 · ENV",
                "title": "<script>alert(1)</script>",
                "sub": "<img src=x onerror=alert(2)>",
                "age_s": 90,
                "age": "1m",
                "href": "javascript:alert(3)",
                "gen": 1,
                "dispatch": {"status": "DISPATCHED", "href": "javascript:alert(4)"},
            },
            {
                "id": "repo:demo-active",
                "kind": "repo",
                "tier": "p1",
                "badge": "P1 · ACTIVE WIP",
                "title": "demo-repo",
                "sub": "3 modified files · branch feat/test",
                "age_s": 420,
                "age": "7m",
                "href": "file:///workspace/demo-repo",
                "gen": 4,
                "dispatch": {"status": "DRY_RUN"},
            },
            {
                "id": "thread:cooling-1",
                "kind": "thread",
                "tier": "p2",
                "badge": "COOLING",
                "title": "Background Sweep",
                "sub": "Idle 2h",
                "age_s": 7200,
                "age": "2h00m",
                "href": "conversation://11112222-3333-4444-5555-666677778888",
                "gen": 2,
            },
            {
                "id": "thread:retired-1",
                "kind": "thread",
                "tier": "retired",
                "badge": "HANDED OFF",
                "title": "Superseded Ancestor",
                "sub": "Rolled into Gen 4",
                "age_s": 14400,
                "age": "4h00m",
                "gen": 1,
            },
        ],
        "live": {
            "ts": "20:36:20",
            "latest_git_repo": "opencode-demo",
            "git_age_s": 15,
            "oc_age_s": 120,
            "load1": 1.42,
        },
        "metrics_24h": {
            "total_tokens_m": 365.3,
            "cache_hit_pct": 91.6,
            "commits_24h": 24,
            "steps_24h": 9659,
            "active_transcripts_24h": 114,
            "max_gen": 4,
            "sleep_hours": 8,
            "hourly_24h": [
                ["00", 0, "sleep"],
                ["01", 0, "sleep"],
                ["09", 400, "active"],
                ["10", 1200, "active"],
            ],
        },
        "vibe": {"score": 96, "sleep_hours": 8, "label": "Recharged"},
        "psychosis": {
            "score": 66,
            "tier": "Orchestrator Brain",
            "short_tier": "Orchestrator",
            "tooltip": "114 agents, Gen-4 batons & 365.3M tok/24h",
            "signals": {"agents_24h": 114, "max_gen": 4, "tokens_m": 365.3, "sleep_hours": 8},
        },
        "macro": {
            "tick": 7,
            "verdict": "Telemetry green · zero regressions",
            "focus": "watchtower",
            "updated_local": "20:36 +06",
            "updated_ts": 1797345380,
        },
        "dispatches": {"mode": "armed", "cooldown_s": 7200, "max_daily_per_id": 3, "records": []},
        "health": {
            "telemetry_db_lag_s": 12,
            "telemetry_db_ok": True,
            "failed_critical_units": [],
            "disk_free_gb": 120.4,
            "disk_free_pct": 41.2,
            "last_scan_ms": 42.5,
            "tx_cache_size": 12,
            "watched_repos": 5,
            "errors": [],
        },
    }


class TestHudFleetAssets(unittest.TestCase):
    """Static contract, CSP, palette, and bundle budget checks for Phase 3 Fleet HUD assets."""

    def test_hud_fleet_and_watchtower_contracts(self) -> None:
        hud_fleet = _read_asset("hud_fleet.js")
        wt_shell = _read_asset("watchtower_shell.html")
        wt_css = _read_asset("watchtower_v2.css")
        wt_js = _read_asset("watchtower_v2.js")
        mcp_html = _read_asset("mcp_app_hud.html")

        # Zero banned hexes, Math.random, transition: all, external CDN, or personal paths
        for name, text in (
            ("hud_fleet.js", hud_fleet),
            ("watchtower_shell.html", wt_shell),
            ("watchtower_v2.css", wt_css),
            ("watchtower_v2.js", wt_js),
        ):
            self.assertIsNone(_BANNED_HEX_RE.search(text), f"Banned hex found in {name}")
            self.assertNotIn("Math.random", text, f"Math.random found in {name}")
            self.assertNotRegex(text, re.compile(r"transition:\s*all", re.IGNORECASE), f"transition: all in {name}")
            self.assertIsNone(_PERSONAL_PATH_RE.search(text), f"Personal path found in {name}")
            self.assertNotIn("tailwindcss", text.lower(), f"External Tailwind CDN found in {name}")

        # hud_fleet.js API, SSE endpoint, fallback endpoint, and cleanup markers
        for token in (
            "window.AgyisHudFleet",
            "/api/v2/watchtower/stream",
            "/api/v2/watchtower/state",
            "?refresh=1",
            "renderPulseChart",
            "formatAge",
            "unmount",
            "is-pinned",
            "aria-expanded",
            "↗ Heal",
            "D6 OK",
        ):
            self.assertIn(token, hud_fleet)

        # watchtower_shell.html loads hud_fleet.js BEFORE watchtower_v2.js
        fleet_idx = wt_shell.find('/assets/hud_fleet.js')
        wt_idx = wt_shell.find('/assets/watchtower_v2.js')
        self.assertGreater(fleet_idx, 0, "watchtower_shell.html missing /assets/hud_fleet.js")
        self.assertGreater(wt_idx, fleet_idx, "hud_fleet.js must load before watchtower_v2.js")

        # watchtower_v2.js mounts and unmounts AgyisHudFleet cleanly
        self.assertIn("AgyisHudFleet.mount", wt_js)
        self.assertIn("AgyisHudFleet.unmount", wt_js)

        # watchtower_v2.css preserves Crimson Regent default, reversible Aegis, and responsive breakpoints
        self.assertIn('[data-agyis-palette="aegis"]', wt_css)
        self.assertIn("--re-accent: #dc143c", wt_css.lower())
        self.assertIn("@media (min-width: 768px)", wt_css)
        self.assertIn("@media (max-width: 479px)", wt_css)
        self.assertIn(".wt-psychosis-tip", wt_css)
        self.assertIn(".wt-pulse-grid", wt_css)
        self.assertIn(".wt-tier-bar", wt_css)

        # mcp_app_hud.html strict CSP (ZERO fetch, localStorage, indexedDB, banned hexes)
        self.assertIsNone(_BANNED_MCP_ASSET_RE.search(mcp_html))
        self.assertIsNone(_PERSONAL_PATH_RE.search(mcp_html))
        self.assertIn('data-agyis-palette="crimson"', mcp_html)
        self.assertIn('[data-agyis-palette="aegis"]', mcp_html)
        self.assertIn("--re-accent: #dc143c", mcp_html.lower())
        self.assertIn('callTool("get_watchtower_state"', mcp_html)
        self.assertIn("fleet-watchtower-host", mcp_html)

        # Total harness/gui/assets/ bundle budget strictly < 950 KiB
        assets_dir = importlib.resources.files("harness.gui.assets")
        total_bytes = sum(
            item.read_bytes().__len__()
            for item in assets_dir.iterdir()
            if item.is_file() and item.name.endswith((".js", ".css", ".html"))
        )
        self.assertLess(total_bytes, 950 * 1024, f"GUI assets exceeded 950 KiB: {total_bytes} B")

        # Syntax check JS assets with node --check when available
        node_bin = shutil.which("node")
        if node_bin is not None:
            for js_name in ("hud_fleet.js", "watchtower_v2.js"):
                js_path = assets_dir.joinpath(js_name)
                proc = subprocess.run(
                    [node_bin, "--check", str(js_path)],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                )
                self.assertEqual(proc.returncode, 0, f"node --check failed for {js_name}: {proc.stderr}")


class TestHudFleetRuntimeExecution(unittest.TestCase):
    """Real Node.js DOM-mock execution tests for hud_fleet.js and mcp_app_hud.html Fleet tab."""

    def test_hud_fleet_mount_render_sse_xss_tooltip_and_unmount(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify hud_fleet.js runtime behavior")
        assert node_bin is not None

        hud_fleet_src = _read_asset("hud_fleet.js")
        fixture_json = json.dumps(_sample_watchtower_fixture())

        harness_js = (
            r"""
const FIXTURE = """ + fixture_json + r""";
const docListeners = new Map();
const fetchCalls = [];
const eventSources = [];

function makeClassList(initial) {
  const set = new Set((initial || "").split(/\s+/).filter(Boolean));
  return {
    add(c) { set.add(c); },
    remove(c) { set.delete(c); },
    toggle(c, force) {
      if (force === undefined) { set.has(c) ? set.delete(c) : set.add(c); }
      else if (force) { set.add(c); }
      else { set.delete(c); }
    },
    contains(c) { return set.has(c); },
    toString() { return Array.from(set).join(" "); }
  };
}

function makeNode(tag) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const listeners = {};
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    type: "",
    href: "",
    title: "",
    textContent: "",
    parentNode: null,
    children: [],
    classList: makeClassList(""),
    get className() { return _cls; },
    set className(v) { _cls = String(v || ""); this.classList = makeClassList(_cls); },
    get innerHTML() { return _html; },
    set innerHTML(v) { _html = String(v || ""); if (_html === "") this.children = []; },
    appendChild(ch) {
      ch.parentNode = this;
      this.children.push(ch);
      return ch;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn) {
      if (!listeners[ev]) return;
      listeners[ev] = listeners[ev].filter((f) => f !== fn);
    },
    dispatch(ev, payload) {
      for (const fn of (listeners[ev] || []).slice()) fn(payload || {});
    },
    contains(target) {
      if (target === this) return true;
      for (const ch of this.children) {
        if (ch && typeof ch.contains === "function" && ch.contains(target)) return true;
      }
      return false;
    },
    closest(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : sel;
      let cur = this;
      while (cur) {
        if (cur.classList && cur.classList.contains(cls)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
  };
  return node;
}

function walk(node, out) {
  out.push(node);
  for (const ch of node.children || []) walk(ch, out);
  return out;
}

function findAllByClass(root, cls) {
  return walk(root, []).filter((n) => n.classList && n.classList.contains(cls));
}

function findOneByClass(root, cls) {
  return findAllByClass(root, cls)[0] || null;
}

function allText(node) {
  return walk(node, []).map((n) => n.textContent || "").join(" ");
}

global.document = {
  createElement(tag) { return makeNode(tag); },
  createTextNode(t) { return { tagName: "#TEXT", textContent: String(t), children: [] }; },
  addEventListener(ev, fn) {
    if (!docListeners.has(ev)) docListeners.set(ev, []);
    docListeners.get(ev).push(fn);
  },
  removeEventListener(ev, fn) {
    if (!docListeners.has(ev)) return;
    docListeners.set(ev, docListeners.get(ev).filter((f) => f !== fn));
  }
};
global.window = global;

global.fetch = (url) => {
  fetchCalls.push(url);
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(FIXTURE) });
};

global.EventSource = class MockEventSource {
  constructor(url) {
    this.url = url;
    this.closed = false;
    this.listeners = {};
    eventSources.push(this);
  }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  close() { this.closed = true; }
};

""" + hud_fleet_src + r"""

(async () => {
  const api = window.AgyisHudFleet;
  if (!api || typeof api.mount !== "function" || typeof api.unmount !== "function" || typeof api.renderState !== "function" || typeof api.renderPulseChart !== "function" || typeof api.formatAge !== "function") {
    throw new Error("AgyisHudFleet missing expected API exports");
  }

  // 1) formatAge checks
  if (api.formatAge(null) !== "--" || api.formatAge(45) !== "45s" || api.formatAge(125) !== "2m" || api.formatAge(3660) !== "1h01m" || api.formatAge(172800) !== "2d0h") {
    throw new Error("formatAge returned unexpected values");
  }

  // 2) mount + SSE live stream + state rendering
  const container = makeNode("div");
  container.innerHTML = "STALE_DOM_MUST_BE_PURGED";
  api.mount(container, { baseUrl: "" });
  if (container.innerHTML.includes("STALE_DOM_MUST_BE_PURGED")) {
    throw new Error("mount did not purge stale DOM");
  }
  if (eventSources.length !== 1 || eventSources[0].url !== "/api/v2/watchtower/stream") {
    throw new Error("Expected EventSource('/api/v2/watchtower/stream'), got " + JSON.stringify(eventSources.map((e) => e.url)));
  }

  // Trigger SSE open + message
  eventSources[0].onopen();
  if (findOneByClass(container, "wt-live-mode").textContent !== "LIVE SSE · 0 TOK") {
    throw new Error("Expected LIVE SSE · 0 TOK after onopen");
  }
  eventSources[0].onmessage({ data: JSON.stringify(FIXTURE) });

  // Pulse frame carrying schema_version must route to pulse branch and preserve full state
  eventSources[0].onmessage({
    data: JSON.stringify({
      schema_version: "watchtower.v2",
      ts: "20:36:55",
      latest_git_repo: "opencode-pulse",
      git_age_s: 3,
      oc_age_s: 9,
      load1: 2.34
    })
  });
  if (findOneByClass(container, "wt-stream-ts").textContent !== "20:36:55") {
    throw new Error("Pulse frame with schema_version did not update live sensors");
  }

  // Verify macro banner, Gen 4 pill, ↗ Heal link, D6 OK badge, and XSS href rejection
  const macroTag = findOneByClass(container, "wt-macro-tag");
  if (!macroTag || macroTag.textContent !== "MACRO #7") {
    throw new Error("Bad macro tag: " + (macroTag && macroTag.textContent));
  }
  const genPills = findAllByClass(container, "wt-gen-pill");
  if (!genPills.some((n) => n.textContent === "Gen 4")) {
    throw new Error("Missing Gen 4 pill");
  }
  const healPills = findAllByClass(container, "wt-heal-pill");
  if (healPills.length !== 1 || healPills[0].href !== "conversation://f88116bb-45dd-490c-bac2-d12d60c8523e" || healPills[0].textContent !== "↗ Heal") {
    throw new Error("Bad heal pills (javascript: must be rejected): " + JSON.stringify(healPills.map((h) => [h.textContent, h.href])));
  }
  const d6Pills = findAllByClass(container, "wt-d6-pill");
  if (d6Pills.length !== 1 || d6Pills[0].textContent !== "D6 OK") {
    throw new Error("Missing D6 OK pill");
  }
  const links = walk(container, []).filter((n) => n.tagName === "A");
  if (links.some((a) => String(a.href || "").toLowerCase().startsWith("javascript:"))) {
    throw new Error("Unsafe javascript: href leaked into anchor element");
  }
  if (!allText(container).includes("<script>alert(1)</script>")) {
    throw new Error("Title text should be safely preserved via textContent");
  }

  // 3) Tier tab switching (Cooling -> p2, Retired -> retired)
  const tierBar = findOneByClass(container, "wt-tier-bar");
  const p2Btn = findAllByClass(container, "wt-tier-btn").find((b) => b.getAttribute("data-tier") === "p2");
  tierBar.dispatch("click", { target: p2Btn });
  const feedRowsP2 = findAllByClass(container, "wt-triage-row");
  if (feedRowsP2.length !== 1 || !allText(feedRowsP2[0]).includes("Background Sweep")) {
    throw new Error("Cooling tier filter failed");
  }

  // 4) AI Psychosis tooltip click-to-pin, Escape dismiss, and outside-click dismiss
  const psyCard = findOneByClass(container, "wt-psychosis-card");
  const psyTip = findOneByClass(container, "wt-psychosis-tip");
  if (!psyTip || psyTip.getAttribute("role") !== "tooltip") {
    throw new Error("Missing role=tooltip on psychosis tooltip");
  }
  psyCard.dispatch("click", { stopPropagation() {} });
  if (!psyCard.classList.contains("is-pinned") || psyCard.getAttribute("aria-expanded") !== "true") {
    throw new Error("Click did not pin AI Psychosis tooltip");
  }
  for (const fn of (docListeners.get("keydown") || [])) fn({ key: "Escape" });
  if (psyCard.classList.contains("is-pinned") || psyCard.getAttribute("aria-expanded") !== "false") {
    throw new Error("Escape did not dismiss pinned AI Psychosis tooltip");
  }
  psyCard.dispatch("click", { stopPropagation() {} });
  const outsideNode = makeNode("div");
  for (const fn of (docListeners.get("click") || [])) fn({ target: outsideNode });
  if (psyCard.classList.contains("is-pinned")) {
    throw new Error("Outside click did not dismiss pinned AI Psychosis tooltip");
  }

  // 5) 24h Compute + Sleep SVG chart verification
  const chartNode = findOneByClass(container, "wt-pulse-chart");
  if (!chartNode.innerHTML.includes("<svg") || !chartNode.innerHTML.includes("<title>00:00 · 0 steps (sleep)</title>") || !chartNode.innerHTML.includes("var(--wt-warn)")) {
    throw new Error("Bad 24h SVG chart markup: " + chartNode.innerHTML);
  }

  // 6) SSE error fallback + manual Refresh button (?refresh=1)
  eventSources[0].onerror();
  await Promise.resolve();
  await Promise.resolve();
  if (findOneByClass(container, "wt-live-mode").textContent !== "POLL") {
    throw new Error("Expected POLL status on SSE error fallback");
  }
  const refreshBtn = findOneByClass(container, "wt-fleet-refresh-btn");
  refreshBtn.dispatch("click", {});
  await Promise.resolve();
  if (!fetchCalls.includes("/api/v2/watchtower/state?refresh=1")) {
    throw new Error("Refresh button did not call /api/v2/watchtower/state?refresh=1: " + JSON.stringify(fetchCalls));
  }

  // 7) Remount closes prior EventSource; unmount cleans up all listeners & DOM
  api.mount(container, { baseUrl: "" });
  if (!eventSources[0].closed || eventSources.length !== 2) {
    throw new Error("Remount did not close previous EventSource");
  }
  api.unmount(container);
  if (!eventSources[1].closed) {
    throw new Error("unmount did not close active EventSource");
  }
  if (container.innerHTML !== "" || container.children.length !== 0) {
    throw new Error("unmount did not purge container DOM");
  }
  const remainingDocListeners = (docListeners.get("click") || []).length + (docListeners.get("keydown") || []).length;
  if (remainingDocListeners !== 0) {
    throw new Error("unmount leaked document listeners: " + remainingDocListeners);
  }
  console.log("HUD_FLEET_RUNTIME_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        proc = subprocess.run([node_bin, "-e", harness_js], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("HUD_FLEET_RUNTIME_OK", proc.stdout)

        with self.subTest("watchtower_v2_unmounts_fleet_on_tab_switch"):
            wt_v2_src = _read_asset("watchtower_v2.js")
            wt_v2_harness = (
                r"""
const elements = {};
const winListeners = {};

function makeClassList(initial) {
  const set = new Set((initial || "").split(/\s+/).filter(Boolean));
  return {
    add(c) { set.add(c); },
    remove(c) { set.delete(c); },
    toggle(c, f) {
      if (f === undefined) { set.has(c) ? set.delete(c) : set.add(c); }
      else if (f) { set.add(c); }
      else { set.delete(c); }
    },
    contains(c) { return set.has(c); }
  };
}

function makeNode(tag, id) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const listeners = {};
  return {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    textContent: "",
    value: "",
    href: "",
    title: "",
    checked: false,
    style: {},
    children: [],
    classList: makeClassList(""),
    get className() { return _cls; },
    set className(v) { _cls = String(v || ""); this.classList = makeClassList(_cls); },
    get innerHTML() { return _html; },
    set innerHTML(v) { _html = String(v || ""); if (_html === "") this.children = []; },
    appendChild(ch) { this.children.push(ch); return ch; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    dispatch(ev, payload) {
      for (const fn of (listeners[ev] || []).slice()) fn(payload || {});
    }
  };
}

const tabReBtn = makeNode("button", "tab-re");
tabReBtn.setAttribute("data-tab", "re");
const tabFleetBtn = makeNode("button", "tab-fleet");
tabFleetBtn.setAttribute("data-tab", "fleet");

global.document = {
  getElementById(id) { return (elements[id] ||= makeNode("div", id)); },
  createElement(tag) { return makeNode(tag, ""); },
  querySelectorAll(sel) { return sel === ".wt-tab" ? [tabReBtn, tabFleetBtn] : []; }
};
global.window = global;
global.window.location = { port: "40624" };
global.window.addEventListener = (ev, fn) => { (winListeners[ev] ||= []).push(fn); };

global.fetch = () => Promise.resolve({
  ok: true,
  status: 200,
  json: () => Promise.resolve({ available: false, dag: { barriers: [], nodes: [] }, subagents: [] })
});

let mounted = 0;
let unmounted = 0;
const mountedHosts = [];
const unmountedHosts = [];
window.AgyisHudFleet = {
  mount(host) { mounted += 1; mountedHosts.push(host); },
  unmount(host) { unmounted += 1; unmountedHosts.push(host); }
};

""" + wt_v2_src + r"""

(async () => {
  await new Promise((r) => setImmediate(r));
  tabFleetBtn.dispatch("click", {});
  await new Promise((r) => setImmediate(r));
  if (mounted !== 1) {
    throw new Error("Expected AgyisHudFleet.mount to be called once on Fleet tab, got " + mounted);
  }
  tabReBtn.dispatch("click", {});
  await new Promise((r) => setImmediate(r));
  if (unmounted !== 1 || unmountedHosts[0] !== mountedHosts[0]) {
    throw new Error("Expected AgyisHudFleet.unmount(host) on leaving Fleet tab, got unmounted=" + unmounted);
  }

  // Graceful no-throw when AgyisHudFleet.unmount is absent
  window.AgyisHudFleet = {
    mount(host) { mounted += 1; mountedHosts.push(host); }
  };
  tabFleetBtn.dispatch("click", {});
  await new Promise((r) => setImmediate(r));
  if (mounted !== 2) {
    throw new Error("Expected second mount without unmount helper, got " + mounted);
  }
  tabReBtn.dispatch("click", {});
  await new Promise((r) => setImmediate(r));

  console.log("WT_V2_FLEET_UNMOUNT_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
            )
            proc_wt = subprocess.run([node_bin, "-e", wt_v2_harness], capture_output=True, text=True, timeout=5.0)
            self.assertEqual(proc_wt.returncode, 0, proc_wt.stderr or proc_wt.stdout)
            self.assertIn("WT_V2_FLEET_UNMOUNT_OK", proc_wt.stdout)

    def test_mcp_app_hud_fleet_tab_calls_get_watchtower_state_and_renders(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify hud_fleet.js runtime behavior")
        assert node_bin is not None

        html = _read_asset("mcp_app_hud.html")
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        self.assertIsNotNone(match)
        assert match is not None
        fixture_json = json.dumps(_sample_watchtower_fixture())

        harness_js = (
            r"""
const FIXTURE = """ + fixture_json + r""";
const posted = [];
const listeners = {};
const docListeners = {};
const elements = {};

function makeClassList(initial) {
  const set = new Set((initial || "").split(/\s+/).filter(Boolean));
  return {
    add(c) { set.add(c); },
    remove(c) { set.delete(c); },
    toggle(c, f) { if (f === undefined) { set.has(c) ? set.delete(c) : set.add(c); } else if (f) { set.add(c); } else { set.delete(c); } },
    contains(c) { return set.has(c); }
  };
}

function makeEl(id, tag) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const localListeners = {};
  const obj = {
    id,
    tagName: String(tag || "div").toUpperCase(),
    textContent: "",
    value: "",
    title: "",
    href: "",
    dataset: {},
    style: { width: "", setProperty() {} },
    classList: makeClassList("hidden"),
    get className() { return _cls; },
    set className(v) { _cls = String(v || ""); this.classList = makeClassList(_cls); },
    get innerHTML() { return _html; },
    set innerHTML(v) { _html = String(v || ""); if (_html === "") this.children = []; },
    children: [],
    appendChild(ch) { this.children.push(ch); return ch; },
    addEventListener(ev, fn) {
      (listeners["el:" + id + ":" + ev] ||= []).push(fn);
      (localListeners[ev] ||= []).push(fn);
    },
    dispatch(ev, payload) {
      for (const fn of (localListeners[ev] || []).slice()) fn(payload || {});
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : "all"; },
    contains(t) {
      if (t === this) return true;
      for (const ch of this.children) {
        if (ch && typeof ch.contains === "function" && ch.contains(t)) return true;
      }
      return false;
    }
  };
  return obj;
}

const tabFleetBtn = makeEl("tab-btn-fleet", "button");
tabFleetBtn.setAttribute("data-tab", "fleet");

Date.now = () => 1000000;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root", "html"),
  getElementById(id) { return (elements[id] ||= makeEl(id, "div")); },
  createElement(tag) { return makeEl("dyn:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1), tag); },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [tabFleetBtn];
    return [];
  },
  addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); }
};
""" + match.group(1) + r"""
function walk(node, out) {
  out.push(node);
  for (const ch of node.children || []) walk(ch, out);
  return out;
}

(async () => {
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: { hostCapabilities: {}, hostContext: { theme: "dark" } } } });
  await Promise.resolve();
  await Promise.resolve();

  // Click Fleet tab -> must call both get_watchtower_state and app_load_observatory(section="fleet")
  tabFleetBtn.dispatch("click", {});
  await Promise.resolve();

  const wtCall = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "get_watchtower_state");
  const obsCall = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_observatory" && m.params.arguments.section === "fleet");
  if (!wtCall || !obsCall) {
    throw new Error("Expected both get_watchtower_state and app_load_observatory(fleet), got: " + JSON.stringify(posted));
  }

  onMsg({ data: { jsonrpc: "2.0", id: wtCall.id, result: { structuredContent: FIXTURE } } });
  onMsg({ data: { jsonrpc: "2.0", id: obsCall.id, result: { structuredContent: { dag: { barriers: [], nodes: [{ id: "node-1", status: "done", depends_on: [] }] }, subagents: [] } } } });
  await Promise.resolve();
  await Promise.resolve();

  const hostNodes = walk(elements["fleet-watchtower-host"], []);
  const hostText = hostNodes.map((n) => n.textContent || "").join(" ");
  if (!hostText.includes("MACRO #7") || !hostText.includes("Gen 4") || !hostText.includes("↗ Heal") || !hostText.includes("D6 OK")) {
    throw new Error("MCP Fleet Watchtower render missing expected content: " + hostText);
  }
  const unsafeLinks = hostNodes.filter((n) => n.tagName === "A" && String(n.href || "").toLowerCase().startsWith("javascript:"));
  if (unsafeLinks.length > 0) {
    throw new Error("Unsafe javascript: link rendered inside MCP HUD");
  }
  const chartEl = hostNodes.find((n) => n.classList && n.classList.contains("wt-pulse-chart"));
  if (!chartEl || !chartEl.innerHTML.includes("<svg") || !chartEl.innerHTML.includes("<title>00:00 · 0 steps (sleep)</title>")) {
    throw new Error("MCP HUD missing 24h SVG pulse chart");
  }

  // Psychosis tooltip pin & Escape dismiss
  const psyCard = hostNodes.find((n) => n.id === "mcp-wt-psychosis-card");
  if (!psyCard) throw new Error("Missing #mcp-wt-psychosis-card");
  psyCard.dispatch("click", { stopPropagation() {} });
  if (!psyCard.classList.contains("is-pinned") || psyCard.getAttribute("aria-expanded") !== "true") {
    throw new Error("MCP HUD psychosis card failed click-to-pin");
  }
  for (const fn of (docListeners.keydown || [])) fn({ key: "Escape" });
  if (psyCard.classList.contains("is-pinned") || psyCard.getAttribute("aria-expanded") !== "false") {
    throw new Error("MCP HUD psychosis card failed Escape dismiss");
  }

  // Existing observatory DAG below Watchtower remains preserved
  const dagText = walk(elements["fleet-content"], []).map((n) => n.textContent || "").join(" ");
  if (!dagText.includes("Teamwork Barrier DAG") || !dagText.includes("node-1")) {
    throw new Error("Existing fleet DAG rendering was broken: " + dagText);
  }

  // Graceful degradation when get_watchtower_state fails
  const beforeLen = posted.length;
  const refreshBtn = hostNodes.find((n) => n.tagName === "BUTTON" && n.textContent === "Refresh");
  refreshBtn.dispatch("click", {});
  const wtRefresh = posted.slice(beforeLen).find((m) => m.method === "tools/call" && m.params && m.params.name === "get_watchtower_state");
  if (!wtRefresh || wtRefresh.params.arguments.refresh !== true) {
    throw new Error("Refresh button did not call get_watchtower_state({refresh: true})");
  }
  onMsg({ data: { jsonrpc: "2.0", id: wtRefresh.id, result: { isError: true, content: [{ type: "text", text: "Unavailable" }] } } });
  await Promise.resolve();
  await Promise.resolve();
  const degradedText = walk(elements["fleet-watchtower-host"], []).map((n) => n.textContent || "").join(" ");
  if (!degradedText.includes("unavailable")) {
    throw new Error("Expected graceful degradation notice, got: " + degradedText);
  }
  const dagStillThere = walk(elements["fleet-content"], []).map((n) => n.textContent || "").join(" ");
  if (!dagStillThere.includes("node-1")) {
    throw new Error("Graceful degradation disturbed existing fleet DAG");
  }

  console.log("MCP_FLEET_HUD_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        proc = subprocess.run([node_bin, "-e", harness_js], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("MCP_FLEET_HUD_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
