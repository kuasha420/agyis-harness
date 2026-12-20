#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Bug Bash GUI E2E Suite — ConnectRPC Streaming (F12).
Executes real harness/gui/assets/hud_stream.js and hud_rpc.js inside Node.js.
(Legacy Electron CDP WebSocket tests were removed in v2.1.0.)
"""

from __future__ import annotations

import importlib.resources
import json
import shutil
import subprocess
import unittest


_RPC_PREAMBLE = r"""
const window = {
    location: { origin: "https://127.0.0.1:40623", pathname: "/c/convo-1", search: "" },
    __APP_CONFIG__: {},
    addEventListener() {},
    removeEventListener() {},
};
global.window = window;
const _rafQueue = [];
global.requestAnimationFrame = (cb) => { _rafQueue.push(cb); return _rafQueue.length; };
global.cancelAnimationFrame = () => {};
global.__flushRaf = () => {
    while (_rafQueue.length) {
        const cb = _rafQueue.shift();
        cb(performance.now());
    }
};
global.makeConnectFrame = (flags, objOrStr) => {
    const str = typeof objOrStr === "string" ? objOrStr : JSON.stringify(objOrStr);
    const body = new TextEncoder().encode(str);
    const out = new Uint8Array(5 + body.length);
    out[0] = flags;
    new DataView(out.buffer).setUint32(1, body.length, false);
    out.set(body, 5);
    return out;
};
global.makeMockStreamResponse = (frames) => {
    let idx = 0;
    return {
        ok: true,
        status: 200,
        body: {
            getReader() {
                return {
                    async read() {
                        if (idx < frames.length) return { done: false, value: frames[idx++] };
                        return { done: true, value: undefined };
                    }
                };
            }
        }
    };
};
"""


class TestBugBashGuiRpc(unittest.TestCase):
    """Real Node.js ConnectRPC (hud_stream.js + hud_rpc.js) E2E tests (F12)."""

    def _run_node(self, js_body: str) -> dict:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary unavailable in PATH")
        script = f"{_RPC_PREAMBLE}\n(async () => {{\n{js_body}\n}})();\n"
        proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, timeout=5, check=False)
        self.assertEqual(proc.returncode, 0, f"Node harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        return json.loads(lines[-1])

    def test_t1_f12_01_02_04_05_connect_client_framing_csrf_and_stream(self) -> None:
        """F12.1, F12.2, F12.4, F12.5: Executes real InSituConnectClient Connect framing, CSRF header, and streaming."""
        stream_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_stream.js")))
        rpc_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_rpc.js")))
        res = self._run_node(f"""
        const fs = require('fs');
        eval(fs.readFileSync({stream_path}, 'utf8'));
        eval(fs.readFileSync({rpc_path}, 'utf8'));

        let capturedUrl = null;
        let capturedHeaders = null;
        let capturedBody = null;
        const frames = [
            makeConnectFrame(0x00, {{ update: {{ conversationId: "convo-1", mainTrajectoryUpdate: {{ stepsUpdate: {{ indices: [0], steps: [{{ stepIndex: 0, type: "CORTEX_STEP_TYPE_USER_INPUT", content: "hello" }}], totalLength: 1 }} }} }} }}),
            makeConnectFrame(0x02, {{}})
        ];
        global.fetch = async (url, init) => {{
            capturedUrl = url;
            capturedHeaders = init.headers;
            capturedBody = init.body;
            return makeMockStreamResponse(frames);
        }};

        const client = new window.InSituConnectClient({{ port: 42161, csrfToken: "csrf-secret-xyz" }});
        let seenStates = [];
        await client.streamConversation("convo-1", (st) => {{
            seenStates.push({{ convoId: st.conversationId, steps: st.stepsInSlice.length }});
        }});
        global.__flushRaf();

        const view = new DataView(capturedBody.buffer, capturedBody.byteOffset, 5);
        const envelopeFlags = capturedBody[0];
        const envelopeLen = view.getUint32(1, false);
        const decodedReq = JSON.parse(new TextDecoder().decode(capturedBody.slice(5)));

        console.log(JSON.stringify({{
            port: client.port,
            capturedUrl,
            csrfHeader: capturedHeaders["x-codeium-csrf-token"],
            envelopeFlags,
            envelopeLen,
            bodyLen: capturedBody.length - 5,
            reqConvoId: decodedReq.conversationId,
            seenStates
        }}));
        """)
        self.assertEqual(res["port"], 42161)
        self.assertIn("StreamAgentStateUpdates", res["capturedUrl"])
        self.assertEqual(res["csrfHeader"], "csrf-secret-xyz")
        self.assertEqual(res["envelopeFlags"], 0)
        self.assertEqual(res["envelopeLen"], res["bodyLen"])
        self.assertEqual(res["reqConvoId"], "convo-1")
        self.assertEqual(res["seenStates"], [{"convoId": "convo-1", "steps": 1}])

    def test_t1_f12_03_stream_render_coordinator_raf_batching(self) -> None:
        """F12.3: Real StreamRenderCoordinator coalesces synchronous bursts into a single RAF callback."""
        stream_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_stream.js")))
        rpc_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_rpc.js")))
        res = self._run_node(f"""
        const fs = require('fs');
        eval(fs.readFileSync({stream_path}, 'utf8'));
        eval(fs.readFileSync({rpc_path}, 'utf8'));

        let renderCalls = 0;
        let lastStepCount = 0;
        const coord = new window.StreamRenderCoordinator((st) => {{
            renderCalls++;
            lastStepCount = st.stepsInSlice.length;
        }});
        for (let i = 0; i < 5; i++) {{
            coord.ingestUpdate({{
                conversationId: "c-raf",
                mainTrajectoryUpdate: {{ stepsUpdate: {{ indices: [i], steps: [{{ stepIndex: i }}], totalLength: i + 1 }} }}
            }});
        }}
        const beforeRaf = renderCalls;
        global.__flushRaf();
        console.log(JSON.stringify({{ beforeRaf, afterRaf: renderCalls, lastStepCount }}));
        """)
        self.assertEqual(res["beforeRaf"], 0)
        self.assertEqual(res["afterRaf"], 1)
        self.assertEqual(res["lastStepCount"], 5)

    def test_t2_f12_01_to_05_connect_boundaries(self) -> None:
        """F12.B1-B5: Real hud_stream.js + hud_rpc.js handles 100KB Connect frame, AbortController cancel, null delta, burst, empty CSRF."""
        stream_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_stream.js")))
        rpc_path = json.dumps(str(importlib.resources.files("harness.gui.assets").joinpath("hud_rpc.js")))
        res = self._run_node(f"""
        const fs = require('fs');
        eval(fs.readFileSync({stream_path}, 'utf8'));
        eval(fs.readFileSync({rpc_path}, 'utf8'));

        // B5: Missing CSRF omits header
        let headersNoCsrf = null;
        const bigText = "X".repeat(100000);
        const bigFrame = makeConnectFrame(0x00, {{
            update: {{
                conversationId: "c-big",
                mainTrajectoryUpdate: {{ stepsUpdate: {{ indices: [0], steps: [{{ stepIndex: 0, content: bigText }}], totalLength: 1 }} }}
            }}
        }});
        global.fetch = async (_url, init) => {{
            headersNoCsrf = init.headers;
            return makeMockStreamResponse([bigFrame, makeConnectFrame(0x02, {{}})]);
        }};
        const client = new window.InSituConnectClient({{ port: 40623, csrfToken: "" }});
        let bigContentLen = 0;
        await client.streamConversation("c-big", (st) => {{
            bigContentLen = st.stepsInSlice[0].content.length;
        }});
        global.__flushRaf();

        // B2: Switching conversation aborts prior AbortController signal
        let firstSignal = null;
        global.fetch = (_url, init) => {{
            if (!firstSignal) {{
                firstSignal = init.signal;
                return new Promise(() => {{}}); // stays pending until aborted
            }}
            return Promise.resolve(makeMockStreamResponse([makeConnectFrame(0x02, {{}})]));
        }};
        client.streamConversation("c-first", () => {{}}).catch(() => {{}});
        const abortedBefore = firstSignal.aborted;
        await client.streamConversation("c-second", () => {{}});
        const abortedAfter = firstSignal.aborted;

        // B3 & B4: Null delta ignored; 25 rapid deltas coalesce
        let calls = 0;
        const coord = new window.StreamRenderCoordinator(() => {{ calls++; }});
        coord.ingestUpdate(null);
        global.__flushRaf();
        const afterNull = calls;
        for (let i = 0; i < 25; i++) {{
            coord.ingestUpdate({{ conversationId: "c-burst", mainTrajectoryUpdate: {{ stepsUpdate: {{ indices: [i], steps: [{{ stepIndex: i }}], totalLength: i + 1 }} }} }});
        }}
        global.__flushRaf();

        console.log(JSON.stringify({{
            hasCsrfHeader: Object.prototype.hasOwnProperty.call(headersNoCsrf, "x-codeium-csrf-token"),
            bigContentLen,
            abortedBefore,
            abortedAfter,
            afterNull,
            burstFlushes: calls
        }}));
        """)
        self.assertFalse(res["hasCsrfHeader"])
        self.assertEqual(res["bigContentLen"], 100000)
        self.assertFalse(res["abortedBefore"])
        self.assertTrue(res["abortedAfter"])
        self.assertEqual(res["afterNull"], 0)
        self.assertEqual(res["burstFlushes"], 1)


if __name__ == "__main__":
    unittest.main()
