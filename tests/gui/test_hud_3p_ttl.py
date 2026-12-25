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
import sqlite3
import subprocess
import tempfile
import time
import unittest

from harness.commands.status import cmd_status
from harness.trajectory.quota_pricing import estimate_call_cost_usd
from harness.watchtower.metrics import (
    THIRD_PARTY_CACHE_TTL_S,
    compute_3p_cache_ttl,
    estimate_fork_cold_prefill,
)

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


if __name__ == "__main__":
    unittest.main()
