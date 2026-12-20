# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic asset, CSP, bridge, and runtime tests for Crimson Regent Cockpit & Watchtower v2."""

from __future__ import annotations

import importlib.resources
import re
import shutil
import subprocess
import unittest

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
        self.assertIn('version: "2.1.0"', html)
        self.assertIn("var MAX_IN_FLIGHT = 4;", html)
        self.assertIn("var MAX_QUEUE_SIZE = 16;", html)
        self.assertIn("#0b0709", html.lower())
        self.assertIn("#dc143c", html.lower())

        for tab in ("trajectory", "re", "mcp", "fleet", "obligations", "policy"):
            self.assertIn(f'data-tab="{tab}"', html)
        self.assertIn("re_artifact", html)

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
        self.assertIn('version: "2.1.0"', html)
        self.assertIn("mcp_savings", html)
        self.assertIn("obligation_verdict", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("ui/notifications/host-context-changed", html)

    def test_watchtower_v2_assets_routes_and_bounded_cache(self) -> None:
        shell = _read_asset("watchtower_shell.html")
        css = _read_asset("watchtower_v2.css")
        js = _read_asset("watchtower_v2.js")

        for text in (shell, css, js):
            self.assertIsNone(_BANNED_HEX_RE.search(text))

        self.assertIn("/assets/watchtower_v2.css", shell)
        self.assertIn("/assets/watchtower_v2.js", shell)
        self.assertIn('href="/"', shell)
        self.assertIn("#0b0709", css.lower())
        self.assertIn("#dc143c", css.lower())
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
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify mcp_app_hud.html runtime behavior")
        assert node_bin is not None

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
  if (!initMsg || initMsg.params.appInfo.version !== "2.1.0") {
    throw new Error("Bad appInfo version");
  }
  // Host does NOT advertise toggle-aux-pane, only message + updateModelContext
  onMsg({ data: { jsonrpc: "2.0", id: initMsg.id, result: {
    theme: "dark",
    hostCapabilities: { message: true, updateModelContext: true },
    styles: { variables: { "--color-ring-primary": "#dc143c" } }
  } } });
  await Promise.resolve();
  if (global.document.documentElement.dataset.theme !== "dark") {
    throw new Error("Theme was not applied on ui/initialize");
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
        proc = subprocess.run([node_bin, "-e", harness_js], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("COCKPIT_RUNTIME_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
