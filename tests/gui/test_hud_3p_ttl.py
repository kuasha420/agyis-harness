# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for zero-token 3P 300s-TTL countdown & fork cold-prefill estimator across metrics, status, and HUD."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
import unittest

import pytest

from harness.commands.status import cmd_status
from harness.trajectory.quota_pricing import estimate_call_cost_usd
from harness.watchtower.metrics import (
    THIRD_PARTY_CACHE_TTL_S,
    compute_3p_cache_ttl,
    estimate_fork_cold_prefill,
)
from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration

GUI_ASSETS = Path(__file__).resolve().parents[2] / "harness" / "gui" / "assets"


class TestHudAndWatchtower3pTtl(unittest.TestCase):
    """Verifies Python + JS parity for 3P 300s-TTL pills, fork cold-prefill $, CLI status, and PSL-INV-007 cleanup."""

    def test_compute_3p_cache_ttl_claude_vs_gemini(self) -> None:
        self.assertIsNone(compute_3p_cache_ttl("gemini-4-neon", 1000.0, 1050.0, 100_000))
        self.assertIsNone(compute_3p_cache_ttl("gemini-helium", 1000.0, 1400.0, 100_000))
        self.assertIsNone(compute_3p_cache_ttl("", 1000.0, 1050.0, 100_000))
        self.assertIsNone(compute_3p_cache_ttl("claude-sonnet-5-5", None, 1050.0, 100_000))

        warm = compute_3p_cache_ttl("claude-sonnet-5-5", 1000.0, 1048.0, 100_000)
        self.assertIsNotNone(warm)
        self.assertTrue(warm["active"])
        self.assertEqual(warm["ttl_seconds"], THIRD_PARTY_CACHE_TTL_S)
        self.assertFalse(warm["is_cold"])
        self.assertEqual(warm["state"], "warm")
        self.assertEqual(warm["countdown"], "04:12")
        self.assertEqual(warm["label"], "3P CACHE 04:12")

        warn = compute_3p_cache_ttl("claude-sonnet-5-5", 1000.0, 1260.0, 100_000)
        self.assertIsNotNone(warn)
        self.assertEqual(warn["state"], "warning")
        self.assertEqual(warn["label"], "3P CACHE 00:40")

        cold_sonnet = compute_3p_cache_ttl("claude-sonnet-5-5", 1000.0, 1301.0, 100_000)
        self.assertIsNotNone(cold_sonnet)
        self.assertTrue(cold_sonnet["is_cold"])
        self.assertEqual(cold_sonnet["state"], "cold")
        self.assertEqual(cold_sonnet["countdown"], "00:00")
        self.assertAlmostEqual(cold_sonnet["rewrite_delta_usd"], 0.24, places=4)
        self.assertEqual(cold_sonnet["label"], "COLD (+$0.24 rewrite)")

        cold_opus = compute_3p_cache_ttl("claude-opus-5-5", 1000.0, 1305.0, 100_000)
        self.assertIsNotNone(cold_opus)
        self.assertAlmostEqual(cold_opus["rewrite_delta_usd"], 0.48, places=4)
        self.assertEqual(cold_opus["label"], "COLD (+$0.48 rewrite)")

    def test_estimate_fork_cold_prefill_matches_quota_pricing(self) -> None:
        for model_id in ("gemini-4-neon", "gemini-4-carbon", "claude-sonnet-5-5", "claude-opus-5-5"):
            est = estimate_fork_cold_prefill(model_id, 200_000)
            expected_cold = round(estimate_call_cost_usd(model_id, 200_000, 0, 0, 0), 4)
            expected_warm = round(estimate_call_cost_usd(model_id, 0, 200_000, 0, 0), 4)
            self.assertEqual(est["inherited_cache_pct"], 0.0)
            self.assertEqual(est["cold_prefill_tokens"], 200_000)
            self.assertEqual(est["cold_cost_usd"], expected_cold)
            self.assertEqual(est["warm_cost_usd"], expected_warm)
            self.assertEqual(est["extra_cost_usd"], round(expected_cold - expected_warm, 4))
            self.assertIn("0% KV cache", est["warning"])

        zero_est = estimate_fork_cold_prefill("gemini-4-neon", 0)
        self.assertEqual(zero_est["cold_cost_usd"], 0.0)
        self.assertEqual(zero_est["warning"], "")

    def test_status_cli_exposes_3p_ttl_and_fork_estimator_for_claude_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            conv_dir = root / "conversations"
            conv_dir.mkdir()
            cid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
            db_path = conv_dir / f"{cid}.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, step_data TEXT, metadata BLOB)")
            conn.execute(
                "INSERT INTO steps VALUES (0, 15, ?, ?)",
                (
                    json.dumps({"model": "claude-sonnet-5-5", "input_tokens": 100000}),
                    json.dumps({"model": "claude-sonnet-5-5", "input_tokens": 100000, "cache_read_tokens": 0}),
                ),
            )
            conn.commit()
            conn.close()
            # Backdate mtime by 320s so 3P TTL is guaranteed COLD
            old_t = time.time() - 320.0
            os.utime(db_path, (old_t, old_t))

            env_keys = (
                "AGYIS_CONVERSATIONS_DIR",
                "CONVERSATION_ID",
                "ANTIGRAVITY_CONVERSATION_ID",
                "AGYIS_CONVERSATION_ID",
                "ANTIGRAVITY_APP_DATA_DIR",
                "AGYIS_HARNESS_STATE_DIR",
            )
            old_env = {k: os.environ.get(k) for k in env_keys}
            try:
                os.environ["AGYIS_CONVERSATIONS_DIR"] = str(conv_dir)
                os.environ["CONVERSATION_ID"] = cid
                os.environ["ANTIGRAVITY_CONVERSATION_ID"] = cid
                os.environ["AGYIS_CONVERSATION_ID"] = cid
                os.environ["ANTIGRAVITY_APP_DATA_DIR"] = str(root)
                os.environ["AGYIS_HARNESS_STATE_DIR"] = str(root / "state")

                buf_json = io.StringIO()
                with contextlib.redirect_stdout(buf_json):
                    rc = cmd_status(argparse.Namespace(json=True, widget=False, workspace_dir=root))
                self.assertEqual(rc, 0)
                data = json.loads(buf_json.getvalue())
                self.assertIsNotNone(data["cache_ttl_3p"])
                self.assertTrue(data["cache_ttl_3p"]["is_cold"])
                self.assertIn("COLD (+$", data["cache_ttl_3p"]["label"])
                self.assertIsNotNone(data["fork_cold_prefill"])
                self.assertEqual(data["fork_cold_prefill"]["inherited_cache_pct"], 0.0)

                buf_txt = io.StringIO()
                with contextlib.redirect_stdout(buf_txt):
                    rc_txt = cmd_status(argparse.Namespace(json=False, widget=False, workspace_dir=root))
                self.assertEqual(rc_txt, 0)
                out_txt = buf_txt.getvalue()
                self.assertIn("3P Cache TTL:", out_txt)
                self.assertIn("COLD (+$", out_txt)
                self.assertIn("Fork Cold Est:", out_txt)
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_hud_context_bar_js_renders_3p_ttl_fork_pills_and_cleans_timers(self) -> None:
        ctx_bar_path = GUI_ASSETS / "hud_context_bar.js"
        hud_js_path = GUI_ASSETS / "hud.js"
        # Bundle size cap check: keep hud_context_bar.js compact (<48 KiB)
        self.assertLess(ctx_bar_path.stat().st_size, 48 * 1024)
        self.assertIn("stopTtlTimer", hud_js_path.read_text(encoding="utf-8"))

        driver = r"""
const fs = require("fs");
const vm = require("vm");
const ctxPath = process.argv[1];
const intervals = [];
const cleared = [];
let nextId = 1;
const ctx = {
    window: {},
    document: { body: { contains: () => true } },
    console, Date, Math, JSON, Number, String, Boolean, Array, Object, RegExp, parseInt,
    setInterval(fn, ms) { const id = nextId++; intervals.push({ id, fn, ms }); return id; },
    clearInterval(id) { cleared.push(id); },
};
ctx.global = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(fs.readFileSync(ctxPath, "utf8"), ctx);

const api = ctx.window.__agyis_context_bar || ctx.__agyis_context_bar;
const render = ctx.window.renderContextBar || ctx.renderContextBar;
const bind = ctx.window.bindContextBarEvents || ctx.bindContextBarEvents;

const gemTtl = api.compute3pCacheTtl("gemini-4-neon", 1000, 1100, 100000);
const warmTtl = api.compute3pCacheTtl("claude-sonnet-5-5", 1000, 1048, 100000);
const coldTtl = api.compute3pCacheTtl("claude-sonnet-5-5", 1000, 1305, 100000);
const forkOpus = api.estimateForkColdPrefill("claude-opus-5-5", 100000);

const warmHtml = render(
    { model: "claude-sonnet-5-5", total_tokens: 100000, last_step_epoch_s: 1000, _now_ms: 1048000, checkpoints: [{ start_index: 0, end_index: 0, total_tokens: 100000 }] },
    { activeCheckpointIndex: 0 },
    [],
    { start_index: 0, end_index: 0, total_tokens: 100000 },
    [],
    840000,
    800
);
const coldHtml = render(
    { model: "claude-sonnet-5-5", total_tokens: 100000, last_step_epoch_s: 1000, _now_ms: 1305000, checkpoints: [{ start_index: 0, end_index: 0, total_tokens: 100000 }] },
    { activeCheckpointIndex: 0 },
    [],
    { start_index: 0, end_index: 0, total_tokens: 100000 },
    [],
    840000,
    800
);
const gemHtml = render(
    { model: "gemini-4-neon", total_tokens: 100000, last_step_epoch_s: 1000, _now_ms: 1048000, checkpoints: [{ start_index: 0, end_index: 0, total_tokens: 100000 }] },
    { activeCheckpointIndex: 0 },
    [],
    { start_index: 0, end_index: 0, total_tokens: 100000 },
    [],
    512000,
    800
);

// Verify PSL-INV-007 singleton timer cleanup on re-bind and explicit stopTtlTimer()
const nowSec = Math.floor(Date.now() / 1000);
const fakePill = {
    textContent: "",
    className: "",
    getAttribute(k) {
        if (k === "data-model") return "claude-sonnet-5-5";
        if (k === "data-last-step-s") return String(nowSec - 10);
        if (k === "data-context-tokens") return "100000";
        return "";
    },
};
const fakeHud = {
    querySelector(sel) { return sel === "#agyis-3p-cache-ttl-pill" ? fakePill : null; },
    querySelectorAll() { return []; },
};
bind(fakeHud, {}, {}, [], null, null);
bind(fakeHud, {}, {}, [], null, null);
api.stopTtlTimer();

console.log(JSON.stringify({
    gemTtl,
    warmLabel: warmTtl.label,
    coldLabel: coldTtl.label,
    coldDelta: coldTtl.rewriteDeltaUsd,
    forkOpusCold: forkOpus.coldCostUsd,
    warmHasPill: warmHtml.includes("agyis-3p-cache-ttl-pill") && warmHtml.includes("3P CACHE 04:12"),
    coldHasPill: coldHtml.includes("agyis-3p-cache-ttl-pill") && coldHtml.includes("COLD (+$0.24 rewrite)"),
    warmHasFork: warmHtml.includes("agyis-fork-cost-pill"),
    gemHasNoTtlPill: !gemHtml.includes("agyis-3p-cache-ttl-pill"),
    gemHasForkPill: gemHtml.includes("agyis-fork-cost-pill"),
    intervalsStarted: intervals.length,
    intervalsCleared: cleared.length,
}));
"""
        proc = subprocess.run(
            ["node", "-e", driver, str(ctx_bar_path)],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        out = json.loads(proc.stdout.strip())
        self.assertIsNone(out["gemTtl"])
        self.assertEqual(out["warmLabel"], "3P CACHE 04:12")
        self.assertEqual(out["coldLabel"], "COLD (+$0.24 rewrite)")
        self.assertAlmostEqual(out["coldDelta"], 0.24, places=4)
        self.assertAlmostEqual(out["forkOpusCold"], estimate_call_cost_usd("claude-opus-5-5", 100_000, 0, 0, 0), places=4)
        self.assertTrue(out["warmHasPill"])
        self.assertTrue(out["coldHasPill"])
        self.assertTrue(out["warmHasFork"])
        self.assertTrue(out["gemHasNoTtlPill"])
        self.assertTrue(out["gemHasForkPill"])
        self.assertEqual(out["intervalsStarted"], 2)
        self.assertEqual(out["intervalsCleared"], 2)

    def test_hud_css_pills_wcag_aa_contrast_and_wrap_guards(self) -> None:
        css = (GUI_ASSETS / "hud_styles.css").read_text(encoding="utf-8")
        ctx_js = (GUI_ASSETS / "hud_context_bar.js").read_text(encoding="utf-8")
        theme_js = (GUI_ASSETS / "hud_theme.js").read_text(encoding="utf-8")
        hud_js = (GUI_ASSETS / "hud.js").read_text(encoding="utf-8")
        mcp_html = (GUI_ASSETS / "mcp_app_hud.html").read_text(encoding="utf-8")

        # Line & bundle budgets (AFF <=800L per module, <920 KiB total GUI assets)
        for name, text in (
            ("hud_styles.css", css),
            ("hud_context_bar.js", ctx_js),
            ("hud_theme.js", theme_js),
            ("hud.js", hud_js),
        ):
            self.assertLessEqual(len(text.splitlines()), 800, f"{name} exceeded 800 lines")
        gui_bytes = sum(p.stat().st_size for p in GUI_ASSETS.iterdir() if p.is_file())
        self.assertLess(gui_bytes, 920 * 1024)

        # Pure DOM tooltip: zero .innerHTML in hud_context_bar.js
        self.assertNotIn(".innerHTML", ctx_js)
        self.assertIn("LIGHT_PALETTES", theme_js)

        # Wrap/overflow guards & responsive narrow-pane fallback
        self.assertIn(".agyis-context-header", css)
        self.assertIn(".agyis-context-title-group", css)
        self.assertIn(".agyis-context-stats", css)
        self.assertIn("max-width: min(400px, calc(100% - 28px))", css)
        self.assertIn("@media (max-width: 760px)", css)
        stats_block = re.search(r"\.agyis-context-stats\s*\{([^}]+)\}", css)
        self.assertIsNotNone(stats_block)
        assert stats_block is not None
        self.assertIn("flex-wrap: wrap", stats_block.group(1))
        self.assertNotIn("white-space: nowrap", stats_block.group(1))

        # All 8 pill classes defined and wired to CSS variables for Dark + Light themes
        for variant in ("cobalt", "purple", "blue", "amber", "green", "teal", "red", "zinc"):
            self.assertIn(f".agyis-hud-pill-{variant}", css)
            self.assertIn(f"--agyis-pill-{variant}-fg:", css)
            self.assertIn(f"--agyis-pill-{variant}-bg:", css)

        def _hex_rgb(h: str) -> tuple[float, float, float]:
            s = h.lstrip("#")
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))

        def _parse_rgba(s: str) -> tuple[float, float, float, float]:
            m = re.match(r"rgba\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", s)
            assert m is not None, f"Unexpected rgba: {s}"
            return (float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))

        def _rel_lum(rgb: tuple[float, float, float]) -> float:
            vals = []
            for ch in rgb:
                c = ch / 255.0
                vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
            return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

        def _contrast(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
            l1, l2 = _rel_lum(fg), _rel_lum(bg)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        def _extract_block(pattern: str, source: str) -> str:
            m = re.search(pattern, source, re.S)
            self.assertIsNotNone(m, f"Missing CSS block: {pattern}")
            assert m is not None
            return m.group(1)

        dark_block = _extract_block(r"#agyis-trajectory-hud\s*\{([^}]+)\}", css)
        light_block = _extract_block(r':root\[data-theme="light"\]\s+#agyis-trajectory-hud[^{]*\{([^}]+)\}', css)
        for theme_name, block, surface_hex in (("dark", dark_block, "#130C10"), ("light", light_block, "#FFFFFF")):
            surf = _hex_rgb(surface_hex)
            for variant in ("purple", "blue", "amber", "green", "teal", "red", "zinc"):
                fg_m = re.search(rf"--agyis-pill-{variant}-fg:\s*(#[0-9a-fA-F]{{6}})", block)
                bg_m = re.search(rf"--agyis-pill-{variant}-bg:\s*(rgba\([^)]+\))", block)
                self.assertIsNotNone(fg_m, f"Missing {theme_name} fg for {variant}")
                self.assertIsNotNone(bg_m, f"Missing {theme_name} bg for {variant}")
                assert fg_m is not None and bg_m is not None
                fg = _hex_rgb(fg_m.group(1))
                br, bg_g, bb, ba = _parse_rgba(bg_m.group(1))
                eff_bg = (br * ba + surf[0] * (1 - ba), bg_g * ba + surf[1] * (1 - ba), bb * ba + surf[2] * (1 - ba))
                ratio = _contrast(fg, eff_bg)
                self.assertGreaterEqual(ratio, 4.5, f"{theme_name} pill-{variant} failed WCAG AA: {ratio:.2f}")

        # Host-cascade isolation (Tailwind Preflight & .dark/.light button/select overrides) + Light selectors
        self.assertIn("font-size: 12px;", css)
        self.assertIn("#agyis-trajectory-hud svg", css)
        self.assertIn("#agyis-trajectory-hud .agyis-hud-btn", css)
        self.assertIn("#agyis-trajectory-hud .agyis-hud-select", css)
        self.assertIn("#agyis-trajectory-hud .agyis-hud-pill", css)
        self.assertIn("html.light #agyis-trajectory-hud", css)
        self.assertIn("syncHudHostTheme", hud_js)
        self.assertIn("_hostThemeObserver.disconnect()", hud_js)
        self.assertIn("--color-background-tertiary", mcp_html)

        # MCP App HUD Dark (Crimson/Antigravity/Nord) & Light (Crimson/Antigravity/Catppuccin) pill contrast >= 4.5
        mcp_dark = _extract_block(r":root\s*\{([^}]+)\}", mcp_html)
        mcp_light = _extract_block(r':root\[data-theme="light"\]\s*\{([^}]+)\}', mcp_html)
        def _mix(a: tuple[float, float, float], b: tuple[float, float, float], p: float) -> tuple[float, float, float]:
            return (a[0] * p + b[0] * (1 - p), a[1] * p + b[1] * (1 - p), a[2] * p + b[2] * (1 - p))

        for host_hex in ("#0B0709", "#1E1F22", "#2E3440"):
            pill_base = _mix(_hex_rgb(host_hex), _hex_rgb("#060406"), 0.75)
            for var_name in ("--accent-green", "--accent-amber", "--accent-danger", "--accent-info"):
                m = re.search(rf"{re.escape(var_name)}:\s*(#[0-9a-fA-F]{{6}})", mcp_dark)
                self.assertIsNotNone(m)
                assert m is not None
                fg = _hex_rgb(m.group(1))
                eff = _mix(fg, pill_base, 0.14)
                self.assertGreaterEqual(_contrast(fg, eff), 4.5, f"mcp_app_hud dark {host_hex} {var_name} failed WCAG AA")

        for host_hex in ("#FFFFFF", "#F3F4F6", "#E6E9EF"):
            pill_base = _mix(_hex_rgb(host_hex), _hex_rgb("#FFFFFF"), 0.35)
            for var_name in ("--accent-green", "--accent-amber", "--accent-danger", "--accent-info"):
                m = re.search(rf"{re.escape(var_name)}:\s*(#[0-9a-fA-F]{{6}})", mcp_light)
                self.assertIsNotNone(m)
                assert m is not None
                fg = _hex_rgb(m.group(1))
                eff = _mix(fg, pill_base, 0.11)
                self.assertGreaterEqual(_contrast(fg, eff), 4.5, f"mcp_app_hud light {host_hex} {var_name} failed WCAG AA")

    def test_hud_3p_ttl_live_transitions_tooltip_xss_and_reinject_timer(self) -> None:
        ctx_bar_path = GUI_ASSETS / "hud_context_bar.js"
        hud_js_path = GUI_ASSETS / "hud.js"
        theme_js_path = GUI_ASSETS / "hud_theme.js"

        driver = r"""
const fs = require("fs");
const vm = require("vm");
const ctxPath = process.argv[1];
const hudPath = process.argv[2];
const themePath = process.argv[3];

// 1) Standalone hud_context_bar.js: XSS escaping fallback, pure DOM tooltip, warm->warning->cold ticks, hidden auto-stop
let nowMs = 1_700_000_000_000;
const intervals = [];
const cleared = [];
let nextTimerId = 1;
const FakeDate = class extends Date {
    constructor(...args) { super(...(args.length ? args : [nowMs])); }
    static now() { return nowMs; }
};

function makeNode(tag) {
    const n = {
        tagName: String(tag || "div").toUpperCase(),
        id: "", className: "", textContent: "", style: { display: "flex" },
        children: [], _attrs: {}, _listeners: {}, isConnected: true,
        classList: {
            _s: new Set(),
            add(c) { this._s.add(c); },
            remove(c) { this._s.delete(c); },
            contains(c) { return this._s.has(c); },
        },
        setAttribute(k, v) { this._attrs[k] = String(v); if (k === "id") this.id = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
        appendChild(ch) { this.children.push(ch); return ch; },
        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        dispatch(ev) { (this._listeners[ev] || []).forEach(fn => fn({ type: ev })); },
        querySelector(sel) {
            if (sel === "#agyis-3p-cache-ttl-pill") return this._ttlPill || null;
            if (sel === "#agyis-hover-tooltip") return this._tooltip || null;
            return null;
        },
        querySelectorAll(sel) {
            if (sel === ".agyis-context-segment") return this._segments || [];
            return [];
        },
    };
    return n;
}

const doc = {
    body: { contains: () => true },
    createElement: (tag) => makeNode(tag),
    createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt) }),
};
const ctx = {
    window: {}, document: doc, console, Date: FakeDate, Math, JSON, Number, String, Boolean, Array, Object, RegExp, parseInt,
    setInterval(fn, ms) { const id = nextTimerId++; intervals.push({ id, fn, ms, active: true }); return id; },
    clearInterval(id) { cleared.push(id); const it = intervals.find(x => x.id === id); if (it) it.active = false; },
};
ctx.global = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(fs.readFileSync(ctxPath, "utf8"), ctx);

const render = ctx.window.renderContextBar || ctx.renderContextBar;
const bind = ctx.window.bindContextBarEvents || ctx.bindContextBarEvents;
const api = ctx.window.__agyis_context_bar || ctx.__agyis_context_bar;

// Verify standalone XSS escaping without hud_utils.js & zero dark-only inline container hex leaks
const xssHtml = render(
    {
        model: "claude-opus-5-5",
        total_tokens: 100000,
        last_step_epoch_s: Math.floor(nowMs / 1000) - 239,
        _now_ms: nowMs,
        checkpoints: [{ start_index: 0, end_index: 0, total_tokens: 100000 }],
    },
    { activeCheckpointIndex: 0 },
    [{ step_index: 0, type: "USER_INPUT", tokens: 100000, content: '<img src=x onerror="pwn()">' }],
    { start_index: 0, end_index: 0, total_tokens: 100000 },
    [{ step_index: 0, type: "USER_INPUT", tokens: 100000, content: '<img src=x onerror="pwn()">' }],
    840000,
    540
);

// Live warm (61s) -> warning (59s) -> cold (0s) transition
const hudEl = makeNode("div");
const pill = makeNode("span");
pill.id = "agyis-3p-cache-ttl-pill";
pill.setAttribute("data-model", "claude-opus-5-5");
pill.setAttribute("data-last-step-s", String(Math.floor(nowMs / 1000) - 239));
pill.setAttribute("data-context-tokens", "100000");
const tooltip = makeNode("div");
tooltip.id = "agyis-hover-tooltip";
tooltip.ownerDocument = doc;
const seg = makeNode("button");
seg.setAttribute("data-seg-name", 'Step <script>x</script>');
seg.setAttribute("data-seg-tokens", "12345");
seg.setAttribute("data-seg-pct", "12.3");
seg.setAttribute("data-tooltip", '<img src=x onerror=alert(1)>');
hudEl._ttlPill = pill;
hudEl._tooltip = tooltip;
hudEl._segments = [seg];

bind(hudEl, {}, {}, [], null, null);
const activeTick = intervals[intervals.length - 1];

// Tick to warning (remaining = 59s)
nowMs += 2000;
activeTick.fn();
const warnSnap = { text: pill.textContent, cls: pill.className, state: pill.getAttribute("data-ttl-state"), active: activeTick.active };

// Tick to cold (remaining = 0s -> auto clearInterval)
nowMs += 60000;
activeTick.fn();
const coldSnap = { text: pill.textContent, cls: pill.className, state: pill.getAttribute("data-ttl-state"), active: activeTick.active };

// Tooltip pure DOM build + clear on mouseleave
seg.dispatch("mouseenter");
const tipChildTags = tooltip.children.map(c => c.tagName || "#text");
const tipTitle = tooltip.children[0] ? tooltip.children[0].textContent : "";
const tipDetail = tooltip.children[4] ? tooltip.children[4].textContent : "";
const tipVisibleOnEnter = tooltip.style.display === "block";
seg.dispatch("mouseleave");
const tipClearedOnLeave = tooltip.style.display === "none" && tooltip.textContent === "";

// Hidden HUD stops timer on next tick
nowMs = 1_700_000_000_000;
bind(hudEl, {}, {}, [], null, null);
const hideTick = intervals[intervals.length - 1];
hudEl.style.display = "none";
hideTick.fn();
const stoppedWhenHidden = !hideTick.active;

// 2) Verify hud.js re-injection does NOT kill the brand-new 3P TTL timer (PSL-INV-007)
const hudSrc = fs.readFileSync(hudPath, "utf8");
const hasClearCleanupNull = hudSrc.includes("window.__agyis_hud_route_cleanup = null;");
const routeCleanupCount = (hudSrc.match(/window\.__agyis_hud_route_cleanup\(\)/g) || []).length;

// 3) Verify hud_theme.js detectHostTheme handles html.light, body.vscode-light, :root --background lum, and transparent alpha-0
const themeCtx = { window: {}, console, Number, String, Boolean, Array, Object, RegExp, parseInt };
themeCtx.global = themeCtx;
themeCtx.globalThis = themeCtx;
vm.runInNewContext(fs.readFileSync(themePath, "utf8"), themeCtx);
const detect = themeCtx.window.__agyis_theme.detectHostTheme;
const themeDetections = {
    htmlLightClass: detect({ documentElement: { className: "light" }, body: { className: "" } }, {}),
    vscodeLightBody: detect({ documentElement: { className: "" }, body: { className: "vscode-light" } }, {}),
    nordDarkClass: detect({ documentElement: { className: "dark theme-nord" }, body: { className: "vscode-dark" } }, {}),
    bgVarLight: detect(
        { documentElement: { className: "" }, body: { className: "" } },
        { getComputedStyle: () => ({ getPropertyValue: (k) => (k === "--background" ? "#f8fafc" : ""), backgroundColor: "rgba(0, 0, 0, 0)" }) }
    ),
    bgVarDark: detect(
        { documentElement: { className: "" }, body: { className: "" } },
        { getComputedStyle: () => ({ getPropertyValue: (k) => (k === "--background" ? "#1e1f22" : ""), backgroundColor: "rgba(0, 0, 0, 0)" }) }
    ),
    explicitAttr: detect({ documentElement: { dataset: { theme: "light" }, className: "dark" }, body: { className: "" } }, {}),
};

const forbiddenInlineDark = ["#21131A", "#120A0E", "#331B26", "#B59AA4", "#F6EEF0", "#FDA4AF", "#FB7185"]
    .filter(hex => xssHtml.includes(hex));

console.log(JSON.stringify({
    rawImgLeaked: xssHtml.includes("<img src=x"),
    escapedImgPresent: xssHtml.includes("&lt;img src=x"),
    hasWarmStateAttr: xssHtml.includes('data-ttl-state="warm"'),
    hasContextStatsClass: xssHtml.includes('class="agyis-context-stats"'),
    forbiddenInlineDark,
    warnSnap,
    coldSnap,
    tipChildTags,
    tipTitle,
    tipDetail,
    tipVisibleOnEnter,
    tipClearedOnLeave,
    stoppedWhenHidden,
    hasClearCleanupNull,
    routeCleanupCount,
    themeDetections,
}));
"""
        proc = subprocess.run(
            [require_node(), "-e", driver, str(ctx_bar_path), str(hud_js_path), str(theme_js_path)],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        out = json.loads(proc.stdout.strip())
        self.assertFalse(out["rawImgLeaked"])
        self.assertTrue(out["escapedImgPresent"])
        self.assertTrue(out["hasWarmStateAttr"])
        self.assertTrue(out["hasContextStatsClass"])
        self.assertEqual(out["forbiddenInlineDark"], [])
        self.assertEqual(out["warnSnap"], {
            "text": "3P CACHE 00:59",
            "cls": "agyis-hud-pill agyis-hud-pill-amber",
            "state": "warning",
            "active": True,
        })
        self.assertEqual(out["coldSnap"], {
            "text": "COLD (+$0.48 rewrite)",
            "cls": "agyis-hud-pill agyis-hud-pill-red",
            "state": "cold",
            "active": False,
        })
        self.assertEqual(out["tipChildTags"], ["STRONG", "BR", "#text", "BR", "SPAN"])
        self.assertEqual(out["tipTitle"], "Step <script>x</script>")
        self.assertEqual(out["tipDetail"], "<img src=x onerror=alert(1)>")
        self.assertTrue(out["tipVisibleOnEnter"])
        self.assertTrue(out["tipClearedOnLeave"])
        self.assertTrue(out["stoppedWhenHidden"])
        self.assertTrue(out["hasClearCleanupNull"])
        self.assertEqual(out["routeCleanupCount"], 1)
        self.assertEqual(out["themeDetections"], {
            "htmlLightClass": "light",
            "vscodeLightBody": "light",
            "nordDarkClass": "dark",
            "bgVarLight": "light",
            "bgVarDark": "dark",
            "explicitAttr": "light",
        })


class TestIdleTtlHudBadge(unittest.TestCase):
    """Merged from test_idle_ttl_hud.py: verifies `idle_ttl` (`>=240s` cache_ttl_expired) badge."""

    def test_hud_assets_expose_idle_ttl_expired_tracking_and_badge(self) -> None:
        hud_rpc = (GUI_ASSETS / "hud_rpc.js").read_text(encoding="utf-8")
        hud_js = (GUI_ASSETS / "hud.js").read_text(encoding="utf-8")
        hud_inspector = (GUI_ASSETS / "hud_inspector.js").read_text(encoding="utf-8")

        self.assertIn("IDLE_TTL_THRESHOLD_MS = 240000", hud_rpc)
        self.assertIn("idle_ttl_expired", hud_rpc)
        self.assertIn("cache_ttl_expired", hud_rpc)
        self.assertIn("window.__agyis_hud_compute_idle_ttl", hud_js)
        self.assertIn("agyis-idle-ttl-badge", hud_inspector)
        self.assertIn("IDLE TTL", hud_inspector)

    def test_hud_rpc_flags_idle_ttl_only_for_ge_240s_cold_refill(self) -> None:
        rpc_path = str((GUI_ASSETS / "hud_rpc.js").resolve())
        script = f"""
const fs = require('fs');
const vm = require('vm');
const ctx = {{ window: {{}}, console, Date, Math, JSON, Number, String, Boolean, Array, Object, parseInt }};
ctx.global = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(fs.readFileSync({json.dumps(rpc_path)}, 'utf8'), ctx);
const build = ctx.window.buildHudTrajectoryData || ctx.buildHudTrajectoryData;
const res = build('cid-ttl', [
  {{ type: 'PLANNER_RESPONSE', createdAt: '2026-12-20T00:00:00Z', input_tokens: 1000, cache_read_tokens: 0, output_tokens: 50 }},
  {{ type: 'PLANNER_RESPONSE', createdAt: '2026-12-20T00:00:30Z', input_tokens: 1200, cache_read_tokens: 0, output_tokens: 50 }},
  {{ type: 'PLANNER_RESPONSE', createdAt: '2026-12-20T00:05:42Z', input_tokens: 1500, cache_read_tokens: 0, output_tokens: 50 }},
  {{ type: 'PLANNER_RESPONSE', createdAt: '2026-12-20T00:12:00Z', input_tokens: 100, cache_read_tokens: 1500, output_tokens: 50 }},
], [], [], null);
console.log(JSON.stringify(res.steps.map(s => ({{ expired: s.idle_ttl_expired, reason: s.cache_miss_reason, gap: s.idle_gap_s }}))));
"""
        proc = subprocess.run([require_node(), "-e", script], capture_output=True, text=True, check=True, timeout=5)
        rows = json.loads(proc.stdout.strip())
        self.assertFalse(rows[0]["expired"])
        self.assertFalse(rows[1]["expired"])
        self.assertTrue(rows[2]["expired"])
        self.assertEqual(rows[2]["reason"], "cache_ttl_expired")
        self.assertEqual(rows[2]["gap"], 312)
        self.assertFalse(rows[3]["expired"])


if __name__ == "__main__":
    unittest.main()
