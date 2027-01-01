# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic asset, CSP, bridge, and runtime tests for Crimson Regent Cockpit & Watchtower v2."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
import re
import subprocess
import unittest

import pytest

from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration

_MOCK_DOM_JS = json.dumps(str(Path(__file__).resolve().parents[1] / "fixtures" / "mock_dom.js"))

_BANNED_MCP_ASSET_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b"
    r"|Roboto|transition:\s*all|Math\.random|\bfetch\s*\(|localStorage|indexedDB",
    re.IGNORECASE,
)

_BANNED_HEX_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b",
    re.IGNORECASE,
)


def _read_asset(name: str) -> str:
    return importlib.resources.files("harness.gui.assets").joinpath(name).read_text(encoding="utf-8")


class TestRegentCockpitAssets(unittest.TestCase):
    """Contract tests for mcp_app_hud.html, mcp_app_card.html, Watchtower v2, and playback styling."""

    def test_mcp_app_hud_csp_hex_version_and_tabs(self) -> None:
        html = _read_asset("mcp_app_hud.html")
        self.assertIsNone(_BANNED_MCP_ASSET_RE.search(html))
        self.assertNotIn('<script src=', html.lower())
        self.assertNotIn('<link ', html.lower())
        self.assertNotIn("2.1.0", html)
        self.assertIn('data-agyis-version="__AGYIS_VERSION__"', html)
        self.assertIn('version: APP_VERSION', html)
        self.assertIn("var MAX_IN_FLIGHT = 4;", html)
        self.assertIn("var MAX_QUEUE_SIZE = 16;", html)
        self.assertIn("#0b0709", html.lower())
        self.assertIn("#dc143c", html.lower())
        self.assertIn('name="color-scheme"', html)
        self.assertIn("appearance: base-select", html)
        self.assertIn("::picker(select)", html)
        self.assertIn(".hud-select option", html)
        self.assertIn(':root[data-theme="light"]', html)
        self.assertIn("#faf6f7", html.lower())
        self.assertIn("color-mix(in srgb", html)
        self.assertIn("prefers-reduced-motion: reduce", html)
        self.assertIn(":focus-visible", html)
        self.assertIn("function bgLum(", html)
        self.assertIn("MutationObserver", html)
        self.assertIn("Pulse &amp; DAG", html)
        self.assertNotIn("Fleet &amp; DAG", html)
        self.assertIn('data-testid="header-fleet-board-pill"', html)
        self.assertIn(".wt-live-dot.is-live::after", html)
        hud_css = _read_asset("hud_styles.css")
        self.assertIn(".agyis-hud-select option", hud_css)
        self.assertIn(".agyis-hud-select::picker(select)", hud_css)

        for tab in ("trajectory", "re", "mcp", "fleet", "fleet_cloud", "obligations", "policy"):
            self.assertIn(f'data-tab="{tab}"', html)
            self.assertIn(f'data-testid="tab-{tab}"', html)
        self.assertIn("re_artifact", html)
        # Only Trajectory Step Inspector retains innerHTML (zero innerHTML in clearNode / Watchtower panels)
        inner_lines = [ln for ln in html.splitlines() if "innerHTML" in ln]
        self.assertTrue(all("inspectorHuman" in ln or "inspectorDetail" in ln for ln in inner_lines), inner_lines)

        for method in (
            "ui/initialize",
            "ui/notifications/initialized",
            "ui/notifications/host-context-changed",
            "com.google.antigravity/toggle-aux-pane",
            "ui/update-model-context",
            "ui/message",
            "app_save_cockpit_prefs",
            "app_re_overlay_mutate",
            "app_load_re_overlay",
            "app_load_mcp_telemetry",
            "app_load_observatory",
        ):
            self.assertIn(method, html)

    def test_mcp_app_card_csp_and_both_card_types(self) -> None:
        html = _read_asset("mcp_app_card.html")
        self.assertIsNone(_BANNED_MCP_ASSET_RE.search(html))
        self.assertNotIn('<script src=', html.lower())
        self.assertNotIn('<link ', html.lower())
        self.assertNotIn("2.1.0", html)
        self.assertNotIn("innerHTML", html)
        self.assertIn('data-agyis-version="__AGYIS_VERSION__"', html)
        self.assertIn('version: APP_VERSION', html)
        self.assertIn(':root[data-theme="light"]', html)
        self.assertIn("color-mix(in srgb", html)
        self.assertIn("prefers-reduced-motion: reduce", html)
        self.assertIn("mcp_savings", html)
        self.assertIn("obligation_verdict", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("ui/notifications/host-context-changed", html)
        self.assertIn('protocolVersion: "2026-01-26"', html)
        self.assertIn("appCapabilities: {}", html)
        self.assertIn("ui/notifications/size-changed", html)

        node_bin = require_node()
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        assert match is not None
        card_harness = r"""
const posted = [];
const listeners = {};
const elements = {};
const appliedVars = {};
function makeEl(id) {
  return {
    id, textContent: "", innerHTML: "", className: "", dataset: {},
    scrollWidth: 360, scrollHeight: 148,
    style: { setProperty(k, v) { appliedVars[k] = v; } },
    children: [],
    appendChild(ch) { this.children.push(ch); }
  };
}
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag); },
  createTextNode(t) { return { textContent: String(t) }; }
};
""" + match.group(1) + r"""
const onMsg = listeners["win:message"][0];
const initMsg = posted.find((m) => m.method === "ui/initialize");
if (!initMsg || initMsg.params.protocolVersion !== "2026-01-26") {
  throw new Error("Card bad protocolVersion: " + JSON.stringify(initMsg));
}
if (!initMsg.params.appCapabilities || typeof initMsg.params.appCapabilities !== "object" || ("capabilities" in initMsg.params)) {
  throw new Error("Card bad appCapabilities schema: " + JSON.stringify(initMsg.params));
}
onMsg({ data: { jsonrpc: "2.0", id: 77, method: "ping" } });
const pingReply = posted.find((m) => m.id === 77);
if (!pingReply || !pingReply.result || Object.keys(pingReply.result).length !== 0) {
  throw new Error("Card failed ping reply: " + JSON.stringify(pingReply));
}
onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: {
  hostContext: { theme: "dark", styles: { variables: { "--color-ring-primary": "#dc143c" } } }
} } });
if (global.document.documentElement.dataset.theme !== "dark" || appliedVars["--color-ring-primary"] !== "#dc143c") {
  throw new Error("Card failed nested hostContext application");
}
if (!posted.some((m) => m.method === "ui/notifications/initialized")) {
  throw new Error("Card did not send ui/notifications/initialized");
}
onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
  structuredContent: { card_type: "mcp_savings", saved_pct: 42.5, est_tokens_saved: 12000, spills_prevented: 3, top_tools: [{ tool: "grep", saved_pct: 60 }] }
} } });
const sizeMsg = posted.find((m) => m.method === "ui/notifications/size-changed");
if (!sizeMsg || sizeMsg.params.height !== 148 || sizeMsg.params.width !== 360) {
  throw new Error("Card missing size-changed notification: " + JSON.stringify(sizeMsg));
}
console.log("CARD_SEP1865_OK");
"""
        proc = subprocess.run([node_bin, "-e", card_harness], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("CARD_SEP1865_OK", proc.stdout)

    def test_watchtower_v2_assets_routes_and_bounded_cache(self) -> None:
        shell = _read_asset("watchtower_shell.html")
        css = _read_asset("watchtower_v2.css")
        js = _read_asset("watchtower_v2.js")

        for text in (shell, css, js):
            self.assertIsNone(_BANNED_HEX_RE.search(text))

        self.assertIn("/assets/watchtower_v2.css", shell)
        self.assertIn("/assets/watchtower_v2.js", shell)
        self.assertIn('href="/"', shell)
        self.assertNotIn("2.1.0", shell)
        self.assertIn("Pulse &amp; DAG", shell)
        self.assertNotIn("Fleet &amp; DAG", shell)
        self.assertIn("Active Sessions", shell)
        self.assertNotIn("Active Fleet", shell)
        self.assertIn('data-testid="wt-mode-switch"', shell)
        self.assertIn('data-testid="header-fleet-board-pill"', shell)
        self.assertIn("#0b0709", css.lower())
        self.assertIn("#dc143c", css.lower())
        self.assertIn(':root[data-theme="light"]', css)
        self.assertIn("color-mix(in srgb", css)
        self.assertIn("prefers-reduced-motion: reduce", css)
        self.assertIn(":focus-visible", css)
        self.assertIn(".wt-live-dot.is-live::after", css)
        self.assertNotIn("innerHTML", js)
        self.assertIn("MAX_CACHE_ENTRIES", js)
        self.assertIn("responseCache.delete(oldest)", js)

        for route in (
            "/api/watchtower/summary",
            "/api/watchtower/re-overlay",
            "/api/watchtower/mcp-telemetry",
            "/api/watchtower/fleet",
            "/api/watchtower/obligations",
            "/api/watchtower/policy",
        ):
            self.assertIn(route, js)

    def test_playback_shell_and_hud_styles_crimson_tokens(self) -> None:
        shell = _read_asset("playback_shell.html")
        css = _read_asset("hud_styles.css")
        self.assertIn('href="/watchtower"', shell)
        self.assertIn("#0B0709", shell.upper())
        self.assertIn("#DC143C", shell.upper())

        for var_name in (
            "--agyis-bg",
            "--agyis-surface",
            "--agyis-cobalt",
            "--agyis-optical",
            "--agyis-cyan",
            "--agyis-pass",
            "--agyis-warn",
            "--agyis-fail",
        ):
            self.assertIn(var_name, css)
        self.assertIn("#0B0709", css.upper())
        self.assertIn("#DC143C", css.upper())

    def test_mcp_app_hud_runtime_queue_and_aux_pane_fix(self) -> None:
        node_bin = require_node()

        html = _read_asset("mcp_app_hud.html")
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        assert match is not None

        harness_js = r"""
const posted = [];
const listeners = {};
const elements = {};
function makeEl(id) {
  return {
    id, textContent: "", innerHTML: "", value: "", className: "", dataset: {},
    style: { setProperty() {} },
    classList: {
      _s: new Set(["hidden"]),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c, f) { if (f === undefined) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); } else if (f) { this._s.add(c); } else { this._s.delete(c); } },
      contains(c) { return this._s.has(c); }
    },
    children: [],
    appendChild(ch) { this.children.push(ch); },
    addEventListener(ev, fn) { (listeners["el:" + id + ":" + ev] ||= []).push(fn); },
    setAttribute() {}, getAttribute() { return "all"; }
  };
}
let nowMs = 1000000;
Date.now = () => nowMs;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag); },
  querySelectorAll() { return []; }
};
""" + match.group(1) + r"""
(async () => {
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  if (!initMsg || initMsg.params.appInfo.version !== "2.2") {
    throw new Error("Bad appInfo version: " + JSON.stringify(initMsg));
  }
  if (initMsg.params.protocolVersion !== "2026-01-26") {
    throw new Error("Bad protocolVersion: " + initMsg.params.protocolVersion);
  }
  if (!initMsg.params.appCapabilities || typeof initMsg.params.appCapabilities !== "object" || ("capabilities" in initMsg.params)) {
    throw new Error("Bad appCapabilities schema: " + JSON.stringify(initMsg.params));
  }
  onMsg({ data: { jsonrpc: "2.0", id: 901, method: "ping" } });
  const pingReply = posted.find((m) => m.id === 901);
  if (!pingReply || !pingReply.result || Object.keys(pingReply.result).length !== 0) {
    throw new Error("HUD did not reply {} to ping: " + JSON.stringify(pingReply));
  }
  // Host does NOT advertise toggle-aux-pane, only message + updateModelContext;
  // SEP-1865 nests theme + styles.variables inside result.hostContext.
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: {
    hostCapabilities: { message: true, updateModelContext: true },
    hostContext: {
      theme: "dark",
      styles: { variables: { "--color-ring-primary": "#dc143c" } }
    }
  } } });
  await Promise.resolve();
  if (global.document.documentElement.dataset.theme !== "dark") {
    throw new Error("Theme was not applied on ui/initialize from result.hostContext");
  }

  // Send tool-result with transcript_path: btn-open-transcript MUST become visible
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      active_cid: "c1",
      trajectory: { total_steps: 1, transcript_path: "/tmp/t.jsonl", steps: [{ step_index: 0, type: "ASSISTANT", text: "ok" }] }
    }
  } } });
  if (elements["btn-open-transcript"].classList.contains("hidden")) {
    throw new Error("btn-open-transcript stayed hidden despite non-global surface and transcript_path");
  }

  // Fire 6 rapid conversation loads: MAX_IN_FLIGHT=4 must cap in-flight RPCs at 4 (1 refresh already in-flight + 3 new)
  const beforeLen = posted.length;
  const selectEl = elements["convo-select"];
  const onChange = listeners["el:convo-select:change"][0];
  for (let i = 0; i < 6; i++) {
    selectEl.value = "cid-" + i;
    onChange();
  }
  const sentNow = posted.length - beforeLen;
  if (sentNow > 4) {
    throw new Error("Exceeded MAX_IN_FLIGHT=4: sent " + sentNow);
  }
  console.log("COCKPIT_RUNTIME_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("COCKPIT_RUNTIME_OK", proc.stdout)

    def test_wave8b_schema_fixes_obsidian_crimson_and_cdp_parity(self) -> None:
        wt_shell = _read_asset("watchtower_shell.html")
        wt_css = _read_asset("watchtower_v2.css")
        wt_js = _read_asset("watchtower_v2.js")
        mcp_html = _read_asset("mcp_app_hud.html")
        pb_shell = _read_asset("playback_shell.html")
        pb_boot = _read_asset("playback_boot.js")
        hud_css = _read_asset("hud_styles.css")
        hud_utils = _read_asset("hud_utils.js")
        hud_header = _read_asset("hud_header.js")
        hud_tl = _read_asset("hud_timeline.js")

        # Dynamic port badges & dark native controls
        self.assertIn("wt-port-badge", wt_shell)
        self.assertIn("window.location.port", wt_js)
        self.assertIn("agyis-playback-port", pb_shell)
        self.assertIn("global.location.port", pb_boot)
        for css_text in (wt_css, hud_css, pb_shell, mcp_html):
            self.assertIn("color-scheme: dark", css_text)
            self.assertIn("accent-color:", css_text)
            self.assertIn("scrollbar-color:", css_text)

        # Watchtower v2 schema fixes + live RE search + AbortController
        self.assertIn("re-search-input", wt_shell)
        for token in (
            "n.depends_on",
            "dag.barriers",
            "/?id=",
            "obligation_id",
            "verifier_status",
            "data.structs",
            "data.working_set",
            "w.cache_path",
            "renderPricingRefTable",
            "AbortController",
            "&q=",
        ):
            self.assertIn(token, wt_js)

        # MCP App Cockpit schema & UX fixes
        for token in (
            "bd.tool || 0",
            "bd.tool_defs || 0",
            "t.cache_tokens",
            "carbon_3x_surcharge",
            "child_subagent_infos",
            "btn-parent",
            "btn-copy-step-json",
            "sc.prefs.filter_mode",
            "sc.prefs.selected_cid",
            "sc.structs",
            "sc.working_set",
            "w.cache_path",
            "dag.barriers",
            "n.depends_on",
            "item.obligation_id",
            "item.location",
            "item.verifier_status",
        ):
            self.assertIn(token, mcp_html)
        self.assertNotIn("JSON.stringify(sc.pricing_ref", mcp_html)

        # Playback shell deduplicated header, reopen card, wheel zoom & idle TTL port
        self.assertNotIn('id="agyis-playback-convo"', pb_shell)
        self.assertNotIn('id="agyis-playback-reload"', pb_shell)
        self.assertIn("agyis-reopen-card", pb_shell)
        self.assertIn("Reopen Trajectory Debug View", pb_shell)
        self.assertIn("__agyis_on_hud_close", pb_boot)
        self.assertIn("__agyis_on_hud_close", hud_header)
        self.assertIn("agyis-col-exec", hud_css)
        self.assertIn("agyis-col-inv", hud_css)
        self.assertIn('addEventListener("wheel"', hud_tl)
        self.assertIn("__agyis_hud_compute_idle_ttl", hud_utils)

        # Reversible [data-agyis-palette="aegis"] block & permanent Crimson --re-accent lock
        for asset_name in ("mcp_app_hud.html", "watchtower_v2.css", "hud_styles.css"):
            asset_text = _read_asset(asset_name)
            self.assertIn('[data-agyis-palette="aegis"]', asset_text, f"Missing aegis palette block in {asset_name}")
            self.assertIn("--re-accent: #dc143c", asset_text.lower(), f"Missing locked --re-accent in {asset_name}")
            self.assertIn("--re-accent-soft: #fb7185", asset_text.lower(), f"Missing locked --re-accent-soft in {asset_name}")
            for tok in ("#070c17", "#0f172a", "#162238", "#2557ff", "#6390ff"):
                self.assertIn(tok, asset_text.lower(), f"Missing aegis token {tok} in {asset_name}")
        theme_js = _read_asset("hud_theme.js")
        self.assertIn("PALETTES", theme_js)
        self.assertIn('ACTIVE_PALETTE = "xray"', theme_js)
        self.assertIn("RE_ACCENT", theme_js)
        self.assertIn("STEP_TYPE_PALETTE", theme_js)
        for tok in ("#070c17", "#0f172a", "#162238", "#2557ff", "#6390ff"):
            self.assertIn(tok, theme_js.lower(), f"Missing aegis token {tok} in hud_theme.js")

        # Zero stale navy/slate-blue hex leftovers across Playback assets (outside intentional aegis palette block)
        stale_navy_re = re.compile(
            r"#(?:080E1A|10192B|0B1322|162238|1E2C47|283A5E|F4F6FA|9AA8BE|6E7F9B|1B4DFF|5C8AFF|26D0CE|8FB0FF|7DA4FF|101C33|233659|A8C5FF)\b"
            r"|rgba\(\s*(?:4,\s*8,\s*18|27,\s*77,\s*255|92,\s*138,\s*255)\b",
            re.IGNORECASE,
        )
        aegis_css_block_re = re.compile(r'\[data-agyis-palette="aegis"\][^{]*\{[^}]*\}', re.IGNORECASE)
        aegis_js_block_re = re.compile(r"\baegis:\s*\{[^}]*\}", re.IGNORECASE)
        for name in (
            "hud_styles.css",
            "hud_theme.js",
            "hud_header.js",
            "hud_context_bar.js",
            "hud_timeline.js",
            "hud_inspector.js",
            "hud_deck.js",
            "hud_utils.js",
            "playback_boot.js",
            "playback_shell.html",
        ):
            text = _read_asset(name)
            self.assertIsNone(_BANNED_HEX_RE.search(text), f"Banned hex in {name}")
            scrubbed = aegis_css_block_re.sub("", text)
            scrubbed = aegis_js_block_re.sub("", scrubbed)
            self.assertIsNone(stale_navy_re.search(scrubbed), f"Stale navy hex in {name}")

        # Bundle size budget (<950 KiB across assets)
        total_bytes = sum(
            len(_read_asset(name).encode("utf-8"))
            for name in (
                "watchtower_shell.html", "watchtower_v2.css", "watchtower_v2.js",
                "mcp_app_hud.html", "mcp_app_card.html", "playback_shell.html",
                "playback_boot.js", "hud_styles.css", "hud_theme.js",
                "hud_header.js", "hud_context_bar.js", "hud_timeline.js",
                "hud_inspector.js", "hud_deck.js", "hud_utils.js",
                "hud_stream.js", "hud_rpc.js", "hud.js",
            )
        )
        self.assertLess(total_bytes, 950 * 1024, f"GUI asset bundle exceeded 950 KiB: {total_bytes} B")

    def test_mcp_app_hud_runtime_gauges_quota_subagents_and_prefs(self) -> None:
        node_bin = require_node()
        html = _read_asset("mcp_app_hud.html")
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        assert match is not None

        harness_js = (
            f"const __mockDom = require({_MOCK_DOM_JS});\n"
            "const __timers = __mockDom.createFakeTimers();\n"
            "const __flushAsync = async () => { __timers.flushTimers(); await __timers.flushMicrotasks(10); };\n"
            "global.setTimeout = __timers.setTimeout;\n"
            "global.clearTimeout = __timers.clearTimeout;\n"
        ) + r"""
const posted = [];
const listeners = {};
const elements = {};
function makeEl(id) {
  let _html = "";
  const obj = {
    id, textContent: "", value: "", title: "", className: "", dataset: {},
    style: { width: "", setProperty() {} },
    classList: {
      _s: new Set(["hidden"]),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c, f) { if (f === undefined) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); } else if (f) { this._s.add(c); } else { this._s.delete(c); } },
      contains(c) { return this._s.has(c); }
    },
    children: [],
    appendChild(ch) { this.children.push(ch); },
    addEventListener(ev, fn) { (listeners["el:" + id + ":" + ev] ||= []).push(fn); },
    setAttribute() {}, getAttribute() { return "errors"; }
  };
  Object.defineProperty(obj, "innerHTML", {
    get() { return _html; },
    set(v) { _html = String(v); if (_html === "") obj.children = []; }
  });
  return obj;
}
Date.now = () => 1000000;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1)); },
  querySelectorAll() { return []; }
};
""" + match.group(1) + r"""
(async () => {
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  if (!initMsg || initMsg.params.protocolVersion !== "2026-01-26" || !initMsg.params.appCapabilities || ("capabilities" in initMsg.params)) {
    throw new Error("Bad SEP-1865 ui/initialize params: " + JSON.stringify(initMsg));
  }
  // Simulate host rejecting ui/initialize (-32602): defensive fallback MUST still bootstrap conversations!
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, error: { code: -32602, message: "Invalid params" } } });
  await Promise.resolve();
  await Promise.resolve();

  // 1) Cold-start bootstrapCockpit: app_list_conversations returning [Swarm] + [Root]
  // MUST auto-load the [Root] conversation with zero manual clicks and render clean display_title!
  const listMsg = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "app_list_conversations");
  if (!listMsg) {
    throw new Error("Expected app_list_conversations call via bootstrapCockpit fallback");
  }
  onMsg({ data: { jsonrpc: "2.0", id: listMsg.id, result: {
    structuredContent: {
      conversations: [
        { id: "swarm-9999aaaa", kind: "swarm", display_title: "[Swarm] Worker Slice", summary: "Worker Slice" },
        { id: "root-1111bbbb", kind: "root", display_title: "[Root] Main Session", summary: "Main Session" }
      ]
    }
  } } });
  await Promise.resolve();
  await Promise.resolve();
  const autoLoadMsgs = posted.filter((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_trajectory");
  if (autoLoadMsgs.length !== 1 || autoLoadMsgs[0].params.arguments.cid !== "root-1111bbbb") {
    throw new Error("Expected single auto app_load_trajectory for root-1111bbbb, got " + JSON.stringify(autoLoadMsgs));
  }
  // Concurrent identical selection must be deduplicated by inFlightTrajKey
  elements["convo-select"].value = "root-1111bbbb";
  listeners["el:convo-select:change"][0]();
  const afterDupLoadMsgs = posted.filter((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_trajectory");
  if (afterDupLoadMsgs.length !== 1) {
    throw new Error("Expected duplicate in-flight app_load_trajectory to be deduplicated, got " + afterDupLoadMsgs.length);
  }
  const optTexts = elements["convo-select"].children.map((o) => o.textContent);
  if (optTexts[1] !== "[Root] Main Session" || optTexts[1].includes("root-111")) {
    throw new Error("Expected clean display_title without UUID prefix, got " + JSON.stringify(optTexts));
  }
  if (elements["convo-select"].children[1].title !== "root-1111bbbb") {
    throw new Error("Expected opt.title to hold full conversation ID");
  }

  // 2) Semantic multi-color step-tone classification across user, planner, tool, system, error
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      prefs: { filter_mode: "all", selected_cid: "root-1111bbbb" },
      trajectory: {
        total_steps: 5,
        total_tokens: 1000,
        max_context_tokens: 100000,
        utilization_pct: 1.0,
        steps: [
          { step_index: 0, type: "USER_INPUT", text: "hi" },
          { step_index: 1, type: "PLANNER_RESPONSE", text: "thinking" },
          { step_index: 2, type: "RUN_COMMAND", text: "ls" },
          { step_index: 3, type: "SYSTEM_MESSAGE", text: "sys" },
          { step_index: 4, type: "TOOL", status: "error", text: "boom" }
        ]
      }
    }
  } } });
  const cardClasses = elements["timeline-list"].children.map((c) => c.className);
  for (const expectedTone of ["step-tone-user", "step-tone-planner", "step-tone-tool", "step-tone-system", "step-tone-error"]) {
    if (!cardClasses.some((cls) => cls.includes(expectedTone))) {
      throw new Error("Missing semantic step card class " + expectedTone + " in " + JSON.stringify(cardClasses));
    }
  }

  // 3) Gauges, quota, parent/subagent pills, and restored prefs (filter_mode='errors')
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      prefs: { filter_mode: "errors", selected_cid: "pref-cid-1" },
      trajectory: {
        parent_id: "parent-001",
        total_steps: 2,
        total_tokens: 50000,
        max_context_tokens: 100000,
        utilization_pct: 50.0,
        cache_tokens: 20000,
        token_breakdown: { tool: 12000, tool_defs: 8000 },
        quota_estimate: { family: "gemini-4-carbon", pool: "gemini-5h", input_per_m: 1.25, output_per_m: 5.0, carbon_3x_surcharge: true },
        subagents: ["sub-aaa"],
        child_subagent_infos: [{ id: "sub-aaa", name: "Verifier Agent", summary: "Runs checks" }],
        steps: [
          { step_index: 0, type: "ASSISTANT", text: "ok" },
          { step_index: 1, type: "TOOL", status: "error", text: "boom" }
        ]
      }
    }
  } } });

  if (elements["gauge-fill-tools"].style.transform !== "scaleX(0.200)") {
    throw new Error("Expected tools gauge scaleX(0.200), got " + elements["gauge-fill-tools"].style.transform);
  }
  if (elements["gauge-fill-cache"].style.transform !== "scaleX(0.200)") {
    throw new Error("Expected cache gauge scaleX(0.200), got " + elements["gauge-fill-cache"].style.transform);
  }
  // Light theme detection via bgLum when host sends light --background variable without explicit theme
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/host-context-changed", params: {
    styles: { variables: { "--background": "#faf6f7" } }
  } } });
  if (global.document.documentElement.dataset.theme !== "light") {
    throw new Error("bgLum did not detect light theme from --background #faf6f7: " + global.document.documentElement.dataset.theme);
  }
  // Persisting fleet_cloud pref via Alt+5 must NOT coerce to 'fleet'
  const keyListeners = listeners["win:keydown"] || [];
  if (keyListeners.length) {
    keyListeners[0]({ key: "5", altKey: true, ctrlKey: false, metaKey: false, target: null, preventDefault() {} });
    __timers.advanceTimersByTime(350);
    await __timers.flushMicrotasks(10);
    const savePrefMsg = posted.filter((m) => m.method === "tools/call" && m.params && m.params.name === "app_save_cockpit_prefs").slice(-1)[0];
    if (!savePrefMsg || savePrefMsg.params.arguments.active_tab !== "fleet_cloud") {
      throw new Error("Expected fleet_cloud pref save without coercion, got " + JSON.stringify(savePrefMsg));
    }
    if (elements["hud-title"].textContent !== "Watchtower") {
      throw new Error("Expected surface-aware Watchtower title on fleet_cloud tab, got " + elements["hud-title"].textContent);
    }
    if (!elements["hud-header"].classList.contains("is-wt-mode")) {
      throw new Error("Expected is-wt-mode on fleet_cloud tab");
    }
    // Switching back to Trajectory via Alt+1 on global surface must keep #convo-select visible (is-wt-mode=false)
    keyListeners[0]({ key: "1", altKey: true, ctrlKey: false, metaKey: false, target: null, preventDefault() {} });
    if (elements["hud-header"].classList.contains("is-wt-mode")) {
      throw new Error("Expected is-wt-mode cleared on Trajectory tab even on global surface");
    }
  }
  if (!elements["quota-pill"].textContent.includes("gemini-4-carbon") || !elements["quota-pill"].textContent.includes("3x")) {
    throw new Error("Bad quota-pill: " + elements["quota-pill"].textContent);
  }
  if (elements["btn-parent"].classList.contains("hidden")) {
    throw new Error("btn-parent should be visible when parent_id is set");
  }
  const subBtn = elements["subagent-pills"].children[0];
  if (!subBtn || subBtn.textContent !== "Verifier Agent") {
    throw new Error("Expected child subagent button 'Verifier Agent', got " + (subBtn && subBtn.textContent));
  }
  if (!elements["step-summary"].textContent.startsWith("1 shown / 2 total")) {
    throw new Error("Expected restored filter_mode='errors' to show 1/2, got " + elements["step-summary"].textContent);
  }

  // 4) Reverse-chronological checkpoint-bounded lazy loading + human preview + XSS sanitization
  // Reset filter to all
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      active_cid: "rev-cid-1",
      prefs: { filter_mode: "all", selected_cid: "rev-cid-1" },
      trajectory: {
        order: "asc",
        total_steps: 4,
        has_more: false,
        next_offset: 2,
        window_start_index: 99,
        window_end_index: 100,
        window_total_steps: 2,
        loaded_checkpoint_index: 1,
        has_earlier_checkpoint: true,
        prev_checkpoint_index: 0,
        checkpoints: [
          { index: 0, start_index: 50, end_index: 98, step_count: 49 },
          { index: 1, start_index: 99, end_index: 100, step_count: 2 }
        ],
        steps: [
          { step_index: 99, type: "RUN_COMMAND", command: "pytest", exitCode: 0, output: "\u001b[32mPASS\u001b[0m <script>alert(1)</script>" },
          { step_index: 100, type: "USER_INPUT", content: "<USER_REQUEST>Hello <b>world</b></USER_REQUEST><ADDITIONAL_METADATA>meta</ADDITIONAL_METADATA>" }
        ]
      }
    }
  } } });
  const revLabels = elements["timeline-list"].children.map((c) => c.children[0].children[0].textContent);
  if (revLabels[0] !== "#100 USER_INPUT" || revLabels[1] !== "#99 RUN_COMMAND") {
    throw new Error("Expected reverse chronological #100 before #99, got " + JSON.stringify(revLabels));
  }
  if (!elements["scope-pill"].textContent.includes("Latest") || !elements["scope-pill"].textContent.includes("CP 2/2")) {
    throw new Error("Bad scope-pill: " + elements["scope-pill"].textContent);
  }
  // Auto-selected latest step #100 should render sanitized USER_INPUT card + syntax-highlighted JSON
  if (!elements["inspector-human"].innerHTML.includes("tone-user") || elements["inspector-human"].innerHTML.includes("<b>world</b>")) {
    throw new Error("Expected sanitized USER_INPUT human preview, got: " + elements["inspector-human"].innerHTML);
  }
  if (!elements["inspector-detail"].innerHTML.includes('<span style="color: #60A5FA;">')) {
    throw new Error("Expected syntax-highlighted JSON keys in #inspector-detail");
  }
  // Clicking earlier checkpoint button must request order='desc' and checkpoint_index=0
  if (elements["btn-load-earlier-cp"].classList.contains("hidden") || !elements["btn-load-earlier-cp"].textContent.includes("Steps #50")) {
    throw new Error("Expected visible Load earlier checkpoint button, got: " + elements["btn-load-earlier-cp"].textContent);
  }
  const beforeCpCount = posted.length;
  listeners["el:btn-load-earlier-cp:click"][0]();
  const cpReq = posted.slice(beforeCpCount).find((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_trajectory");
  if (!cpReq || cpReq.params.arguments.order !== "desc" || cpReq.params.arguments.checkpoint_index !== 0) {
    throw new Error("Expected loadTrajectory order='desc', checkpoint_index=0, got " + JSON.stringify(cpReq));
  }
  // Clicking step #99 RUN_COMMAND should strip ANSI and escape <script>
  elements["timeline-list"].children[1].children;
  const runCmdClick = listeners["el:" + elements["timeline-list"].children[1].id + ":click"][0];
  runCmdClick();
  const runHtml = elements["inspector-human"].innerHTML;
  if (runHtml.includes("\u001b[") || runHtml.includes("<script>alert(1)</script>") || !runHtml.includes("&lt;script&gt;alert(1)&lt;/script&gt;") || !runHtml.includes("PASS")) {
    throw new Error("Expected ANSI-stripped & escaped RUN_COMMAND preview, got: " + runHtml);
  }
  // Render CHECKPOINT and PLANNER_RESPONSE human previews cleanly
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      active_cid: "rev-cid-cp",
      trajectory: {
        order: "desc",
        total_steps: 2,
        has_earlier_checkpoint: true,
        prev_checkpoint_index: 0,
        steps: [
          { step_index: 2, type: "PLANNER_RESPONSE", content: "All good **now**", thinking: "Checked", total_duration_ms: 1500, thinking_duration_ms: 500, streaming_duration_ms: 1000, idle_ttl_expired: true },
          { step_index: 1, type: "CHECKPOINT", checkpoint_index: 1, cacheReadTokens: 100000, checkpointInputTokens: 20000, sessionSummary: "Compacted summary" }
        ]
      }
    }
  } } });
  const plannerHtml = elements["inspector-human"].innerHTML;
  if (!plannerHtml.includes("TTFT:") || !plannerHtml.includes("IDLE TTL") || !plannerHtml.includes("Thought Process")) {
    throw new Error("Expected rich PLANNER_RESPONSE preview, got: " + plannerHtml);
  }
  listeners["el:" + elements["timeline-list"].children[1].id + ":click"][0]();
  const cpHtml = elements["inspector-human"].innerHTML;
  if (!cpHtml.includes("Compaction Checkpoint #2") || !cpHtml.includes("80% reduction")) {
    throw new Error("Expected rich CHECKPOINT preview, got: " + cpHtml);
  }
  // Check timeline step preview strips raw XML tags
  if (elements["timeline-list"].children[0].children[1].textContent.includes("<USER_REQUEST>")) {
    throw new Error("Step card preview leaked raw XML tag");
  }
  console.log("WAVE8B_RUNTIME_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("WAVE8B_RUNTIME_OK", proc.stdout)

        # DOM-mounted Watchtower v2 renderPricingRefTable verification (Pro + Ultra 20x + 5-tier basis)
        wt_js = _read_asset("watchtower_v2.js")
        wt_harness = (
            f"const __mockDom = require({_MOCK_DOM_JS});\n"
            "const __timers = __mockDom.createFakeTimers();\n"
            "const __flushAsync = async () => { __timers.flushTimers(); await __timers.flushMicrotasks(10); };\n"
            "global.setTimeout = __timers.setTimeout;\n"
            "global.clearTimeout = __timers.clearTimeout;\n"
        ) + r"""
const elements = {};
const listeners = {};
class FakeNode {}
global.Node = FakeNode;
function makeNode(tag, id) {
  const n = Object.assign(new FakeNode(), {
    nodeType: 1, tag, id: id || "", textContent: "", className: "", value: "", checked: false,
    style: {}, children: [], attrs: {},
    classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, toggle(c,f){ if(f) this._s.add(c); else this._s.delete(c); }, contains(c){return this._s.has(c);} },
    appendChild(ch) { this.children.push(ch); return ch; },
    removeChild(ch) { const i = this.children.indexOf(ch); if (i >= 0) this.children.splice(i, 1); },
    get firstChild() { return this.children[0] || null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] || null; },
    addEventListener(ev, fn) { (listeners[(id || tag) + ":" + ev] ||= []).push(fn); }
  });
  return n;
}
function collectText(node) {
  let out = node.textContent || "";
  for (const c of (node.children || [])) out += " | " + collectText(c);
  return out;
}
const mcpTab = makeNode("button", "tab-mcp");
mcpTab.setAttribute("data-tab", "mcp");
global.window = { location: { port: "40624" }, addEventListener() {} };
global.document = {
  getElementById(id) { return (elements[id] ||= makeNode("div", id)); },
  createElement(tag) { return makeNode(tag); },
  querySelectorAll(sel) { return sel === ".wt-tab" ? [mcpTab] : []; }
};
global.fetch = async (url) => ({
  ok: true, status: 200,
  async json() {
    if (String(url).includes("mcp-telemetry")) {
      return {
        available: true, saved_bytes: 120, saved_pct: 50.0, est_tokens_saved: 30, spills_prevented: 1, by_tool: [],
        pricing_ref: {
          paid_pro_gemini_5h_usd: 30, paid_pro_3p_5h_usd: 2.5,
          ultra_20x_gemini_5h_usd: 600, ultra_20x_3p_5h_usd: 25,
          carbon_surcharge_flag: "CARBON_3X_SURCHARGE",
          tiers: [
            { key: "ultra_5x", label: "Google AI Ultra 5x", basis: "inferred", gemini_5h_usd: 150, gemini_weekly_usd: 600, third_party_5h_usd: 12.5, third_party_weekly_usd: 25 },
            { key: "ultra_20x", label: "Google AI Ultra 20x", basis: "", gemini_5h_usd: 600, gemini_weekly_usd: 2400, third_party_5h_usd: 25, third_party_weekly_usd: 50 }
          ],
          models: [{ family: "gemini-4-carbon", input_per_m: 12, output_per_m: 60, surcharge_flag: "CARBON_3X_SURCHARGE" }]
        }
      };
    }
    return { available: false, summary: {}, annotations: [], structs: [], unknowns: [], working_set: [] };
  }
});
""" + wt_js + r"""
(async () => {
  for (const fn of (listeners["tab-mcp:click"] || [])) fn();
  await __flushAsync();
  const txt = collectText(elements["panel-mcp"]);
  for (const req of [
    "Pro Gemini 5h: $30.00",
    "Pro 3P 5h: $2.50",
    "Ultra 20x Gemini 5h: $600.00",
    "Ultra 20x 3P 5h: $25.00",
    "inferred",
    "measured",
    "Google AI Ultra 5x"
  ]) {
    if (!txt.includes(req)) {
      throw new Error("Missing Watchtower pricing_ref token " + req + " in: " + txt);
    }
  }
  console.log("WT_PRICING_DOM_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        wt_proc = subprocess.run(
            [node_bin, "-"],
            input=wt_harness,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5.0,
        )
        self.assertEqual(wt_proc.returncode, 0, wt_proc.stderr or wt_proc.stdout)
        self.assertIn("WT_PRICING_DOM_OK", wt_proc.stdout)

    def test_mcp_app_hud_host_re_artifact_loader_security_dedup_and_ordering(self) -> None:
        node_bin = require_node()

        html = _read_asset("mcp_app_hud.html")
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        assert match is not None

        harness_js = r"""
const posted = [];
const listeners = {};
const elements = {};
function makeEl(id) {
  let _html = "";
  const obj = {
    id, textContent: "", value: "", className: "", dataset: {},
    style: { setProperty() {} },
    classList: {
      _s: new Set(id === "panel-re-artifact" ? ["hidden"] : []),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      toggle(c, f) {
        if (f === undefined) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); }
        else if (f) { this._s.add(c); }
        else { this._s.delete(c); }
      },
      contains(c) { return this._s.has(c); }
    },
    children: [],
    appendChild(ch) { this.children.push(ch); return ch; },
    addEventListener(ev, fn) { (listeners["el:" + id + ":" + ev] ||= []).push(fn); },
    setAttribute() {}, getAttribute() { return "all"; }
  };
  Object.defineProperty(obj, "innerHTML", {
    get() { return _html; },
    set(v) { _html = String(v); if (_html === "") obj.children = []; }
  });
  return obj;
}
function collectText(node) {
  let out = node.textContent || "";
  for (const c of (node.children || [])) out += " | " + collectText(c);
  return out;
}
Date.now = () => 1000000;
global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag + ":" + String(global.__seq = (global.__seq || 0) + 1)); },
  querySelectorAll() { return []; }
};
""" + match.group(1) + r"""
(async () => {
  const flush = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); };
  const onMsg = listeners["win:message"][0];
  const initMsg = posted.find((m) => m.method === "ui/initialize");
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: { hostCapabilities: { updateModelContext: true }, hostContext: { theme: "dark" } } } });
  await flush();

  const listMsg = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "app_list_conversations");
  if (!listMsg) throw new Error("Expected bootstrap app_list_conversations");

  // 1) Activate .rekb via tool-input BEFORE bootstrapCockpit completes; also verify dedup across tool-input + tool-result
  const rekbUri = "antigravity-file://1111-2222/firmware.rekb?v=1#top";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: {
    arguments: { file: { name: "firmware.rekb", resourceUri: rekbUri } }
  } } });
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: { active_tab: "re_artifact", file: { name: "firmware.rekb", resourceUri: rekbUri } }
  } } });
  let reads = posted.filter((m) => m.method === "resources/read");
  if (reads.length !== 1 || reads[0].params.uri !== rekbUri) {
    throw new Error("Expected exactly 1 deduplicated resources/read for rekb, got " + JSON.stringify(reads));
  }

  // Resolve resources/read with text payload
  onMsg({ data: { jsonrpc: "2.0", id: reads[0].id, result: {
    contents: [{ uri: rekbUri, text: JSON.stringify({ symbols: [{ va: "0x1000", name: "boot_main" }] }) }]
  } } });
  await flush();

  // Another tool-result for the already-loaded ruri must NOT fire a duplicate resources/read
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: { active_tab: "re_artifact", file: { name: "firmware.rekb", resourceUri: rekbUri } }
  } } });
  if (posted.filter((m) => m.method === "resources/read").length !== 1) {
    throw new Error("Already-loaded ruri triggered duplicate resources/read");
  }
  const rekbText = collectText(elements["re-artifact-content"]);
  if (!rekbText.includes("boot_main") || elements["panel-re-artifact"].classList.contains("hidden")) {
    throw new Error("Expected rendered .rekb symbol on visible re_artifact panel, got: " + rekbText);
  }
  const rekbStatus = elements["status-line"].textContent;

  // Complete bootstrapCockpit with prefs.active_tab="mcp": MUST preserve re_artifact tab & status line!
  onMsg({ data: { jsonrpc: "2.0", id: listMsg.id, result: {
    structuredContent: {
      prefs: { active_tab: "mcp" },
      conversations: [{ id: "root-1", kind: "root", display_title: "[Root] Main" }]
    }
  } } });
  await flush();
  if (elements["panel-re-artifact"].classList.contains("hidden")) {
    throw new Error("bootstrapCockpit hid panel-re-artifact");
  }
  if (elements["status-line"].textContent !== rekbStatus) {
    throw new Error("bootstrapCockpit overwrote RE artifact status line: " + elements["status-line"].textContent);
  }

  // 2) Base64 blob .ghidramap loading
  const mapUri = "antigravity-file://1111-2222/symbols.ghidramap";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: {
    arguments: { file: { name: "symbols.ghidramap", resourceUri: mapUri } }
  } } });
  reads = posted.filter((m) => m.method === "resources/read");
  if (reads.length !== 2) throw new Error("Expected 2nd resources/read for ghidramap");
  const mapBlob = Buffer.from("# comment\n0x401000\tghidra_entry\tEntry point\n", "utf8").toString("base64");
  onMsg({ data: { jsonrpc: "2.0", id: reads[1].id, result: {
    contents: [{ uri: mapUri, blob: mapBlob }]
  } } });
  await flush();
  const mapText = collectText(elements["re-artifact-content"]);
  if (!mapText.includes("ghidra_entry") || !mapText.includes("ghidramap")) {
    throw new Error("Expected rendered base64 .ghidramap symbol, got: " + mapText);
  }

  // 3) Disallowed & spoofed extension rejections must NOT emit resources/read
  const readCountBeforeBad = posted.filter((m) => m.method === "resources/read").length;
  for (const badFile of [
    { name: "decoy.rekb", resourceUri: "antigravity-file://1111-2222/secrets.json" },
    { name: "decoy.rekb", resourceUri: "antigravity-file://1111-2222/secrets.json?ext=.rekb#.rekb" },
    { name: "mismatch.ghidramap", resourceUri: "antigravity-file://1111-2222/firmware.rekb" },
    { name: "notes.txt", resourceUri: "antigravity-file://1111-2222/notes.txt" },
    { name: "firmware.rekb", resourceUri: "antigravity-file://1111-2222/" }
  ]) {
    onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: badFile } } } });
    if (!elements["status-line"].textContent.includes("rejected")) {
      throw new Error("Expected rejected status for " + JSON.stringify(badFile) + ", got: " + elements["status-line"].textContent);
    }
  }
  if (posted.filter((m) => m.method === "resources/read").length !== readCountBeforeBad) {
    throw new Error("Disallowed/spoofed file triggered resources/read");
  }

  // 4) >512 KiB rejections: multi-byte UTF-8 text, oversized base64 (>699052 chars), and 524289-byte decoded blob (699052 chars)
  const bigTextUri = "antigravity-file://1111-2222/big_utf8.ghidramap";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: { name: "big_utf8.ghidramap", resourceUri: bigTextUri } } } } });
  reads = posted.filter((m) => m.method === "resources/read");
  onMsg({ data: { jsonrpc: "2.0", id: reads[reads.length - 1].id, result: {
    contents: [{ uri: bigTextUri, text: "\u20ac".repeat(200000) }] // 200k chars = 600,000 UTF-8 bytes > 524288
  } } });
  await flush();
  if (!elements["status-line"].textContent.includes("512 KiB")) {
    throw new Error("Expected 512 KiB UTF-8 rejection, got: " + elements["status-line"].textContent);
  }

  const bigB64Uri = "antigravity-file://1111-2222/big_b64.ghidramap";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: { name: "big_b64.ghidramap", resourceUri: bigB64Uri } } } } });
  reads = posted.filter((m) => m.method === "resources/read");
  onMsg({ data: { jsonrpc: "2.0", id: reads[reads.length - 1].id, result: {
    contents: [{ uri: bigB64Uri, blob: "A".repeat(699056) }]
  } } });
  await flush();
  if (!elements["status-line"].textContent.includes("512 KiB")) {
    throw new Error("Expected 512 KiB base64 pre-decode rejection, got: " + elements["status-line"].textContent);
  }

  const edgeBlobUri = "antigravity-file://1111-2222/edge_524289.ghidramap";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: { name: "edge_524289.ghidramap", resourceUri: edgeBlobUri } } } } });
  reads = posted.filter((m) => m.method === "resources/read");
  const blob524289 = Buffer.alloc(524289, 0x41).toString("base64");
  if (blob524289.length !== 699052) throw new Error("Unexpected 524289 base64 length: " + blob524289.length);
  onMsg({ data: { jsonrpc: "2.0", id: reads[reads.length - 1].id, result: {
    contents: [{ uri: edgeBlobUri, blob: blob524289 }]
  } } });
  await flush();
  if (!elements["status-line"].textContent.includes("512 KiB")) {
    throw new Error("Expected 524289-byte decoded blob rejection, got: " + elements["status-line"].textContent);
  }

  // 5) Out-of-order response suppression: slow.rekb started first, fast.rekb started & resolved second, then slow.rekb resolves
  const slowUri = "antigravity-file://1111-2222/slow.rekb";
  const fastUri = "antigravity-file://1111-2222/fast.rekb";
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: { name: "slow.rekb", resourceUri: slowUri } } } } });
  const slowReadId = posted.filter((m) => m.method === "resources/read").slice(-1)[0].id;
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-input", params: { arguments: { file: { name: "fast.rekb", resourceUri: fastUri } } } } });
  const fastReadId = posted.filter((m) => m.method === "resources/read").slice(-1)[0].id;

  onMsg({ data: { jsonrpc: "2.0", id: fastReadId, result: {
    contents: [{ uri: fastUri, text: JSON.stringify({ symbols: [{ va: "0x2000", name: "fast_winner" }] }) }]
  } } });
  await flush();
  onMsg({ data: { jsonrpc: "2.0", id: slowReadId, result: {
    contents: [{ uri: slowUri, text: JSON.stringify({ symbols: [{ va: "0x1000", name: "stale_loser" }] }) }]
  } } });
  await flush();
  const orderedText = collectText(elements["re-artifact-content"]);
  if (!orderedText.includes("fast_winner") || orderedText.includes("stale_loser")) {
    throw new Error("Out-of-order response overwrote newer artifact: " + orderedText);
  }

  // 6) handleToolResult with isError=true clears rendered RE artifact and surfaces error
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    isError: true,
    content: [{ type: "text", text: "Unsupported RE artifact extension '.json'" }]
  } } });
  const afterErrText = collectText(elements["re-artifact-content"]);
  if (afterErrText.includes("fast_winner") || !elements["status-line"].textContent.includes("Unsupported RE artifact")) {
    throw new Error("isError tool-result failed to clear stale artifact or surface error: " + afterErrText + " / " + elements["status-line"].textContent);
  }

  console.log("RE_ARTIFACT_HOST_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("RE_ARTIFACT_HOST_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
