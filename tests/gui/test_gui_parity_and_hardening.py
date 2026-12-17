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

from harness.cli import build_parser
from harness.commands.gui import (
    CDPConnectionError,
    CDPError,
    CDPTargetNotFoundError,
    CDPTimeoutError,
    CDPWebSocketClient,
    build_hotkey_script,
    cmd_gui,
    discover_language_server_endpoint,
    find_page_target,
    format_devtools_urls,
    generate_gui_systemd_path_unit,
    generate_gui_systemd_service_unit,
    get_cdp_targets,
    get_devtools_active_port,
    handle_gui_service_command,
    inject_trajectory_debug,
)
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
from tests.gui.test_gui_cdp import _StubCDPClient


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
    """Tests v1.2.2 GUI/HUD hardening: --no-popup stub hydration, subagent bounds, CDP 104 retry, and 2.36.0 DOM."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self._tmp.name)
        self.port_file = self.brain_dir / "DevToolsActivePort"
        self.port_file.write_text("46391\n/devtools/browser/abc\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_no_popup_skips_trajectory_and_recent_convos_at_boot(self) -> None:
        client = _StubCDPClient({"success": True, "open": False})
        with patch("harness.commands.gui.discover_language_server_endpoint", return_value={"port": 46203, "url": "https://127.0.0.1:46203", "proto": "https"}), \
             patch("harness.gui.server.ensure_trajectory_server"), \
             patch("harness.gui.trajectory_hud.load_conversation_trajectory", side_effect=AssertionError("must not load trajectory on --no-popup")), \
             patch("harness.gui.trajectory_hud.get_recent_conversations", side_effect=AssertionError("must not scan conversations on --no-popup")):
            res = inject_trajectory_debug(client, open_view=False, toggle=False, brain_dir=self.brain_dir)

        self.assertTrue(res["success"])
        self.assertFalse(res["open"])
        self.assertEqual(res["steps"], 0)
        hud_expr = client.expressions[-1]
        m = re.search(r"const __PAYLOAD__ = (\{.*?\});", hud_expr, re.S)
        self.assertIsNotNone(m)
        payload = json.loads(m.group(1))
        self.assertEqual(payload["conversationList"], [])
        self.assertEqual(payload["initialData"]["conversation_id"], "")
        self.assertEqual(payload["initialData"]["steps"], [])
        self.assertEqual(payload["initialData"]["checkpoints"], [])
        self.assertEqual(payload["initialData"]["subagent_trajectories"], {})
        self.assertIsInstance(payload["connectRpcPort"], int)
        self.assertGreater(payload["connectRpcPort"], 0)
        self.assertTrue(any("__AGYIS_CONNECT_PORT__" in e for e in client.expressions))

    @patch("time.sleep")
    @patch("harness.commands.gui.discover_language_server_endpoint")
    @patch.object(CDPWebSocketClient, "connect")
    @patch.object(CDPWebSocketClient, "close")
    @patch("harness.commands.gui.get_cdp_targets")
    def test_cmd_gui_wait_retries_cdp_errno_104_without_redundant_endpoint_scans(
        self,
        mock_targets: MagicMock,
        mock_close: MagicMock,
        mock_connect: MagicMock,
        mock_discover: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        mock_targets.return_value = [{
            "id": "PAGE1",
            "type": "page",
            "title": "Antigravity Workspace",
            "url": "https://127.0.0.1:37277/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:46391/devtools/page/PAGE1",
        }]
        mock_discover.return_value = {"port": 46203, "url": "https://127.0.0.1:46203", "proto": "https"}

        eval_calls = {"n": 0}

        def _fake_eval(expr: str, *args, **kwargs):
            eval_calls["n"] += 1
            if expr == "window.location.href" and eval_calls["n"] == 1:
                raise CDPConnectionError("[Errno 104] Connection reset by peer")
            if "agyis-trajectory-hud" in expr and eval_calls["n"] <= 6:
                raise CDPError("SecurityError: unhydrated")
            return {"success": True, "open": False}

        args = argparse.Namespace(
            port_file=self.port_file,
            timeout=5.0,
            wait=5.0,
            json=True,
            devtools=False,
            trajectory_debug=False,
            toggle=False,
            no_popup=True,
        )
        with patch.object(CDPWebSocketClient, "evaluate", side_effect=_fake_eval), \
             patch.object(CDPWebSocketClient, "send_command", return_value={}), \
             patch("harness.gui.server.ensure_trajectory_server"), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_gui(args)

        self.assertEqual(code, 0)
        # First pass aborted on window.location.href before scanning; second pass scanned once; third pass reused cached endpoint
        self.assertEqual(mock_discover.call_count, 1)
        data = json.loads(mock_out.getvalue())
        self.assertEqual(data["status"], "success")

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

    def test_js_236_descendant_selector_and_empty_steps_hydration(self) -> None:
        hotkey_js = importlib.resources.files("harness.gui.assets").joinpath("hotkey.js").read_text(encoding="utf-8")
        hud_js = importlib.resources.files("harness.gui.assets").joinpath("hud.js").read_text(encoding="utf-8")

        self.assertIn("[data-cascade-id], [data-quotable-pane-cascade-id], [data-conversation-id]", hotkey_js)
        self.assertIn("[data-cascade-id], [data-quotable-pane-cascade-id], [data-conversation-id]", hud_js)

        js_harness = (
            "const calls = [];\n"
            "const mockConvView = {\n"
            "  getAttribute(k) { return k === 'data-cascade-id' ? 'cascade-236-uuid' : null; }\n"
            "};\n"
            "const mockPane = {\n"
            "  getAttribute(k) { return k === 'data-pane-id' ? 'pane-1' : null; },\n"
            "  querySelectorAll(sel) { return sel.includes('data-cascade-id') ? [mockConvView] : []; },\n"
            "  querySelector(sel) { return sel.includes('data-cascade-id') ? mockConvView : null; }\n"
            "};\n"
            "const mockHudEl = { id: 'agyis-trajectory-hud', style: { display: 'none' }, remove() {} };\n"
            "global.window = {\n"
            "  location: { search: '', pathname: '/c/route-fallback-id' },\n"
            "  addEventListener() {}, removeEventListener() {}\n"
            "};\n"
            "global.document = {\n"
            "  getElementById(id) { return id === 'agyis-trajectory-hud' ? mockHudEl : null; },\n"
            "  querySelector(sel) { return sel.includes('data-pane-id') ? mockPane : null; },\n"
            "  addEventListener() {}, removeEventListener() {}\n"
            "};\n"
            + hotkey_js
            + "\n"
            "const detected = window.detectActiveConversationContext();\n"
            "window.__agyis_hud_state = { convoId: 'cascade-236-uuid', currentData: { conversation_id: 'cascade-236-uuid', steps: [] } };\n"
            "window.__agyis_hud_load_convo = (cid) => { calls.push(cid); };\n"
            "window.__agyis_hud_render = () => {};\n"
            "window.__agyis_hud_sync = () => {};\n"
            "const opened = window.toggleAgyisHud();\n"
            "console.log(JSON.stringify({ detected, opened, calls }));\n"
        )
        try:
            res = subprocess.run(["node", "-e", js_harness], capture_output=True, text=True, check=True)
            out = json.loads(res.stdout.strip())
            self.assertEqual(out["detected"], "cascade-236-uuid")
            self.assertTrue(out["opened"])
            self.assertEqual(out["calls"], ["cascade-236-uuid"])
        except FileNotFoundError:
            self.skipTest("node not installed")

    def test_js_236_prefers_conversation_view_over_preceding_subagent_button(self) -> None:
        hotkey_js = importlib.resources.files("harness.gui.assets").joinpath("hotkey.js").read_text(encoding="utf-8")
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
            "window.location.pathname = '/c/stale-route-id';\n"
            "paneChildren = [subBtn, convDiv];\n"
            + hotkey_js
            + "\n"
            "const hotkeyConvView = window.detectActiveConversationContext();\n"
            "paneChildren = [subBtn, plainDiv];\n"
            "const hotkeyPlainDiv = window.detectActiveConversationContext();\n"
            "paneChildren = [subBtn];\n"
            f"window.location.pathname = '/c/{root_cid}';\n"
            "const hotkeyRouteOverBtn = window.detectActiveConversationContext();\n"
            "console.log(JSON.stringify({ hudConvView, hudPlainDiv, hudRouteOverBtn, hotkeyConvView, hotkeyPlainDiv, hotkeyRouteOverBtn }));\n"
        )
        try:
            res = subprocess.run(["node", "-e", js_harness], capture_output=True, text=True, check=True)
            out = json.loads(res.stdout.strip())
            self.assertEqual(out["hudConvView"], root_cid)
            self.assertEqual(out["hudPlainDiv"], root_cid)
            self.assertEqual(out["hudRouteOverBtn"], root_cid)
            self.assertEqual(out["hotkeyConvView"], root_cid)
            self.assertEqual(out["hotkeyPlainDiv"], root_cid)
            self.assertEqual(out["hotkeyRouteOverBtn"], root_cid)
        except FileNotFoundError:
            self.skipTest("node not installed")

if __name__ == "__main__":
    unittest.main()
