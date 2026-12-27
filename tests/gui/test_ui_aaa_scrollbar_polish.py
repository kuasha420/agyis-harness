#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Fast contract tests for AAA UI, Modern Web Guidance scrollbars, focus rings, and Fleet Board polish."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARD_DIR = REPO_ROOT / "harness" / "fleet" / "assets" / "board"
GUI_DIR = REPO_ROOT / "harness" / "gui" / "assets"

HTML_SHELLS = (
    BOARD_DIR / "index.html",
    GUI_DIR / "watchtower_shell.html",
    GUI_DIR / "playback_shell.html",
    GUI_DIR / "mcp_app_hud.html",
)

STYLE_SURFACES = (
    BOARD_DIR / "styles.css",
    GUI_DIR / "watchtower_v2.css",
    GUI_DIR / "hud_styles.css",
    GUI_DIR / "playback_shell.html",
    GUI_DIR / "mcp_app_hud.html",
)

_SUPPORTS_BLOCK_RE = re.compile(
    r"@supports\s+not\s*\(\s*scrollbar-color\s*:\s*auto\s*\)\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}",
    re.DOTALL | re.IGNORECASE,
)


class TestUiAaaScrollbarPolish(unittest.TestCase):
    """Enforce Modern Web Guidance scrollbar, FOUC, focus-ring, quota, and workspace polish contracts."""

    def test_html_shells_declare_color_scheme_meta(self) -> None:
        for path in HTML_SHELLS:
            text = path.read_text(encoding="utf-8")
            head = text.split("</head>", 1)[0]
            self.assertRegex(
                head,
                re.compile(r'<meta\s+name=["\']color-scheme["\']\s+content=["\']dark\s+light["\']\s*/?>', re.IGNORECASE),
                f"Missing <meta name=\"color-scheme\" content=\"dark light\"> in {path.name}",
            )

    def test_modern_web_guidance_scrollbars_and_fallbacks(self) -> None:
        for path in STYLE_SURFACES:
            text = path.read_text(encoding="utf-8")
            self.assertIn("scrollbar-color:", text, f"Missing scrollbar-color in {path.name}")
            self.assertRegex(text, re.compile(r"scrollbar-width\s*:\s*thin", re.IGNORECASE), f"Missing scrollbar-width: thin in {path.name}")
            self.assertRegex(text, re.compile(r"@media\s*\(\s*prefers-contrast\s*:\s*more\s*\)", re.IGNORECASE), f"Missing prefers-contrast: more override in {path.name}")
            self.assertNotRegex(
                text,
                re.compile(r"transition[^;{}]*scrollbar-color", re.IGNORECASE),
                f"scrollbar-color must never be transitioned in {path.name}",
            )

            match = _SUPPORTS_BLOCK_RE.search(text)
            self.assertIsNotNone(match, f"Missing @supports not (scrollbar-color: auto) fallback block in {path.name}")
            assert match is not None
            block = match.group(0)
            self.assertRegex(
                block,
                re.compile(r"scrollbar-width\s*:\s*auto", re.IGNORECASE),
                f"Fallback block must reset scrollbar-width: auto in {path.name}",
            )
            self.assertIn("::-webkit-scrollbar", block, f"Fallback block must contain ::-webkit-scrollbar rules in {path.name}")

            # Remove the guarded @supports block and assert NO bare ::-webkit-scrollbar remains.
            stripped = _SUPPORTS_BLOCK_RE.sub("", text)
            self.assertNotIn(
                "::-webkit-scrollbar",
                stripped,
                f"Found bare ::-webkit-scrollbar outside @supports not (scrollbar-color: auto) in {path.name}",
            )

    def test_fleet_board_tabs_focus_ring_and_viewport_layout(self) -> None:
        css = (BOARD_DIR / "styles.css").read_text(encoding="utf-8")
        tab_focus = re.search(r"\.tab:focus-visible\s*\{([^}]*)\}", css)
        self.assertIsNotNone(tab_focus, "Missing explicit .tab:focus-visible rule in styles.css")
        assert tab_focus is not None
        body = tab_focus.group(1)
        self.assertIn("outline:none", body.replace(" ", ""))
        self.assertIn("box-shadow:inset", body.replace(" ", ""))
        self.assertNotIn("outline-offset", body)

        board_rule = re.search(r"(?m)^\.board\s*\{([^}]*)\}", css)
        self.assertIsNotNone(board_rule)
        assert board_rule is not None
        self.assertIn("height:100dvh", board_rule.group(1).replace(" ", ""))
        self.assertIn("overflow:hidden", board_rule.group(1).replace(" ", ""))

        main_rule = re.search(r"(?m)^\.main\s*\{([^}]*)\}", css)
        self.assertIsNotNone(main_rule)
        assert main_rule is not None
        self.assertIn("overflow-y:auto", main_rule.group(1).replace(" ", ""))
        self.assertNotIn("scrollbar-gutter:stable", css.replace(" ", ""))

    def test_watchtower_and_hud_tab_focus_rings_not_clipped(self) -> None:
        wt_css = (GUI_DIR / "watchtower_v2.css").read_text(encoding="utf-8")
        self.assertIn(".wt-tab:focus-visible", wt_css)
        self.assertIn(".wt-tier-btn:focus-visible", wt_css)
        hud_html = (GUI_DIR / "mcp_app_hud.html").read_text(encoding="utf-8")
        self.assertIn(".tab-btn:focus-visible", hud_html)

    def test_app_js_workspace_strip_and_dual_pool_quota_behavior(self) -> None:
        app_js = (BOARD_DIR / "app.js").read_text(encoding="utf-8")
        dom_js = (BOARD_DIR / "dom.js").read_text(encoding="utf-8")
        self.assertIn("fmtWorkspaceLabel", app_js)
        self.assertIn("fmtQuotaSummary", app_js)
        self.assertIn("gemini_remaining_pct", dom_js)
        self.assertIn("third_party_remaining_pct", dom_js)

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node not installed")
        snippet = """
        const fs = require('fs');
        const vm = require('vm');
        const src = fs.readFileSync(process.argv[1], 'utf8');
        const ctx = {};
        ctx.globalThis = ctx;
        vm.runInNewContext(src, ctx, { filename: 'dom.js' });
        const helpers = ctx.FleetBoardDom;
        const ws = helpers.fmtWorkspaceLabel('file:///home/devuser/Dev/immortal/');
        if (ws.label !== '~/Dev/immortal' || ws.title !== '/home/devuser/Dev/immortal') {
          throw new Error('Unexpected workspace label: ' + JSON.stringify(ws));
        }
        const dual = helpers.fmtQuotaSummary({ available: true, decision: 'soft_warn', gemini_remaining_pct: 34.2, third_party_remaining_pct: 11.4 });
        if (dual.text !== 'Gemini 34% · 3P 11%' || dual.cls !== 'pill-warn') {
          throw new Error('Unexpected dual quota: ' + JSON.stringify(dual));
        }
        const legacy = helpers.fmtQuotaSummary({ available: true, decision: 'allow', remaining_pct: 72 });
        if (legacy.text !== 'Quota 72% · allow' || legacy.cls !== 'pill-ok') {
          throw new Error('Unexpected legacy quota: ' + JSON.stringify(legacy));
        }
        const crit3p = helpers.fmtQuotaSummary({ available: true, decision: 'allow', gemini_remaining_pct: 80, third_party_remaining_pct: 2 });
        if (crit3p.cls !== 'pill-danger') {
          throw new Error('Depleted 3P pool should show danger severity: ' + JSON.stringify(crit3p));
        }
        console.log(JSON.stringify({ ok: true }));
        """
        proc = subprocess.run([node_bin, "-e", snippet, str(BOARD_DIR / "dom.js")], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_hive_js_lead_metadata_truncation_and_spacing(self) -> None:
        hive_js = (BOARD_DIR / "hive.js").read_text(encoding="utf-8")
        self.assertIn("trunc(rawMeta, 24)", hive_js)
        self.assertIn("let leadH = 64;", hive_js)


if __name__ == "__main__":
    unittest.main()
