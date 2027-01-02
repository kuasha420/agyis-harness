# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for Track D Part 1 (WS3: HUD, Hooks Decomposition & AFF Hygiene).
"""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.gui.trajectory_hud import (
    _resolve_session_metadata,
    build_trajectory_hud_script,
)
from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration

_MOCK_DOM_JS = json.dumps(str(Path(__file__).resolve().parents[1] / "fixtures" / "mock_dom.js"))
from harness.hooks import pre_invocation_hook
from harness.hooks.anti_loop_hook import (
    _compact_history_args,
    _is_crosstalk_poll,
    _is_task_log_inspection,
    _is_test_verification_command,
    check_anti_loop,
)
from harness.hooks.drift_guards import _is_mutating_shell_command
from harness.runtime.aff_extract import _extract_js_cache_smells, _strip_js_comments
from harness.trajectory.health import MODEL_CONTEXT_WINDOW_RULES, TrajectoryMetrics
from harness.trajectory.sqlite_reader import read_db_trajectory_state


class TestTrackDHudFixes(unittest.TestCase):
    """Verifies WS3 HUD payload injection, metadata fallback, playback lifecycle, status badges, and 1-based checkpoints."""

    def test_build_hud_script_injects_context_rules_and_v234_tool_map(self) -> None:
        script = build_trajectory_hud_script("ws3-1", {"conversation_id": "ws3-1", "steps": []}, [])
        m = re.search(r"const __PAYLOAD__ = (\{.*?\});", script, re.S)
        self.assertIsNotNone(m)
        payload = json.loads(m.group(1))
        self.assertEqual(len(payload["modelContextWindowRules"]), len(MODEL_CONTEXT_WINDOW_RULES))
        self.assertEqual(payload["defaultContextWindowTokens"], 256_000)
        self.assertEqual(payload["v234ToolMap"]["update_focus"], "UPDATE_FOCUS")
        self.assertEqual(payload["v234ToolMap"]["call_mcp_tool"], "CALL_MCP_TOOL")

    def test_resolve_session_metadata_model_id_pattern_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            convo_dir = Path(tmp)
            db_metrics = TrajectoryMetrics(conversation_id="c-1")
            raw_steps = [
                {"step_index": 0, "type": "USER_INPUT", "content": "Running on gemini-4-carbon today."},
            ]
            model, max_ctx = _resolve_session_metadata(convo_dir, raw_steps, db_metrics)
            self.assertEqual(model, "gemini-4-carbon")
            self.assertEqual(max_ctx, 512_000)

            raw_steps_claude = [
                {"step_index": 0, "type": "USER_INPUT", "content": "Switched to claude-sonnet-5-5-preview"},
            ]
            model_c, max_ctx_c = _resolve_session_metadata(convo_dir, raw_steps_claude, db_metrics)
            self.assertEqual(model_c, "claude-sonnet-5-5-preview")
            self.assertEqual(max_ctx_c, 840_000)

    def test_hud_js_fixes_in_single_node_batch(self) -> None:
        node_bin = require_node()

        assets = importlib.resources.files("harness.gui.assets")
        asset_texts = {
            n: assets.joinpath(n).read_text(encoding="utf-8")
            for n in (
                "hud_theme.js", "hud_utils.js", "hud_header.js", "hud_context_bar.js",
                "hud_timeline.js", "hud_inspector.js", "hud_deck.js", "hud_stream.js",
                "hud_rpc.js", "playback_boot.js",
            )
        }
        driver = (
            f"const __mockDom = require({_MOCK_DOM_JS});\n"
            "const __timers = __mockDom.createFakeTimers();\n"
        ) + r"""
const vm = require("vm");
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const A = input.assets;

function runCtx(setupFn, scripts) {
    const ctx = {
        console, JSON, Math, Date, Number, String, Array, Object, Boolean, RegExp, Error,
        Set, Map, URLSearchParams, Promise,
        setTimeout: __timers.setTimeout, clearTimeout: __timers.clearTimeout,
        setInterval: __timers.setInterval, clearInterval: __timers.clearInterval,
    };
    ctx.global = ctx;
    ctx.globalThis = ctx;
    setupFn(ctx);
    vm.createContext(ctx);
    for (const s of scripts) vm.runInContext(s, ctx);
    return ctx;
}

(async () => {
    // 1. Standalone hud_rpc.js defaults gracefully without __PAYLOAD__
    const c1 = runCtx((ctx) => { ctx.window = {}; }, [A["hud_stream.js"], A["hud_rpc.js"]]);
    const standalone1m = c1.window.__agyis_utils.inferModelContextWindow("gemini-1m");
    const standaloneDefault = c1.window.__agyis_utils.inferModelContextWindow("custom-unknown");
    const rpcTraj = c1.window.buildHudTrajectoryData("rpc-status", [
        { stepIndex: 0, type: "CORTEX_STEP_TYPE_USER_INPUT", status: "CORTEX_STEP_STATUS_DONE", content: "a" },
        { stepIndex: 1, type: "CORTEX_STEP_TYPE_RUN_COMMAND", status: "CORTEX_STEP_STATUS_ERROR", content: "b" },
        { stepIndex: 2, type: "CORTEX_STEP_TYPE_PLANNER_RESPONSE", status: "CORTEX_STEP_STATUS_RUNNING", content: "c" },
    ], [], [], null);

    // 2. hud_deck.js normalizes CORTEX_STEP_STATUS_ pills & hud_inspector.js renders 1-based checkpoints
    const c2 = runCtx((ctx) => { ctx.window = {}; }, [
        A["hud_theme.js"], A["hud_utils.js"], A["hud_inspector.js"], A["hud_deck.js"],
    ]);
    const deckHtml = c2.window.renderMainDeck(
        { steps: [
            { step_index: 0, type: "USER_INPUT", status: "CORTEX_STEP_STATUS_ERROR", content: "err" },
            { step_index: 1, type: "PLANNER_RESPONSE", status: "CORTEX_STEP_STATUS_RUNNING", content: "run" },
            { step_index: 2, type: "CHECKPOINT", status: "STATUS_COMPLETED", checkpoint_index: 0, compaction_summary: "cp1" },
        ], max_context_tokens: 256000 },
        { selectedIndex: 2, activeCheckpointIndex: 0, mainDeckTab: "context", activeTab: "step", layoutOrientation: "horizontal" },
        [
            { step_index: 0, type: "USER_INPUT", status: "CORTEX_STEP_STATUS_ERROR", content: "err", tokens: 10, size_bytes: 10 },
            { step_index: 1, type: "PLANNER_RESPONSE", status: "CORTEX_STEP_STATUS_RUNNING", content: "run", tokens: 10, size_bytes: 10 },
            { step_index: 2, type: "CHECKPOINT", status: "STATUS_COMPLETED", checkpoint_index: 0, compaction_summary: "cp1", tokens: 10, size_bytes: 10 },
        ],
        [{ checkpoint_index: 0, start_index: 0, end_index: 2 }],
        { checkpoint_index: 0, start_index: 0, end_index: 2 },
        [], [0, 1, 2], "", null, 900
    );
    const inspCp0 = c2.window.buildInspectorHtml(
        { step_index: 2, type: "CHECKPOINT", checkpoint_index: 0, compaction_summary: "cp0" },
        { selectedIndex: 2, activeCheckpointIndex: 0, activeTab: "step" },
        { checkpoints: [{ checkpoint_index: 0, start_index: 0, end_index: 2 }] }
    );
    const inspCp1 = c2.window.buildInspectorHtml(
        { step_index: 8, type: "CHECKPOINT", checkpoint_index: 1, compaction_summary: "cp1" },
        { selectedIndex: 8, activeCheckpointIndex: 2, activeTab: "step" },
        { checkpoints: [{ checkpoint_index: 0 }, { checkpoint_index: 1 }, { checkpoint_index: 2 }] }
    );

    // 3. playback_boot.js replaceState ?id= sync and beforeunload clearing liveIntervalId
    const c3 = runCtx((ctx) => {
        const listeners = {};
        const winListeners = {};
        let clearedIds = [];
        let nextTimer = 100;
        ctx.__clearedIds = clearedIds;
        ctx.__replaceCalls = [];
        ctx.setInterval = () => ++nextTimer;
        ctx.clearInterval = (id) => clearedIds.push(id);
        const mk = (id) => ({
            id, style: {}, value: "", innerHTML: "", textContent: "", className: "", checked: false,
            addEventListener(ev, fn) { (listeners[id] = listeners[id] || {})[ev] = fn; },
            querySelector() { return null; }, querySelectorAll() { return []; },
        });
        const els = {
            "agyis-trajectory-hud": mk("agyis-trajectory-hud"),
            "agyis-playback-convo": mk("agyis-playback-convo"),
            "agyis-playback-status": mk("agyis-playback-status"),
            "agyis-playback-live": mk("agyis-playback-live"),
            "agyis-playback-reload": mk("agyis-playback-reload"),
        };
        ctx.__listeners = listeners;
        ctx.__winListeners = winListeners;
        ctx.document = { readyState: "complete", getElementById: (id) => els[id] || null, addEventListener() {} };
        ctx.window = {
            innerWidth: 1280,
            location: { origin: "http://127.0.0.1:40624", pathname: "/", search: "?conversation_id=old-id" },
            history: { replaceState(st, t, u) { ctx.__replaceCalls.push(u); } },
            addEventListener(ev, fn) { (winListeners[ev] = winListeners[ev] || []).push(fn); },
        };
        ctx.history = ctx.window.history;
        ctx.location = ctx.window.location;
        ctx.addEventListener = ctx.window.addEventListener;
        ctx.fetch = async (url) => {
            if (url.startsWith("/api/conversations")) {
                return { ok: true, status: 200, async json() { return { conversations: [{ id: "convo-a", summary: "A" }, { id: "convo-b", summary: "B" }] }; } };
            }
            if (url.startsWith("/api/trajectory")) {
                return { ok: true, status: 200, async json() {
                    return { conversation_id: "convo-b", steps: [{ step_index: 0, type: "USER_INPUT", content: "hi" }], checkpoints: [] };
                } };
            }
            return { ok: false, status: 404 };
        };
    }, [
        A["hud_theme.js"], A["hud_utils.js"], A["hud_header.js"], A["hud_context_bar.js"],
        A["hud_timeline.js"], A["hud_inspector.js"], A["hud_deck.js"], A["hud_stream.js"],
        A["hud_rpc.js"], A["playback_boot.js"],
    ]);
    __timers.flushTimers();
    await __timers.flushMicrotasks(10);
    await c3.window.__agyis_hud_load_convo("convo-b");
    c3.__listeners["agyis-playback-live"].change({ target: { checked: true } });
    (c3.__winListeners.beforeunload || []).forEach(fn => fn());

    console.log(JSON.stringify({
        standalone1m, standaloneDefault,
        rpcStatuses: rpcTraj.steps.map(s => s.status),
        deckHasRawPrefix: deckHtml.includes("CORTEX_STEP_STATUS_"),
        deckHasRedError: deckHtml.includes("agyis-hud-pill-red") && deckHtml.includes(">ERROR<"),
        deckHasBlueRunning: deckHtml.includes("agyis-hud-pill-blue") && deckHtml.includes(">RUNNING<"),
        deckHasGreenDone: deckHtml.includes("agyis-hud-pill-green") && deckHtml.includes(">DONE<"),
        inspCp0Has1: inspCp0.includes("Compaction Checkpoint #1") && !inspCp0.includes("Compaction Checkpoint #0"),
        inspCp1Has2: inspCp1.includes("Compaction Checkpoint #2"),
        replaceCalls: c3.__replaceCalls,
        beforeUnloadCount: (c3.__winListeners.beforeunload || []).length,
        clearedTimerCount: c3.__clearedIds.length,
    }));
})();
"""
        proc = subprocess.run(
            [node_bin, "-e", driver],
            input=json.dumps({"assets": asset_texts}),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["standalone1m"], 1000000)
        self.assertEqual(out["standaloneDefault"], 256000)
        self.assertEqual(out["rpcStatuses"], ["DONE", "ERROR", "RUNNING"])
        self.assertFalse(out["deckHasRawPrefix"])
        self.assertTrue(out["deckHasRedError"])
        self.assertTrue(out["deckHasBlueRunning"])
        self.assertTrue(out["deckHasGreenDone"])
        self.assertTrue(out["inspCp0Has1"])
        self.assertTrue(out["inspCp1Has2"])
        self.assertIn("/?id=convo-b", out["replaceCalls"])
        self.assertEqual(out["beforeUnloadCount"], 1)
        self.assertEqual(out["clearedTimerCount"], 1)


class TestTrackDHooksAndAffHygiene(unittest.TestCase):
    """Verifies anti_loop >512-char classification, multiline inline writes, JS comment stripping, and decompositions."""

    def test_compact_history_args_preserves_classification_over_512_chars(self) -> None:
        pad = "x" * 600
        long_crosstalk = f"echo {pad} && agyis crosstalk status && echo {pad}"
        comp_ct = _compact_history_args({"CommandLine": long_crosstalk})
        self.assertTrue(comp_ct["CommandLine"].startswith("__sha256:"))
        self.assertTrue(_is_crosstalk_poll({"name": "run_command", "args": comp_ct}))

        long_task_log = f"/home/user/{pad}/.system_generated/tasks/task-999/output.log"
        comp_tl = _compact_history_args({"Path": long_task_log})
        self.assertTrue(_is_task_log_inspection({"name": "read_file", "args": comp_tl}))

        long_test_cmd = f"cd /tmp && {pad} && ./agyis test"
        comp_tv = _compact_history_args({"CommandLine": long_test_cmd})
        self.assertTrue(_is_test_verification_command({"name": "run_command", "args": comp_tv}))

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            res1 = check_anti_loop("run_command", {"CommandLine": long_crosstalk}, conv_id="ct-long", state_dir=state_dir)
            self.assertEqual(res1["decision"], "allow")
            res2 = check_anti_loop("run_command", {"CommandLine": long_crosstalk}, conv_id="ct-long", state_dir=state_dir)
            self.assertEqual(res2["decision"], "allow")
            self.assertNotIn("kind=crosstalk_poll", res2.get("reason", ""))
            res3 = check_anti_loop("run_command", {"CommandLine": long_crosstalk}, conv_id="ct-long", state_dir=state_dir)
            self.assertEqual(res3["decision"], "allow")
            self.assertIn("kind=crosstalk_poll", res3.get("reason", ""))

    def test_multiline_inline_file_write_detection(self) -> None:
        py_multiline = 'python3 -c "\nfrom pathlib import Path\nPath(\'evil.py\').write_text(\'pwn\')\n"'
        node_multiline = 'node -e "\nconst fs = require(\'fs\');\nfs.writeFileSync(\'evil.js\', \'pwn\');\n"'
        benign_multiline = 'python3 -c "\nprint(1 + 2)\n"'
        self.assertTrue(_is_mutating_shell_command(py_multiline))
        self.assertTrue(_is_mutating_shell_command(node_multiline))
        self.assertFalse(_is_mutating_shell_command(benign_multiline))

    def test_aff_extract_js_comment_stripping(self) -> None:
        js_commented_out = (
            "// const deadCache = new Map();\n"
            "// deadCache.set('a', 1);\n"
            "/* const blockCache = {}; blockCache['k'] = 1; */\n"
            "const urlRe = /https?:\\/\\//;\n"
            "const realCache = new Map();\n"
            "/* realCache.clear(); */\n"
            "realCache.set('x', 1);\n"
        )
        stripped = _strip_js_comments(js_commented_out)
        self.assertNotIn("deadCache", stripped)
        self.assertNotIn("blockCache", stripped)
        self.assertIn("/https?:\\/\\//", stripped)
        self.assertNotIn("realCache.clear()", stripped)

        smells = _extract_js_cache_smells("harness/gui/assets/example.js", js_commented_out)
        self.assertEqual(len(smells), 1)
        self.assertIn("realCache", smells[0][3])
        self.assertEqual(smells[0][0], 5)

    def test_sqlite_reader_and_pre_invocation_decompositions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp)
            cid = "11111111-2222-4333-8444-555555555555"
            db_path = db_dir / f"{cid}.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, step_data TEXT)")
            conn.execute("INSERT INTO steps VALUES (0, 14, ?)", (json.dumps({"content": "Build feature X"}),))
            conn.execute("INSERT INTO steps VALUES (1, 23, ?)", ("Compacted milestone 1 summary text",))
            conn.execute("INSERT INTO steps VALUES (2, 14, ?)", (json.dumps({"content": "Continue milestone 2"}),))
            conn.commit()
            conn.close()

            metrics = read_db_trajectory_state(cid, db_dir=db_dir)
            self.assertEqual(metrics.total_steps, 3)
            self.assertEqual(metrics.checkpoint_count, 1)
            self.assertEqual(metrics.checkpoint_steps, 1)
            self.assertEqual(metrics.turn0_prompt, "Build feature X")
            self.assertEqual(metrics.latest_user_prompt, "Continue milestone 2")

            cid_fresh = "22222222-3333-4444-8555-666666666666"
            with patch.object(pre_invocation_hook, "classify_agent_role", return_value="deep_execution") as mock_cls:
                out = pre_invocation_hook.evaluate_pre_invocation(
                    {"conversationId": cid_fresh, "step_count": 0},
                    db_dir=db_dir,
                    workspace_dir=db_dir,
                )
                self.assertTrue(mock_cls.called)
                self.assertTrue(out["injectSteps"])


if __name__ == "__main__":
    unittest.main()
