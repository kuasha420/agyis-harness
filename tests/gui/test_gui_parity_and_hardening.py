# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for Antigravity parity upgrades and v1.2.2 GUI/SPA route hardening (split from test_gui.py).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.resources
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.cli import build_parser
from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration
from harness.gui.trajectory_hud import (
    atc_context_layout,
    build_trajectory_hud_script,
    estimate_tokens,
    get_recent_conversations,
    load_conversation_trajectory,
    xtc_segment_width,
    ytc_layout_pass,
    ztc_row_count,
)


class TestCleanroomAntigravityParityUpgrades(unittest.TestCase):
    """Hermetic tests for Cleanroom Antigravity Trajectory Debug View parity upgrades."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_native_tool_step_unpacking(self) -> None:
        convo_id = "test-cortex-unpacking"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"

        steps_data = [
            # 1. runCommand step
            {
                "step_index": 0,
                "runCommand": {
                    "commandLine": "ls -la",
                    "exitCode": 0,
                    "combinedOutput": {"full": "total 42\ndrwxr-xr-x"},
                    "cwd": "/workspace",
                },
            },
            # 2. viewFile step
            {
                "step_index": 1,
                "viewFile": {
                    "absolutePathUri": "/workspace/main.py",
                    "content": "def main():\n    pass\n",
                    "endLine": 2,
                },
            },
            # 3. codeAction step
            {
                "step_index": 2,
                "codeAction": {
                    "actionSpec": {
                        "editFile": {"path": {"absoluteUri": "/workspace/lib.py"}}
                    },
                    "actionResult": {
                        "edit": {
                            "diff": {
                                "unifiedDiff": {
                                    "lines": [
                                        {"text": "--- a/lib.py", "type": "NORMAL"},
                                        {"text": "+++ b/lib.py", "type": "NORMAL"},
                                        {"text": "+def foo():", "type": "INSERTION"},
                                    ]
                                }
                            }
                        }
                    },
                },
            },
            # 4. invokeSubagent step
            {
                "step_index": 3,
                "invokeSubagent": {
                    "subagents": [
                        {
                            "typeName": "SecurityAuditor",
                            "role": "Auditor",
                            "initialPrompt": "Audit authentication token handling",
                        }
                    ]
                },
            },
            # 5. checkpoint step
            {
                "step_index": 4,
                "checkpoint": {
                    "sessionSummary": "Compacted 50 steps into high-density state",
                },
                "metadata": {
                    "retryInfos": [
                        {
                            "usage": {
                                "cacheReadTokens": 185000,
                                "inputTokens": 12000,
                            }
                        }
                    ]
                },
            },
            # 6. toolCall step with argumentsJson
            {
                "step_index": 5,
                "metadata": {
                    "toolCall": {
                        "id": "tc-call-1",
                        "name": "run_command",
                        "argumentsJson": json.dumps({"command": "cargo test", "timeout": 30}),
                    }
                },
            },
        ]

        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps_data:
                f.write(json.dumps(s) + "\n")

        traj = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        steps = traj["steps"]
        self.assertEqual(len(steps), 6)

        # Assert runCommand unpacking
        s0 = steps[0]
        self.assertEqual(s0["type"], "RUN_COMMAND")
        self.assertEqual(s0["command"], "ls -la")
        self.assertEqual(s0["exitCode"], 0)
        self.assertIn("total 42", s0["output"])
        self.assertEqual(s0["cwd"], "/workspace")

        # Assert viewFile unpacking
        s1 = steps[1]
        self.assertEqual(s1["type"], "VIEW_FILE")
        self.assertEqual(s1["filePath"], "/workspace/main.py")
        self.assertIn("def main():", s1["fileContent"])
        self.assertEqual(s1["endLine"], 2)

        # Assert codeAction unpacking
        s2 = steps[2]
        self.assertEqual(s2["type"], "CODE_ACTION")
        self.assertEqual(s2["filePath"], "/workspace/lib.py")
        self.assertEqual(len(s2["diffLines"]), 3)
        self.assertEqual(s2["diffLines"][2]["text"], "+def foo():")

        # Assert invokeSubagent unpacking
        s3 = steps[3]
        self.assertEqual(s3["type"], "INVOKE_SUBAGENT")
        self.assertIsNotNone(s3["subagent"])
        self.assertEqual(s3["subagent"]["typeName"], "SecurityAuditor")
        self.assertEqual(s3["subagent"]["role"], "Auditor")

        # Assert checkpoint unpacking
        s4 = steps[4]
        self.assertEqual(s4["type"], "CHECKPOINT")
        self.assertIn("Compacted 50 steps", s4["sessionSummary"])
        self.assertEqual(s4["cacheReadTokens"], 185000)
        self.assertEqual(s4["checkpointInputTokens"], 12000)

        # Assert toolCall argumentsJson unpacking
        s5 = steps[5]
        self.assertEqual(len(s5["tool_calls"]), 1)
        self.assertEqual(s5["tool_calls"][0]["name"], "run_command")
        self.assertEqual(s5["tool_calls"][0]["args"]["command"], "cargo test")
        self.assertEqual(s5["tool_calls"][0]["args"]["timeout"], 30)

    def test_granular_slices_generation(self) -> None:
        convo_id = "test-slices"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"

        with open(transcript, "w", encoding="utf-8") as f:
            f.write(json.dumps({"source": "user", "content": "Test prompt"}) + "\n")

        traj = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)

        # Unmeasured transcripts must return empty slice lists rather than synthetic guesses
        self.assertEqual(traj.get("system_prompt_slices", []), [])
        self.assertEqual(traj.get("tool_def_slices", []), [])

        # Measured chatModel prompt tags + tool definitions produce full granular slices
        measured_id = f"{convo_id}_measured"
        measured_dir = self.brain_dir / measured_id
        measured_dir.mkdir(parents=True, exist_ok=True)
        measured_step = {
            "source": "model",
            "content": "Measured response",
            "chatModel": {
                "systemPrompt": (
                    "<identity>Agent ID system text</identity>"
                    "<guidelines>Strict engineering rules</guidelines>"
                    "<messaging>Inter-agent messaging spec</messaging>"
                    "<artifacts>Artifact directory rules</artifacts>"
                ),
                "tools": [
                    {"name": "read_file", "description": "Read disk files"},
                    {"name": "run_command", "description": "Execute bash command"},
                    {"name": "invoke_subagent", "description": "Spawn subagent"},
                    {"name": "schedule", "description": "Cron timer"},
                ],
            },
        }
        (measured_dir / "transcript.jsonl").write_text(json.dumps(measured_step) + "\n", encoding="utf-8")
        measured_traj = load_conversation_trajectory(measured_id, brain_dir=self.brain_dir)

        sys_slices = measured_traj.get("system_prompt_slices", [])
        self.assertTrue(len(sys_slices) >= 4)
        slice_names = [sl["name"] for sl in sys_slices]
        self.assertIn("Identity", slice_names)
        self.assertIn("Guidelines", slice_names)
        self.assertIn("Messaging", slice_names)

        tool_slices = measured_traj.get("tool_def_slices", [])
        self.assertEqual(len(tool_slices), 4)
        tool_names = [sl["name"] for sl in tool_slices]
        self.assertIn("Filesystem Tools", tool_names)
        self.assertIn("Terminal Tools", tool_names)
        self.assertIn("Subagents", tool_names)
        self.assertIn("Automation & Tasks", tool_names)


class TestV122GuiHardening(unittest.TestCase):
    """Tests v1.2.2 HUD hardening: subagent bounds and 2.36.0 DOM selectors."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_conversation_trajectory_bounds_inline_subagents(self) -> None:
        parent_id = "parent-bounded"
        parent_logs = self.brain_dir / parent_id / ".system_generated" / "logs"
        parent_logs.mkdir(parents=True, exist_ok=True)
        parent_steps = []
        child_ids = [f"child-{i:04d}-1111-2222-3333-{i:012d}" for i in range(11)]
        for i, cid in enumerate(child_ids):
            c_logs = self.brain_dir / cid / ".system_generated" / "logs"
            c_logs.mkdir(parents=True, exist_ok=True)
            t_file = c_logs / "transcript.jsonl"
            t_file.write_text(
                json.dumps({"source": "user", "content": f"child {i} task for {parent_id}"}) + "\n",
                encoding="utf-8",
            )
            os.utime(t_file, (1700000000 + i, 1700000000 + i))
            parent_steps.append({
                "source": "model",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": f"Role{i}"}, "output": f"Spawned child conversationId: {cid}"}],
            })
        (parent_logs / "transcript.jsonl").write_text(
            "\n".join(json.dumps(s) for s in parent_steps) + "\n",
            encoding="utf-8",
        )

        data = load_conversation_trajectory(parent_id, brain_dir=self.brain_dir)
        self.assertEqual(len(data["subagents"]), 11)
        self.assertEqual(len(data["subagent_infos"]), 11)
        self.assertEqual(len(data["subagent_trajectories"]), 8)
        # Most recent 8 children (indices 3..10) were kept
        for cid in child_ids[3:]:
            self.assertIn(cid, data["subagent_trajectories"])

        # Byte cap guard also skips children exceeding max_inline_bytes
        capped = load_conversation_trajectory(parent_id, brain_dir=self.brain_dir, max_inline_bytes=100)
        self.assertEqual(capped["subagent_trajectories"], {})
        self.assertEqual(len(capped["subagents"]), 11)

    def test_js_236_descendant_selector_in_hud(self) -> None:
        hud_js = importlib.resources.files("harness.gui.assets").joinpath("hud.js").read_text(encoding="utf-8")
        self.assertIn("[data-cascade-id], [data-quotable-pane-cascade-id], [data-conversation-id]", hud_js)

    def test_js_236_prefers_conversation_view_over_preceding_subagent_button(self) -> None:
        hud_js = importlib.resources.files("harness.gui.assets").joinpath("hud.js").read_text(encoding="utf-8")

        sub_cid = "046d73d5-1111-2222-3333-444444444444"
        root_cid = "5044f6e6-aaaa-bbbb-cccc-dddddddddddd"

        js_harness = (
            "const makeNode = (tag, attrs) => ({\n"
            "  tagName: tag.toUpperCase(),\n"
            "  attrs,\n"
            "  getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },\n"
            "});\n"
            "const matchesPart = (node, part) => {\n"
            "  let rest = part.trim();\n"
            "  const tagMatch = rest.match(/^([a-zA-Z0-9_-]+)/);\n"
            "  if (tagMatch) {\n"
            "    if (node.tagName !== tagMatch[1].toUpperCase()) return false;\n"
            "    rest = rest.slice(tagMatch[1].length);\n"
            "  }\n"
            "  const notMatches = [...rest.matchAll(/:not\\(([^)]+)\\)/g)];\n"
            "  for (const m of notMatches) {\n"
            "    if (node.tagName === m[1].trim().toUpperCase()) return false;\n"
            "  }\n"
            "  rest = rest.replace(/:not\\([^)]+\\)/g, '');\n"
            "  const attrMatches = [...rest.matchAll(/\\[([a-zA-Z0-9_-]+)(?:=[\"']([^\"']*)[\"'])?\\]/g)];\n"
            "  for (const m of attrMatches) {\n"
            "    const val = node.getAttribute(m[1]);\n"
            "    if (val === null) return false;\n"
            "    if (m[2] !== undefined && val !== m[2]) return false;\n"
            "  }\n"
            "  return attrMatches.length > 0 || Boolean(tagMatch);\n"
            "};\n"
            "const matchAll = (nodes, selector) => {\n"
            "  const parts = selector.split(',').map((s) => s.trim()).filter(Boolean);\n"
            "  return nodes.filter((n) => parts.some((p) => matchesPart(n, p)));\n"
            "};\n"
            f"const subBtn = makeNode('button', {{ 'data-cascade-id': '{sub_cid}' }});\n"
            f"const convDiv = makeNode('div', {{ 'data-testid': 'conversation-view', 'data-cascade-id': '{root_cid}', 'data-quotable-pane-cascade-id': '{root_cid}' }});\n"
            f"const plainDiv = makeNode('div', {{ 'data-cascade-id': '{root_cid}' }});\n"
            "let paneChildren = [subBtn, convDiv];\n"
            "const mockPane = {\n"
            "  getAttribute(k) { return k === 'data-pane-id' ? 'pane-1' : null; },\n"
            "  querySelectorAll(sel) { return matchAll(paneChildren, sel); },\n"
            "  querySelector(sel) { return matchAll(paneChildren, sel)[0] || null; },\n"
            "};\n"
            "const makeEl = () => ({ id: '', style: {}, textContent: '', appendChild() {}, remove() {}, addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; } });\n"
            "global.window = {\n"
            "  location: { search: '', pathname: '/c/stale-route-id' },\n"
            "  addEventListener() {}, removeEventListener() {},\n"
            "};\n"
            "global.document = {\n"
            "  head: makeEl(), body: makeEl(),\n"
            "  getElementById() { return null; },\n"
            "  createElement: makeEl,\n"
            "  querySelector(sel) { return sel.includes('data-pane-id') ? mockPane : null; },\n"
            "  querySelectorAll() { return []; },\n"
            "  addEventListener() {}, removeEventListener() {},\n"
            "};\n"
            + hud_js
            + "\n"
            "const hudConvView = window.__agyis_extract_convo_id();\n"
            "paneChildren = [subBtn, plainDiv];\n"
            "const hudPlainDiv = window.__agyis_extract_convo_id();\n"
            "paneChildren = [subBtn];\n"
            f"window.location.pathname = '/c/{root_cid}';\n"
            "const hudRouteOverBtn = window.__agyis_extract_convo_id();\n"
            "console.log(JSON.stringify({ hudConvView, hudPlainDiv, hudRouteOverBtn }));\n"
        )
        res = subprocess.run(
            [require_node(), "-"],
            input=js_harness,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["hudConvView"], root_cid)
        self.assertEqual(out["hudPlainDiv"], root_cid)
        self.assertEqual(out["hudRouteOverBtn"], root_cid)


_SCROLLBAR_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_SCROLLBAR_BOARD_DIR = _SCROLLBAR_REPO_ROOT / "harness" / "fleet" / "assets" / "board"
_SCROLLBAR_GUI_DIR = _SCROLLBAR_REPO_ROOT / "harness" / "gui" / "assets"

_SCROLLBAR_HTML_SHELLS = (
    _SCROLLBAR_BOARD_DIR / "index.html",
    _SCROLLBAR_GUI_DIR / "watchtower_shell.html",
    _SCROLLBAR_GUI_DIR / "playback_shell.html",
    _SCROLLBAR_GUI_DIR / "mcp_app_hud.html",
)

_SCROLLBAR_STYLE_SURFACES = (
    _SCROLLBAR_BOARD_DIR / "styles.css",
    _SCROLLBAR_GUI_DIR / "watchtower_v2.css",
    _SCROLLBAR_GUI_DIR / "hud_styles.css",
    _SCROLLBAR_GUI_DIR / "playback_shell.html",
    _SCROLLBAR_GUI_DIR / "mcp_app_hud.html",
)

_SUPPORTS_BLOCK_RE = re.compile(
    r"@supports\s+not\s*\(\s*scrollbar-color\s*:\s*auto\s*\)\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}",
    re.DOTALL | re.IGNORECASE,
)


class TestUiAaaScrollbarPolish(unittest.TestCase):
    """Merged from test_ui_aaa_scrollbar_polish.py: Modern Web Guidance scrollbar, FOUC, focus-ring, quota, and workspace polish contracts."""

    def test_html_shells_declare_color_scheme_meta(self) -> None:
        for path in _SCROLLBAR_HTML_SHELLS:
            text = path.read_text(encoding="utf-8")
            head = text.split("</head>", 1)[0]
            self.assertRegex(
                head,
                re.compile(r'<meta\s+name=["\']color-scheme["\']\s+content=["\']dark\s+light["\']\s*/?>', re.IGNORECASE),
                f"Missing <meta name=\"color-scheme\" content=\"dark light\"> in {path.name}",
            )

    def test_modern_web_guidance_scrollbars_and_fallbacks(self) -> None:
        for path in _SCROLLBAR_STYLE_SURFACES:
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
        css = (_SCROLLBAR_BOARD_DIR / "styles.css").read_text(encoding="utf-8")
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
        wt_css = (_SCROLLBAR_GUI_DIR / "watchtower_v2.css").read_text(encoding="utf-8")
        self.assertIn(".wt-tab:focus-visible", wt_css)
        self.assertIn(".wt-tier-btn:focus-visible", wt_css)
        hud_html = (_SCROLLBAR_GUI_DIR / "mcp_app_hud.html").read_text(encoding="utf-8")
        self.assertIn(".tab-btn:focus-visible", hud_html)

    def test_app_js_workspace_strip_and_dual_pool_quota_behavior(self) -> None:
        app_js = (_SCROLLBAR_BOARD_DIR / "app.js").read_text(encoding="utf-8")
        dom_js = (_SCROLLBAR_BOARD_DIR / "dom.js").read_text(encoding="utf-8")
        self.assertIn("fmtWorkspaceLabel", app_js)
        self.assertIn("fmtQuotaSummary", app_js)
        self.assertIn("gemini_remaining_pct", dom_js)
        self.assertIn("third_party_remaining_pct", dom_js)

        node_bin = require_node()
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
        proc = subprocess.run([node_bin, "-e", snippet, str(_SCROLLBAR_BOARD_DIR / "dom.js")], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_hive_js_lead_metadata_truncation_and_spacing(self) -> None:
        hive_js = (_SCROLLBAR_BOARD_DIR / "hive.js").read_text(encoding="utf-8")
        self.assertIn("trunc(rawMeta, 24)", hive_js)
        self.assertIn("let leadH = 64;", hive_js)

if __name__ == "__main__":
    unittest.main()
