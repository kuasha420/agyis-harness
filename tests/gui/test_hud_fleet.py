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

        # Issue #179: zero CommonJS UMD module.exports footer in browser-only hud_fleet.js
        self.assertNotIn("module.exports", hud_fleet, "Issue #179 regression: CommonJS module.exports found in hud_fleet.js")
        self.assertNotRegex(
            hud_fleet,
            re.compile(r"\btypeof\s+module\b"),
            "Issue #179 regression: CommonJS UMD typeof module check found in hud_fleet.js",
        )
        self.assertIn("root.AgyisHudFleet", hud_fleet)

        # Strict read-only HTTP & zero-innerHTML invariants on hud_fleet.js and watchtower_v2.js
        self.assertNotRegex(hud_fleet, re.compile(r'method\s*:\s*["\']POST["\']', re.IGNORECASE))
        self.assertNotIn("app_watchtower_autoheal", hud_fleet)
        self.assertNotIn("innerHTML", hud_fleet)
        self.assertNotIn("innerHTML", wt_js)
        self.assertIn("createElementNS", hud_fleet)
        self.assertIn("replaceChildren", hud_fleet)
        self.assertIn("Pulse &amp; DAG", wt_shell)
        self.assertNotIn("Fleet &amp; DAG", wt_shell)
        self.assertIn("Pulse &amp; DAG", mcp_html)
        self.assertNotIn("Fleet &amp; DAG", mcp_html)

        # hud_fleet.js API, SSE endpoint, fallback endpoint, Gemma brief, CLI copy, and cleanup markers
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
            "Auto-Heal Eligible",
            "Copy Heal CLI",
            "Gemma LiteRT · $0",
            "Local Gemma Intelligence · $0 Cloud Cost",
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
        self.assertIn('data-agyis-palette="xray"', mcp_html)
        self.assertIn('[data-agyis-palette="crimson"]', mcp_html)
        self.assertIn('[data-agyis-palette="aegis"]', mcp_html)
        self.assertIn("--re-accent: #dc143c", mcp_html.lower())
        self.assertIn('callTool("get_watchtower_state"', mcp_html)
        self.assertIn('callTool("app_watchtower_autoheal"', mcp_html)
        self.assertIn('callTool("run_watchtower_brief"', mcp_html)
        self.assertIn("fleet-watchtower-host", mcp_html)

        # Active-tier high-contrast Crimson Regent & Aegis Blue chip overrides (immune to host --color-ring-primary)
        self.assertRegex(
            mcp_html,
            re.compile(
                r"\.wt-tier-btn\.active\s*\{[^}]*background:\s*#dc143c;[^}]*border-color:\s*#dc143c;[^}]*color:\s*#fff7f8;",
                re.IGNORECASE | re.DOTALL,
            ),
        )
        self.assertRegex(
            mcp_html,
            re.compile(
                r'\[data-agyis-palette="aegis"\]\s*\.wt-tier-btn\.active\s*\{[^}]*background:\s*#2557ff;[^}]*border-color:\s*#2557ff;[^}]*color:\s*#eef4ff;',
                re.IGNORECASE | re.DOTALL,
            ),
        )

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

function makeNode(tag, ns) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const listeners = {};
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    namespaceURI: ns || null,
    id: "",
    type: "",
    href: "",
    title: "",
    textContent: "",
    scrollTop: 0,
    parentNode: null,
    children: [],
    classList: makeClassList(""),
    get className() { return _cls; },
    set className(v) { _cls = String(v || ""); this.classList = makeClassList(_cls); },
    get innerHTML() { return _html; },
    set innerHTML(v) { _html = String(v || ""); if (_html === "") this.children = []; },
    replaceChildren(...kids) {
      _html = "";
      this.textContent = "";
      this.children = [];
      for (const ch of kids) this.appendChild(ch);
    },
    appendChild(ch) {
      ch.parentNode = this;
      this.children.push(ch);
      return ch;
    },
    setAttribute(k, v) {
      attrs[k] = String(v);
      if (k === "class") this.className = String(v);
    },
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
  createElement(tag) { return makeNode(tag, null); },
  createElementNS(ns, tag) { return makeNode(tag, ns); },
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

  // 2b) Token formatter M -> B -> T rollover on KPI card and exported helper
  const kpiVals = findAllByClass(container, "wt-kpi-card-val");
  if (!kpiVals.length || kpiVals[0].textContent !== "365.3M") {
    throw new Error("Expected sub-billion 24h Tok KPI value 365.3M, got " + (kpiVals[0] && kpiVals[0].textContent));
  }
  if (api.formatTokensM(1202.2) !== "1.20B" || api.formatTokensM(999.96) !== "1.00B" || api.formatTokensM(1000000) !== "1.00T" || api.formatTokensM(null) !== "--") {
    throw new Error("Bad formatTokensM rollover results");
  }
  const billionPayload = JSON.parse(JSON.stringify(FIXTURE));
  billionPayload.metrics_24h.total_tokens = 1202200000;
  billionPayload.metrics_24h.total_tokens_m = 1202.2;
  api.renderState(container, billionPayload);
  if (kpiVals[0].textContent !== "1.20B" || !String(kpiVals[0].title || "").includes("tokens")) {
    throw new Error("Expected billion 24h Tok KPI value 1.20B with exact tooltip, got " + kpiVals[0].textContent + " / " + kpiVals[0].title);
  }
  api.renderState(container, FIXTURE);

  // 3) Tier tab switching (Cooling -> p2, Retired -> retired) + kind filter chips + health strip
  const healthStrip = findOneByClass(container, "wt-health-strip");
  if (!healthStrip || !allText(healthStrip).includes("Disk 120GB") || !allText(healthStrip).includes("Units OK")) {
    throw new Error("Missing Host Health strip chips: " + (healthStrip && allText(healthStrip)));
  }
  const kindBar = findOneByClass(container, "wt-kind-bar");
  const repoKindBtn = findAllByClass(container, "wt-kind-btn").find((b) => b.getAttribute("data-kind") === "repo");
  kindBar.dispatch("click", { target: repoKindBtn });
  const repoOnlyRows = findAllByClass(container, "wt-triage-row");
  if (repoOnlyRows.length !== 1 || !allText(repoOnlyRows[0]).includes("demo-repo")) {
    throw new Error("Kind filter (repo) failed: " + repoOnlyRows.length);
  }
  const allKindBtn = findAllByClass(container, "wt-kind-btn").find((b) => b.getAttribute("data-kind") === "all");
  kindBar.dispatch("click", { target: allKindBtn });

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

  // 5) 24h Compute + Sleep SVG chart verification via createElementNS (zero innerHTML) + scrollTop preservation
  const chartNode = findOneByClass(container, "wt-pulse-chart");
  const svgEl = chartNode.children[0];
  if (!svgEl || svgEl.tagName !== "SVG" || svgEl.namespaceURI !== "http://www.w3.org/2000/svg") {
    throw new Error("Expected createElementNS SVG pulse chart element");
  }
  const svgNodes = walk(svgEl, []);
  const rects = svgNodes.filter((n) => n.tagName === "RECT");
  const titles = svgNodes.filter((n) => n.tagName === "TITLE").map((n) => n.textContent);
  if (rects.length !== 4 || !titles.includes("00:00 · 0 steps (sleep)") || !rects.some((r) => r.getAttribute("fill") === "var(--wt-warn)")) {
    throw new Error("Bad createElementNS 24h SVG chart DOM: " + JSON.stringify({ rects: rects.length, titles }));
  }
  if (!psyCard.classList.contains("psy-tier-elevated")) {
    throw new Error("Expected psy-tier-elevated tier accent class on AI Psychosis card (score 66)");
  }
  const triageList = findOneByClass(container, "wt-triage-list");
  triageList.scrollTop = 92;
  api.renderState(container, FIXTURE);
  if (triageList.scrollTop !== 92) {
    throw new Error("Expected scrollTop preservation across SSE re-render, got " + triageList.scrollTop);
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

        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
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
  // Fleet & DAG is now the default tab on /watchtower, so mount runs once on boot
  if (mounted !== 1) {
    throw new Error("Expected AgyisHudFleet.mount to be called once on Fleet default boot, got " + mounted);
  }
  // Clicking already-active Fleet tab must be a no-op (no double mount)
  tabFleetBtn.dispatch("click", {});
  await new Promise((r) => setImmediate(r));
  if (mounted !== 1) {
    throw new Error("Expected clicking active Fleet tab not to double-mount, got " + mounted);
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
            proc_wt = subprocess.run(
                [node_bin, "-"],
                input=wt_v2_harness,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5.0,
            )
            self.assertEqual(proc_wt.returncode, 0, proc_wt.stderr or proc_wt.stdout)
            self.assertIn("WT_V2_FLEET_UNMOUNT_OK", proc_wt.stdout)

            # Deep-link ?tab=re boots directly on RE Overlay without mounting Fleet on boot
            wt_v2_deeplink = wt_v2_harness.replace(
                'global.window.location = { port: "40624" };',
                'global.window.location = { port: "40624", search: "?tab=re", hash: "" };',
            ).replace(
                'if (mounted !== 1) {\n    throw new Error("Expected AgyisHudFleet.mount to be called once on Fleet default boot, got " + mounted);\n  }\n  // Clicking already-active Fleet tab must be a no-op (no double mount)\n  tabFleetBtn.dispatch("click", {});\n  await new Promise((r) => setImmediate(r));\n  if (mounted !== 1) {\n    throw new Error("Expected clicking active Fleet tab not to double-mount, got " + mounted);\n  }',
                'if (mounted !== 0) {\n    throw new Error("Expected ?tab=re deep-link not to mount Fleet on boot, got " + mounted);\n  }\n  tabFleetBtn.dispatch("click", {});\n  await new Promise((r) => setImmediate(r));\n  if (mounted !== 1) {\n    throw new Error("Expected clicking Fleet tab from ?tab=re to mount Fleet once, got " + mounted);\n  }',
            )
            proc_dl = subprocess.run(
                [node_bin, "-"],
                input=wt_v2_deeplink,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5.0,
            )
            self.assertEqual(proc_dl.returncode, 0, proc_dl.stderr or proc_dl.stdout)
            self.assertIn("WT_V2_FLEET_UNMOUNT_OK", proc_dl.stdout)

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

function makeEl(id, tag, ns) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const localListeners = {};
  const obj = {
    id,
    tagName: String(tag || "div").toUpperCase(),
    namespaceURI: ns || null,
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
    replaceChildren(...kids) { _html = ""; this.textContent = ""; this.children = []; for (const ch of kids) this.appendChild(ch); },
    appendChild(ch) { this.children.push(ch); return ch; },
    addEventListener(ev, fn) {
      (listeners["el:" + id + ":" + ev] ||= []).push(fn);
      (localListeners[ev] ||= []).push(fn);
    },
    dispatch(ev, payload) {
      for (const fn of (localListeners[ev] || []).slice()) fn(payload || {});
    },
    setAttribute(k, v) { attrs[k] = String(v); if (k === "class") this.className = String(v); },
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
  createElement(tag) { return makeEl("dyn:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1), tag, null); },
  createElementNS(ns, tag) { return makeEl("svg:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1), tag, ns); },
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
  const svgEl = chartEl && chartEl.children[0];
  const svgTitles = svgEl ? walk(svgEl, []).filter((n) => n.tagName === "TITLE").map((n) => n.textContent) : [];
  if (!svgEl || svgEl.tagName !== "SVG" || svgEl.namespaceURI !== "http://www.w3.org/2000/svg" || !svgTitles.includes("00:00 · 0 steps (sleep)")) {
    throw new Error("MCP HUD missing createElementNS 24h SVG pulse chart");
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
  if (!dagText.includes("Barrier DAG") || !dagText.includes("node-1")) {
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

        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("MCP_FLEET_HUD_OK", proc.stdout)

    def test_hud_fleet_gemma_brief_and_readonly_autoheal_cli(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify hud_fleet.js runtime behavior")
        assert node_bin is not None

        hud_fleet_src = _read_asset("hud_fleet.js")
        fixture = _sample_watchtower_fixture()
        fixture["items"] = [
            {
                "id": "env:systemd_failed:agyis-sync.service",
                "kind": "env",
                "tier": "p0",
                "badge": "P0 · ENV",
                "title": "systemd service failed: agyis-sync.service",
                "sub": "Critical user daemon in failed state",
                "age_s": 12,
                "age": "12s",
                "href": "",
                "remediation": {"eligible": True, "role": "investigator"},
            },
            {
                "id": "health:disk_low",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALTH",
                "title": "Low disk space",
                "sub": "Below 15 GB threshold",
                "age_s": 30,
                "age": "30s",
                "href": "",
                "dispatch": {"status": "DRY_RUN"},
                "remediation": {"eligible": True, "role": "investigator"},
            },
            {
                "id": "repo:stale-wip",
                "kind": "repo",
                "tier": "p0",
                "badge": "P0 · STALE WIP",
                "title": "~/Dev/demo",
                "sub": "2 dirty files",
                "age_s": 3600,
                "age": "1h00m",
                "href": "file:///workspace/demo",
                "remediation": {"eligible": True},
            },
            {
                "id": "thread:stalled-1",
                "kind": "thread",
                "tier": "p0",
                "badge": "P0 · STALL",
                "title": "Stalled Thread",
                "sub": "Waiting for input",
                "age_s": 1200,
                "age": "20m",
                "href": "conversation://11112222-3333-4444-5555-666677778888",
                "remediation": {"eligible": True},
            },
            {
                "id": "health:already_healing",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALING",
                "title": "telemetry.db lag",
                "sub": "Active recovery",
                "age_s": 500,
                "age": "8m",
                "href": "",
                "dispatch": {
                    "status": "DISPATCHED",
                    "href": "conversation://aaaa1111-2222-3333-4444-555566667777",
                    "dispatched_local": "20:30 +06",
                },
                "remediation": {"eligible": True},
            },
        ]
        fixture["counts"] = {"priority": 5, "p0": 5, "p1": 0, "p2": 0, "retired": 0}
        fixture["macro"] = {
            "tick": 12,
            "verdict": "Systemd sync failed; auto-heal ready",
            "focus": "systemd-recovery",
            "updated_local": "21:05 +06",
            "updated_ts": 1797347100,
            "backend": "litert",
            "model": "gemma4-26b",
            "cost_usd": 0.0,
            "latency_ms": 420,
            "operator_coaching": "Restart agyis-sync.service via D6 auto-heal first, then prune cache.",
            "recommendations": [
                {"priority": "P0", "item_id": "env:systemd_failed:agyis-sync.service", "action": "Run D6 dry-run on agyis-sync.service", "auto_heal_eligible": True},
                {"priority": "P0", "item_id": "health:disk_low", "action": "Free 5 GB cache on home volume", "auto_heal_eligible": True},
                {"priority": "P1", "item_id": "repo:stale-wip", "action": "Commit or stash dirty WIP", "auto_heal_eligible": False},
                {"priority": "P2", "item_id": "overflow:4th", "action": "Should be truncated beyond 3", "auto_heal_eligible": False},
            ],
            "item_hints": {
                "env:systemd_failed:agyis-sync.service": "Gemma hint: inspect journalctl --user -u agyis-sync.service",
                "repo:stale-wip": "Gemma hint: 2 uncommitted files idle 1h",
            },
            "runtime_status": {
                "litert_ready": True,
                "local_openai_ready": False,
                "active_backend": "litert",
                "model": "gemma4-26b",
                "setup_hint": "Should not render while litert_ready is true",
            },
        }

        harness_js = (
            r"""
const FIXTURE = """ + json.dumps(fixture) + r""";
const copiedTexts = [];
const fetchCalls = [];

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
    contains(c) { return set.has(c); }
  };
}

function makeNode(tag) {
  let _html = "";
  let _cls = "";
  const attrs = {};
  const listeners = {};
  return {
    tagName: String(tag || "div").toUpperCase(),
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
    appendChild(ch) { ch.parentNode = this; this.children.push(ch); return ch; },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn) { if (listeners[ev]) listeners[ev] = listeners[ev].filter((f) => f !== fn); },
    dispatch(ev, payload) { for (const fn of (listeners[ev] || []).slice()) fn(payload || {}); },
    contains(target) {
      if (target === this) return true;
      for (const ch of this.children) { if (ch && typeof ch.contains === "function" && ch.contains(target)) return true; }
      return false;
    }
  };
}

function walk(node, out) {
  out.push(node);
  for (const ch of node.children || []) walk(ch, out);
  return out;
}
function findAllByClass(root, cls) { return walk(root, []).filter((n) => n.classList && n.classList.contains(cls)); }
function findOneByClass(root, cls) { return findAllByClass(root, cls)[0] || null; }
function allText(node) { return walk(node, []).map((n) => n.textContent || "").join(" "); }

global.document = {
  createElement(tag) { return makeNode(tag, null); },
  createElementNS(ns, tag) { return makeNode(tag, ns); },
  createTextNode(t) { return { tagName: "#TEXT", textContent: String(t), children: [] }; },
  addEventListener() {},
  removeEventListener() {}
};
global.window = global;
Object.defineProperty(global, "navigator", {
  configurable: true,
  value: {
    clipboard: {
      writeText(txt) { copiedTexts.push(txt); return Promise.resolve(); }
    }
  }
});
global.fetch = (url, opts) => {
  fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(FIXTURE) });
};

""" + hud_fleet_src + r"""

(async () => {
  const container = makeNode("div");
  window.AgyisHudFleet.mount(container, { connect: false, initialState: FIXTURE });

  // 1) Macro provenance pill, focus chip, and auto-opened Gemma brief
  if (findOneByClass(container, "wt-engine-pill").textContent !== "Gemma LiteRT · $0") {
    throw new Error("Expected Gemma LiteRT · $0 pill");
  }
  if (findOneByClass(container, "wt-focus-pill").textContent !== "systemd-recovery") {
    throw new Error("Expected focus pill systemd-recovery");
  }
  const briefEl = findOneByClass(container, "wt-gemma-brief");
  if (!briefEl || !briefEl.open || briefEl.classList.contains("hidden")) {
    throw new Error("Expected auto-opened wt-gemma-brief");
  }
  if (findOneByClass(container, "wt-gemma-runtime-badge").textContent !== "LiteRT Ready") {
    throw new Error("Expected LiteRT Ready badge");
  }
  if (!allText(briefEl).includes("Restart agyis-sync.service")) {
    throw new Error("Missing operator_coaching in brief");
  }
  const recRows = findAllByClass(container, "wt-gemma-rec-row");
  if (recRows.length !== 3) {
    throw new Error("Expected max 3 recommendations, got " + recRows.length);
  }
  if (findAllByClass(container, "wt-rec-heal-tag").length !== 2) {
    throw new Error("Expected 2 Auto-Heal recommendation tags");
  }
  if (findOneByClass(container, "wt-gemma-setup")) {
    throw new Error("Setup hint must not render when litert_ready is true");
  }

  // 2) Per-item item_hints
  const hints = findAllByClass(container, "wt-triage-hint").map((n) => n.textContent);
  if (hints.length !== 2 || !hints[0].includes("journalctl --user -u agyis-sync.service")) {
    throw new Error("Unexpected per-item hints: " + JSON.stringify(hints));
  }

  // 3) Eligible Auto-Heal pills & Copy Heal CLI ONLY for non-dispatched health/env P0 items (never repo/thread/dispatched)
  const eligiblePills = findAllByClass(container, "wt-eligible-pill");
  const copyBtns = findAllByClass(container, "wt-cli-copy-btn");
  if (eligiblePills.length !== 2 || copyBtns.length !== 2) {
    throw new Error("Expected 2 Auto-Heal Eligible pills and 2 Copy Heal CLI buttons, got " + eligiblePills.length + "/" + copyBtns.length);
  }
  const firstCopy = copyBtns[0];
  if (!firstCopy.title.includes("--send")) {
    throw new Error("Copy Heal CLI tooltip must mention --send: " + firstCopy.title);
  }
  firstCopy.dispatch("click", {});
  await Promise.resolve();
  if (copiedTexts[0] !== "agyis crosstalk autoheal --item env:systemd_failed:agyis-sync.service --dry-run") {
    throw new Error("Unexpected copied CLI command: " + JSON.stringify(copiedTexts));
  }
  if (firstCopy.textContent !== "Copied!") {
    throw new Error("Expected Copied! flash on Copy Heal CLI button");
  }
  if (fetchCalls.some((c) => c.method !== "GET")) {
    throw new Error("Read-only hud_fleet.js must never perform non-GET requests");
  }

  // 4) Fallback heuristic mode with setup_hint + local_openai mode
  const fallbackState = JSON.parse(JSON.stringify(FIXTURE));
  fallbackState.macro.backend = "heuristic";
  fallbackState.macro.runtime_status = {
    litert_ready: false,
    local_openai_ready: false,
    active_backend: "heuristic",
    model: "heuristic-v2",
    setup_hint: "Install litert-lm for Gemma 4 26B local inference"
  };
  window.AgyisHudFleet.renderState(container, fallbackState);
  if (findOneByClass(container, "wt-engine-pill").textContent !== "Local $0") {
    throw new Error("Expected Local $0 for heuristic backend");
  }
  if (findOneByClass(container, "wt-gemma-runtime-badge").textContent !== "Deterministic $0") {
    throw new Error("Expected Deterministic $0 runtime badge");
  }
  const setupEl = findOneByClass(container, "wt-gemma-setup");
  if (!setupEl || !setupEl.textContent.includes("litert-lm")) {
    throw new Error("Expected setup_hint when neither litert nor local_openai is ready");
  }

  const localOaiState = JSON.parse(JSON.stringify(FIXTURE));
  localOaiState.macro.backend = "local_openai";
  localOaiState.macro.runtime_status = {
    litert_ready: false,
    local_openai_ready: true,
    active_backend: "local_openai",
    model: "gemma4:26b",
    setup_hint: ""
  };
  window.AgyisHudFleet.renderState(container, localOaiState);
  if (findOneByClass(container, "wt-engine-pill").textContent !== "Gemma Local · $0") {
    throw new Error("Expected Gemma Local · $0 for local_openai backend");
  }
  if (findOneByClass(container, "wt-gemma-runtime-badge").textContent !== "Local OpenAI Ready") {
    throw new Error("Expected Local OpenAI Ready badge");
  }

  const gapiState = JSON.parse(JSON.stringify(FIXTURE));
  gapiState.macro.backend = "gemini_api";
  gapiState.macro.runtime_status = {
    litert_ready: false,
    local_openai_ready: false,
    active_backend: "heuristic",
    model: "heuristic-v2",
    setup_hint: "pip install google-antigravity litert-lm"
  };
  window.AgyisHudFleet.renderState(container, gapiState);
  if (findOneByClass(container, "wt-engine-pill").textContent !== "Gemma API · $0 Free") {
    throw new Error("Expected Gemma API · $0 Free for gemini_api backend");
  }
  if (findOneByClass(container, "wt-gemma-runtime-badge").textContent !== "Gemini API Free") {
    throw new Error("Expected Gemini API Free badge");
  }
  if (findOneByClass(container, "wt-gemma-setup")) {
    throw new Error("Expected no local LiteRT setup hint when backend is gemini_api");
  }

  console.log("HUD_FLEET_GEMMA_CLI_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("HUD_FLEET_GEMMA_CLI_OK", proc.stdout)

    def test_mcp_app_hud_autoheal_controls_and_gemma_brief(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify mcp_app_hud.html runtime behavior")
        assert node_bin is not None

        html = _read_asset("mcp_app_hud.html")
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        self.assertIsNotNone(match)
        assert match is not None

        fixture = _sample_watchtower_fixture()
        fixture["dispatches"] = {"mode": "dry_run", "cooldown_s": 7200, "max_daily_per_id": 3, "records": []}
        fixture["items"] = [
            {
                "id": "env:systemd_failed:agyis-sync.service",
                "kind": "env",
                "tier": "p0",
                "badge": "P0 · ENV",
                "title": "systemd service failed: agyis-sync.service",
                "sub": "Critical user daemon failed",
                "age_s": 10,
                "age": "10s",
                "href": "",
                "remediation": {"eligible": True},
            },
            {
                "id": "health:telemetry_lag",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALTH",
                "title": "telemetry.db lag",
                "sub": "Behind by 2h",
                "age_s": 7200,
                "age": "2h00m",
                "href": "",
                "dispatch": {"status": "DRY_RUN"},
                "remediation": {"eligible": True},
            },
            {
                "id": "health:already_healing",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALING",
                "title": "Already healing item",
                "sub": "Dispatched worker running",
                "age_s": 60,
                "age": "1m",
                "href": "",
                "dispatch": {"status": "DISPATCHED", "href": "conversation://deadbeef-1111-2222-3333-444455556666"},
                "remediation": {"eligible": True},
            },
            {
                "id": "repo:dirty-repo",
                "kind": "repo",
                "tier": "p0",
                "badge": "P0 · STALE WIP",
                "title": "~/Dev/demo",
                "sub": "3 dirty files",
                "age_s": 4000,
                "age": "1h06m",
                "href": "file:///workspace/demo",
                "remediation": {"eligible": True},
            },
            {
                "id": "thread:stalled-agent",
                "kind": "thread",
                "tier": "p0",
                "badge": "P0 · STALL",
                "title": "Stalled agent",
                "sub": "Needs review",
                "age_s": 1200,
                "age": "20m",
                "href": "conversation://11112222-3333-4444-5555-666677778888",
                "remediation": {"eligible": True},
            },
            {
                "id": "health:p1-minor",
                "kind": "health",
                "tier": "p1",
                "badge": "P1 · HEALTH",
                "title": "Minor health advisory",
                "sub": "Non-P0",
                "age_s": 120,
                "age": "2m",
                "href": "",
                "remediation": {"eligible": True},
            },
        ]
        fixture["counts"] = {"priority": 6, "p0": 5, "p1": 1, "p2": 0, "retired": 0}
        fixture["macro"] = {
            "tick": 9,
            "verdict": "2 eligible P0s awaiting D6 triage",
            "focus": "autoheal-triage",
            "updated_local": "21:10 +06",
            "updated_ts": 1797347400,
            "backend": "heuristic",
            "model": "heuristic-v2",
            "cost_usd": 0.0,
            "latency_ms": 2,
            "operator_coaching": "",
            "recommendations": [],
            "item_hints": {},
            "runtime_status": {
                "litert_ready": False,
                "local_openai_ready": False,
                "active_backend": "heuristic",
                "model": "heuristic-v2",
                "setup_hint": "Install litert-lm to unlock $0 Gemma 4 26B briefs",
            },
        }

        harness_js = (
            r"""
const FIXTURE = """ + json.dumps(fixture) + r""";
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
  return {
    id,
    tagName: String(tag || "div").toUpperCase(),
    textContent: "",
    value: "",
    title: "",
    href: "",
    disabled: false,
    dataset: {},
    style: { width: "", setProperty() {} },
    classList: makeClassList("hidden"),
    get className() { return _cls; },
    set className(v) { _cls = String(v || ""); this.classList = makeClassList(_cls); },
    get innerHTML() { return _html; },
    set innerHTML(v) { _html = String(v || ""); if (_html === "") this.children = []; },
    children: [],
    appendChild(ch) { this.children.push(ch); return ch; },
    addEventListener(ev, fn) { (listeners["el:" + id + ":" + ev] ||= []).push(fn); (localListeners[ev] ||= []).push(fn); },
    dispatch(ev, payload) { for (const fn of (localListeners[ev] || []).slice()) fn(payload || {}); },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    contains(t) {
      if (t === this) return true;
      for (const ch of this.children) { if (ch && typeof ch.contains === "function" && ch.contains(t)) return true; }
      return false;
    }
  };
}

const tabFleetBtn = makeEl("tab-btn-fleet", "button");
tabFleetBtn.setAttribute("data-tab", "fleet");

Date.now = () => 2000000;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root", "html"),
  getElementById(id) { return (elements[id] ||= makeEl(id, "div")); },
  createElement(tag) { return makeEl("dyn:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1), tag, null); },
  createElementNS(ns, tag) { return makeEl("svg:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1), tag, ns); },
  querySelectorAll(sel) { return sel === ".tab-btn" ? [tabFleetBtn] : []; },
  addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); }
};
""" + match.group(1) + r"""
function walk(node, out) {
  out.push(node);
  for (const ch of node.children || []) walk(ch, out);
  return out;
}
function hostNodes() { return walk(elements["fleet-watchtower-host"], []); }
function findByClass(cls) { return hostNodes().filter((n) => n.classList && n.classList.contains(cls)); }
function flush() { return Promise.resolve().then(() => Promise.resolve()); }

(async () => {
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: { hostCapabilities: {}, hostContext: { theme: "dark" } } } });
  await flush();

  tabFleetBtn.dispatch("click", {});
  await flush();
  const wtCall = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "get_watchtower_state");
  const obsCall = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_observatory");
  onMsg({ data: { jsonrpc: "2.0", id: wtCall.id, result: { structuredContent: FIXTURE } } });
  onMsg({ data: { jsonrpc: "2.0", id: obsCall.id, result: { structuredContent: { dag: { barriers: [], nodes: [] }, subagents: [] } } } });
  await flush();

  // 1) Auto-Heal control bar initial state
  const modePill = findByClass("wt-heal-mode")[0];
  if (!modePill || modePill.textContent !== "Heal: D6 DRY") {
    throw new Error("Expected Heal: D6 DRY pill, got " + (modePill && modePill.textContent));
  }
  const setupTip = findByClass("wt-gemma-setup")[0];
  if (!setupTip || !setupTip.textContent.includes("litert-lm")) {
    throw new Error("Expected setup_hint when litert_ready/local_openai_ready are false");
  }

  // 2) Per-item Dry-Run and Auto-Heal buttons render ONLY on the 2 eligible non-dispatched health/env P0 items
  const rowDryBtns = hostNodes().filter((n) => n.getAttribute("data-wt-dry-run-id"));
  const rowHealBtns = hostNodes().filter((n) => n.getAttribute("data-wt-heal-id"));
  const dryIds = rowDryBtns.map((b) => b.getAttribute("data-wt-dry-run-id"));
  const healIds = rowHealBtns.map((b) => b.getAttribute("data-wt-heal-id"));
  if (dryIds.length !== 2 || healIds.length !== 2) {
    throw new Error("Expected exactly 2 eligible health/env P0 rows with controls, got dry=" + JSON.stringify(dryIds) + " heal=" + JSON.stringify(healIds));
  }
  if (healIds.some((id) => id.startsWith("repo:") || id.startsWith("thread:") || id === "health:p1-minor" || id === "health:already_healing")) {
    throw new Error("Auto-Heal buttons leaked onto ineligible item: " + JSON.stringify(healIds));
  }
  if (findByClass("wt-d6-pill").length !== 1 || findByClass("wt-heal-pill").length !== 1) {
    throw new Error("Expected 1 D6 OK pill and 1 ↗ Heal pill");
  }

  // 3) Control bar D6 Dry-Run + Arm + Pause toggles
  let mark = posted.length;
  hostNodes().find((n) => n.getAttribute("data-heal-action") === "dry_run").dispatch("click", {});
  const dryAllCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal");
  if (!dryAllCall || dryAllCall.params.arguments.action !== "dry_run" || dryAllCall.params.arguments.item_id !== undefined) {
    throw new Error("Bad D6 Dry-Run call: " + JSON.stringify(dryAllCall));
  }
  onMsg({
    data: {
      jsonrpc: "2.0",
      id: dryAllCall.id,
      result: {
        structuredContent: {
          ok: true,
          action: "dry_run",
          report: {
            mode: "dry_run",
            results: [{ id: "env:systemd_failed:agyis-sync.service", action: "DRY_RUN_OK", preflight: { hop: 1, max_hops: 2, secrets_redacted: 0 } }]
          },
          watchtower: FIXTURE
        }
      }
    }
  });
  await flush();
  const fbDry = findByClass("wt-heal-feedback")[0];
  if (!fbDry || !fbDry.textContent.includes("D6 OK: env:systemd_failed:agyis-sync.service (hop 1/2, 0 redacted)")) {
    throw new Error("Unexpected dry-run feedback: " + (fbDry && fbDry.textContent));
  }

  // Arm toggle
  mark = posted.length;
  hostNodes().find((n) => n.getAttribute("data-heal-action") === "arm").dispatch("click", {});
  const armCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal");
  if (!armCall || armCall.params.arguments.action !== "arm") {
    throw new Error("Expected arm action call");
  }
  const armedWt = JSON.parse(JSON.stringify(FIXTURE));
  armedWt.dispatches.mode = "armed";
  onMsg({ data: { jsonrpc: "2.0", id: armCall.id, result: { structuredContent: { ok: true, action: "arm", watchtower: armedWt } } } });
  await flush();
  if (findByClass("wt-heal-mode")[0].textContent !== "Heal: ARMED" || !hostNodes().find((n) => n.getAttribute("data-heal-action") === "disarm")) {
    throw new Error("Arm toggle did not transition UI to ARMED/Disarm");
  }

  // Pause toggle
  mark = posted.length;
  hostNodes().find((n) => n.getAttribute("data-heal-action") === "pause").dispatch("click", {});
  const pauseCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal");
  if (!pauseCall || pauseCall.params.arguments.action !== "pause") {
    throw new Error("Expected pause action call");
  }
  const pausedWt = JSON.parse(JSON.stringify(armedWt));
  pausedWt.dispatches.mode = "paused";
  onMsg({ data: { jsonrpc: "2.0", id: pauseCall.id, result: { structuredContent: { ok: true, action: "pause", watchtower: pausedWt } } } });
  await flush();
  if (findByClass("wt-heal-mode")[0].textContent !== "Heal: PAUSED" || !hostNodes().find((n) => n.getAttribute("data-heal-action") === "resume")) {
    throw new Error("Pause toggle did not transition UI to PAUSED/Resume");
  }

  // 4) Per-item Dry-Run button
  mark = posted.length;
  hostNodes().find((n) => n.getAttribute("data-wt-dry-run-id") === "env:systemd_failed:agyis-sync.service").dispatch("click", {});
  const itemDryCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal");
  if (!itemDryCall || itemDryCall.params.arguments.action !== "dry_run" || itemDryCall.params.arguments.item_id !== "env:systemd_failed:agyis-sync.service") {
    throw new Error("Per-item Dry-Run sent wrong args: " + JSON.stringify(itemDryCall));
  }
  onMsg({ data: { jsonrpc: "2.0", id: itemDryCall.id, result: { structuredContent: { ok: true, action: "dry_run", item_id: "env:systemd_failed:agyis-sync.service", report: { mode: "dry_run", results: [{ id: "env:systemd_failed:agyis-sync.service", action: "DRY_RUN" }] }, watchtower: armedWt } } } });
  await flush();

  // 5) Two-click Auto-Heal confirmation + Cancel + Send
  mark = posted.length;
  const targetHealBtn = hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service");
  if (targetHealBtn.textContent !== "⚡ Auto-Heal") {
    throw new Error("Expected initial ⚡ Auto-Heal button label");
  }
  targetHealBtn.dispatch("click", {});
  if (posted.slice(mark).some((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal")) {
    throw new Error("First click must NOT dispatch autoheal; requires explicit two-click confirmation");
  }
  const confirmBtn = hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service");
  if (!confirmBtn || confirmBtn.textContent !== "Confirm Heal?" || !confirmBtn.classList.contains("is-confirming")) {
    throw new Error("First click did not arm Confirm Heal? state");
  }
  // Cancel resets without calling backend
  const cancelBtn = findByClass("wt-row-btn-cancel")[0];
  cancelBtn.dispatch("click", {});
  if (hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service").textContent !== "⚡ Auto-Heal") {
    throw new Error("Cancel did not reset confirmation state");
  }

  // Click twice to dispatch
  hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service").dispatch("click", {});
  hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service").dispatch("click", {});
  const sendCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "app_watchtower_autoheal");
  if (!sendCall || sendCall.params.arguments.action !== "send" || sendCall.params.arguments.item_id !== "env:systemd_failed:agyis-sync.service") {
    throw new Error("Second click did not dispatch send autoheal: " + JSON.stringify(sendCall));
  }
  const inFlightBtn = hostNodes().find((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service");
  if (!inFlightBtn || inFlightBtn.textContent !== "Healing..." || !inFlightBtn.disabled) {
    throw new Error("Expected disabled Healing... button while in flight");
  }
  const healedWt = JSON.parse(JSON.stringify(armedWt));
  healedWt.items[0].dispatch = { status: "DISPATCHED", conversation_id: "conv-heal-9999", href: "conversation://conv-heal-9999" };
  onMsg({
    data: {
      jsonrpc: "2.0",
      id: sendCall.id,
      result: {
        structuredContent: {
          ok: true,
          action: "send",
          item_id: "env:systemd_failed:agyis-sync.service",
          report: { mode: "send", results: [{ id: "env:systemd_failed:agyis-sync.service", action: "DISPATCHED", conversation_id: "conv-heal-9999" }] },
          watchtower: healedWt
        }
      }
    }
  });
  await flush();
  const fbSend = findByClass("wt-heal-feedback")[0];
  if (!fbSend || !fbSend.textContent.includes("Dispatched -> conversation://conv-heal-9999")) {
    throw new Error("Expected dispatched conversation feedback, got " + (fbSend && fbSend.textContent));
  }
  if (hostNodes().some((n) => n.getAttribute("data-wt-heal-id") === "env:systemd_failed:agyis-sync.service")) {
    throw new Error("Dispatched item should replace Auto-Heal button with ↗ Heal link");
  }
  if (!findByClass("wt-heal-pill").some((a) => a.href === "conversation://conv-heal-9999")) {
    throw new Error("Missing ↗ Heal link for newly dispatched conversation");
  }

  // 6) ✨ Gemma Brief ($0) button calls run_watchtower_brief({ refresh: false }) and renders personalized brief
  mark = posted.length;
  const gemmaBtn = findByClass("wt-gemma-btn")[0];
  if (!gemmaBtn || gemmaBtn.textContent !== "✨ Gemma Brief ($0)") {
    throw new Error("Missing ✨ Gemma Brief ($0) button");
  }
  gemmaBtn.dispatch("click", {});
  const briefCall = posted.slice(mark).find((m) => m.method === "tools/call" && m.params.name === "run_watchtower_brief");
  if (!briefCall || briefCall.params.arguments.refresh !== false) {
    throw new Error("Expected run_watchtower_brief({ refresh: false }), got " + JSON.stringify(briefCall));
  }
  if (findByClass("wt-gemma-btn")[0].textContent !== "Synthesizing...") {
    throw new Error("Expected Synthesizing... button label while in flight");
  }
  const briefedWt = JSON.parse(JSON.stringify(healedWt));
  briefedWt.metrics_24h.total_tokens = 1202200000;
  briefedWt.metrics_24h.total_tokens_m = 1202.2;
  briefedWt.macro = {
    tick: 10,
    verdict: "Auto-heal dispatched; watch telemetry.db lag",
    focus: "telemetry-recovery",
    updated_local: "21:12 +06",
    updated_ts: 1797347520,
    backend: "litert",
    model: "gemma4-26b",
    cost_usd: 0.0,
    latency_ms: 310,
    operator_coaching: "Monitor conv-heal-9999 and verify telemetry.db catches up within 5m.",
    recommendations: [
      { priority: "P0", item_id: "health:telemetry_lag", action: "Verify telemetry.db ingestion after restart", auto_heal_eligible: true },
      { priority: "P1", item_id: "repo:dirty-repo", action: "Checkpoint 3 dirty files in demo repo", auto_heal_eligible: false }
    ],
    item_hints: {
      "health:telemetry_lag": "Gemma hint: check agyis-sync timer offset"
    },
    runtime_status: {
      litert_ready: true,
      local_openai_ready: false,
      active_backend: "litert",
      model: "gemma4-26b",
      setup_hint: ""
    }
  };
  onMsg({ data: { jsonrpc: "2.0", id: briefCall.id, result: { structuredContent: { ok: true, brief: briefedWt.macro, watchtower: briefedWt } } } });
  await flush();

  if (findByClass("wt-engine-pill")[0].textContent !== "Gemma LiteRT · $0") {
    throw new Error("Expected Gemma LiteRT · $0 pill after brief refresh");
  }
  const briefEl = findByClass("wt-gemma-brief")[0];
  if (!briefEl || !briefEl.open || findByClass("wt-gemma-runtime-badge")[0].textContent !== "LiteRT Ready") {
    throw new Error("Expected auto-opened brief with LiteRT Ready badge");
  }
  if (!findByClass("wt-gemma-coaching")[0].textContent.includes("conv-heal-9999")) {
    throw new Error("Missing operator_coaching after brief refresh");
  }
  if (findByClass("wt-gemma-rec-row").length !== 2 || findByClass("wt-rec-heal-tag").length !== 1) {
    throw new Error("Expected 2 recommendations and 1 Auto-Heal tag");
  }
  const hints = findByClass("wt-triage-hint").map((n) => n.textContent);
  if (hints.length !== 1 || !hints[0].includes("agyis-sync timer offset")) {
    throw new Error("Expected per-item Gemma hint on telemetry_lag row, got " + JSON.stringify(hints));
  }
  const tokMiniVals = findByClass("wt-mini-val").map((n) => n.textContent);
  if (!tokMiniVals.includes("1.20B") || tokMiniVals.includes("1202.2M")) {
    throw new Error("Expected Regent Cockpit 24h Tok KPI to roll over to 1.20B, got " + JSON.stringify(tokMiniVals));
  }

  console.log("MCP_AUTOHEAL_GEMMA_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("MCP_AUTOHEAL_GEMMA_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
