# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for ADR-037 Wave 2C Watchtower v2 Regent integration & UI."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from harness.gui.mcp_app_watchtower import (
    build_watchtower_tool_definitions,
    dispatch_watchtower_tool,
)
from harness.regent.state import save_regent_state
from harness.watchtower.engine import _collect_regent_watches, _trim_state_for_cap

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HUD_FLEET_JS = _REPO_ROOT / "harness" / "gui" / "assets" / "hud_fleet.js"


def _mk_tool(
    name: str,
    description: str,
    properties: dict,
    meta: dict,
    *,
    required: list[str] | None = None,
    read_only: bool = True,
) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required or [],
        },
        "annotations": {"readOnlyHint": read_only},
        "_meta": meta,
    }


class _DummyServer:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.workspace_root = str(state_dir)
        self._watchtower_engine = None

    def _effective_brain_dir(self) -> Path:
        return self.state_dir

    def _build_result(self, text: str, structured: dict) -> dict:
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": False,
        }


class TestWatchtowerRegentEngine(unittest.TestCase):
    """Tests read-only Regent watch ingestion, scrubbing, and byte-cap trimming."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_collect_regent_watches_scrubs_secrets_and_paths(self) -> None:
        save_regent_state(
            "cid-alpha-01",
            {
                "target_cid": "cid-alpha-01",
                "mode": "hot_btw",
                "cadence_state": "HOT",
                "autonomy_override": "armed",
                "paused": False,
                "retired": False,
                "ticks_total": 12,
                "ticks_silent": 9,
                "steers_sent": 3,
                "steers_resolved": 2,
                "false_stalls_disproved": 1,
                "last_probe_ts": 1700000001.0,
                "last_steer_summary": "token=sk-1234567890abcdef1234567890abcdef path=/home/alice/repo/a.py",
            },
            state_dir=self.state_dir,
        )
        watches = _collect_regent_watches(self.state_dir)
        self.assertEqual(len(watches), 1)
        w = watches[0]
        self.assertEqual(w["target_cid"], "cid-alpha-01")
        self.assertEqual(w["mode"], "hot_btw")
        self.assertEqual(w["cadence_state"], "HOT")
        self.assertEqual(w["autonomy"], "armed")
        self.assertEqual(w["steers_sent"], 3)
        self.assertEqual(w["ticks_total"], 12)
        self.assertNotIn("sk-1234567890abcdef", w["last_steer_summary"])

    def test_trim_state_for_cap_trims_regent_watches(self) -> None:
        state = {
            "items": [],
            "dispatches": {"records": []},
            "regent_watches": [
                {"target_cid": f"cid-{i}", "last_steer_summary": "x" * 200}
                for i in range(16)
            ],
        }
        trimmed = _trim_state_for_cap(state, max_bytes=300)
        self.assertLess(len(trimmed["regent_watches"]), 16)


class TestWatchtowerRegentMcpTool(unittest.TestCase):
    """Tests app-only MCP tool visibility (zero model tokens) and control actions."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.server = _DummyServer(self.state_dir)
        save_regent_state(
            "cid-ctrl-01",
            {
                "target_cid": "cid-ctrl-01",
                "mode": "cold_sovereign",
                "autonomy_override": "advisory",
                "steers_sent": 1,
                "ticks_total": 4,
                "last_steer_summary": "secret=sk-1234567890abcdef1234567890abcdef",
            },
            state_dir=self.state_dir,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_app_regent_control_is_app_only_and_flag_gated(self) -> None:
        app_meta = {"ui": {"visibility": ["app"]}}
        vis_both = {"ui": {"visibility": ["model", "app"]}}

        with mock.patch("harness.gui.mcp_app_watchtower.is_feature_enabled", return_value=True):
            tools_on = build_watchtower_tool_definitions(app_meta, vis_both, _mk_tool)
        regent_tools = [t for t in tools_on if t["name"] == "app_regent_control"]
        self.assertEqual(len(regent_tools), 1)
        self.assertEqual(regent_tools[0]["_meta"]["ui"]["visibility"], ["app"])
        self.assertEqual(regent_tools[0]["inputSchema"]["required"], ["target_cid", "action"])
        self.assertEqual(
            regent_tools[0]["inputSchema"]["properties"]["action"]["enum"],
            ["arm", "disarm", "pause", "resume", "retire"],
        )

        with mock.patch("harness.gui.mcp_app_watchtower.is_feature_enabled", return_value=False):
            tools_off = build_watchtower_tool_definitions(app_meta, vis_both, _mk_tool)
        self.assertFalse(any(t["name"] == "app_regent_control" for t in tools_off))

    def test_dispatch_all_control_actions(self) -> None:
        tool_err = lambda msg: {"content": [{"type": "text", "text": msg}], "isError": True}
        for action in ("arm", "pause", "resume", "disarm", "retire"):
            with self.subTest(action=action):
                res = dispatch_watchtower_tool(
                    self.server,
                    "app_regent_control",
                    {"target_cid": "cid-ctrl-01", "action": action, "note": "ui test"},
                    max_tool_result_bytes=920 * 1024,
                    tool_error=tool_err,
                )
                self.assertFalse(res["isError"])
                sc = res["structuredContent"]
                self.assertTrue(sc["ok"])
                self.assertEqual(sc["action"], action)
                self.assertTrue(sc["regent_watches"])
                w = sc["regent_watches"][0]
                self.assertNotIn("state", w)
                self.assertEqual(w["mode"], "cold_sovereign")
                self.assertIn("autonomy", w)
                self.assertEqual(w["steers_sent"], 1)
                self.assertEqual(w["ticks_total"], 4)
                self.assertNotIn("sk-1234567890abcdef", w["last_steer_summary"])


class TestHudFleetRegentUiStatic(unittest.TestCase):
    """Tests CSP safety (zero innerHTML/onclick) and Regent card markers in hud_fleet.js."""

    def test_hud_fleet_js_csp_and_regent_controls(self) -> None:
        src = _HUD_FLEET_JS.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", src)
        self.assertNotIn("outerHTML", src)
        self.assertNotIn("insertAdjacentHTML", src)
        self.assertIsNone(re.search(r"\bonclick\s*=", src, re.I))
        for token in (
            "renderRegentWatches",
            "Regent Watches",
            "Hot /btw",
            "Cold Sovereign",
            "app_regent_control",
            "agyis regent ",
            "steers/ticks",
        ):
            self.assertIn(token, src)
        self.assertNotIn('" --target "', src)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node is required to verify live renderRegentWatches DOM execution")
        script = r"""
const fs = require("fs");
function makeClassList() {
  const s = new Set();
  return {
    add: (...xs) => xs.forEach((x) => s.add(x)),
    remove: (...xs) => xs.forEach((x) => s.delete(x)),
    contains: (x) => s.has(x),
    toggle: (x, force) => {
      if (force === undefined) { if (s.has(x)) { s.delete(x); return false; } s.add(x); return true; }
      if (force) s.add(x); else s.delete(x);
      return !!force;
    },
  };
}
function makeNode(tag, text) {
  const attrs = {};
  const listeners = {};
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    type: "",
    title: "",
    _text: text == null ? "" : String(text),
    children: [],
    classList: makeClassList(),
    setAttribute: (k, v) => { attrs[k] = String(v); },
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    appendChild: (c) => { el.children.push(c); return c; },
    addEventListener: (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); },
    removeEventListener: () => {},
    querySelector: () => null,
    contains: (t) => t === el || el.children.some((c) => c && c.contains && c.contains(t)),
    get textContent() { return el.children.length ? el.children.map((c) => c.textContent).join("") : el._text; },
    set textContent(v) { el.children = []; el._text = v == null ? "" : String(v); },
    get firstChild() { return el.children[0] || null; },
    removeChild: (c) => { el.children = el.children.filter((x) => x !== c); },
  };
  return el;
}
global.document = {
  createElement: (tag) => makeNode(tag, ""),
  createTextNode: (t) => makeNode("#text", t),
  addEventListener: () => {},
  removeEventListener: () => {},
};
global.window = {
  addEventListener: () => {},
  removeEventListener: () => {},
  navigator: {},
};
const src = fs.readFileSync(process.argv[1], "utf8");
eval(src);
const container = makeNode("div", "");
const state = {
  counts: { priority: 0 },
  macro: { tick: 1, verdict: "ok" },
  regent_watches: [
    {
      target_cid: "cid-alpha-1234567890",
      mode: "hot_btw",
      cadence_state: "HOT",
      autonomy: "armed",
      steers_sent: 3,
      ticks_total: 12,
    },
  ],
};
global.AgyisHudFleet.renderState(container, state);
function collect(n, out) {
  out.push({ text: n._text || "", action: n.getAttribute("data-regent-action"), cls: n.className || "" });
  for (const c of n.children || []) collect(c, out);
  return out;
}
const nodes = collect(container, []);
const texts = nodes.map((n) => n.text).filter(Boolean);
const actions = nodes.map((n) => n.action).filter(Boolean);
process.stdout.write(JSON.stringify({ texts, actions }));
"""
        proc = subprocess.run(
            [node_bin, "-e", script, str(_HUD_FLEET_JS)],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        rendered = json.loads(proc.stdout)
        self.assertIn("Regent Watches", rendered["texts"])
        self.assertIn("Hot /btw", rendered["texts"])
        self.assertIn("ARMED", rendered["texts"])
        self.assertIn("3/12 steers/ticks", rendered["texts"])
        self.assertEqual(rendered["actions"], ["arm", "disarm", "pause", "retire"])


if __name__ == "__main__":
    unittest.main()
