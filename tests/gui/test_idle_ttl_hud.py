# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for T4: Trajectory HUD `idle_ttl` (`>=240s` cache_ttl_expired) badge."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import unittest

GUI_ASSETS = Path(__file__).resolve().parents[2] / "harness" / "gui" / "assets"


class TestIdleTtlHudBadge(unittest.TestCase):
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
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=5)
        rows = json.loads(proc.stdout.strip())
        self.assertFalse(rows[0]["expired"])
        self.assertFalse(rows[1]["expired"])
        self.assertTrue(rows[2]["expired"])
        self.assertEqual(rows[2]["reason"], "cache_ttl_expired")
        self.assertEqual(rows[2]["gap"], 312)
        self.assertFalse(rows[3]["expired"])


if __name__ == "__main__":
    unittest.main()
