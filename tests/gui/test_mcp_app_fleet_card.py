# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for Phase 2A Live Self-Polling Inline MCP App Fleet Card
(`show_fleet_card`, `app_load_fleet_card`, `harness/gui/mcp_app_fleet.py`, and
`renderFleetLive` in `harness/gui/assets/mcp_app_card.html`).
"""

from __future__ import annotations

import importlib.resources
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional
import unittest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.mcp_tools import FleetToolsContext
from harness.gui.mcp_app import CARD_RESOURCE_URI, MCPAppServer
from harness.gui.mcp_app_fleet import (
    DEFAULT_POLL_INTERVAL_MS,
    FLEET_CARD_TYPE,
    MAX_ACTIVITY_CHARS,
    MAX_CARD_MEMBERS,
    MAX_POST_PREVIEW_CHARS,
    OPEN_BOARD_URI,
    _sanitize_text,
    build_fleet_live_snapshot,
)
from tests._ci_timing import ci_budget


class _IsolatedEnv:
    """Hermetic environment isolator for MCP App Fleet Card tests."""

    def __init__(self, state_dir: Path, extra: Optional[Dict[str, str]] = None) -> None:
        self._state_dir = state_dir
        self._extra = extra or {}
        self._saved: Dict[str, Optional[str]] = {}

    def __enter__(self) -> _IsolatedEnv:
        keys = {
            "AGYIS_CONFIG_DIR",
            "AGYIS_HARNESS_STATE_DIR",
            "AGYIS_DATA_DIR",
            "AGYIS_RELEASE_CHANNEL",
            "AGYIS_FEATURES",
            "AGYIS_FLEET_BOARD_DB",
            "AGYIS_UX_SURFACE",
            "ANTIGRAVITY_SURFACE",
            "ANTIGRAVITY_CLI",
            "AGY_CLI",
            *self._extra.keys(),
        }
        for key in list(os.environ):
            if key.startswith("AGYIS_FEATURE_"):
                keys.add(key)
        for key in keys:
            self._saved[key] = os.environ.get(key)
            os.environ.pop(key, None)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self._state_dir)
        for key, val in self._extra.items():
            os.environ[key] = val
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for key, orig in self._saved.items():
            if orig is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = orig


class TestMCPAppFleetCard(unittest.TestCase):
    """Offline <1.0s tests for live self-polling MCP App Fleet Card."""

    def _call_tool(
        self,
        server: MCPAppServer,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        req_id: int = 10,
    ) -> Dict[str, Any]:
        resp = server.handle_message({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        })
        assert resp is not None
        return resp["result"]

    def test_tool_registration_meta_and_client_gating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            for d in (ws_dir, state_dir, brain_dir):
                d.mkdir(parents=True, exist_ok=True)
            board_db = FleetBoardDB(root / "board.db")

            with _IsolatedEnv(state_dir, {"AGYIS_RELEASE_CHANNEL": "stable"}):
                # UI-capable host receives both tools with exact SEP-1865 _meta.ui
                ui_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    fleet_context=FleetToolsContext(board_db=board_db, auto_launch=False),
                    fleet_auto_launch=False,
                )
                ui_srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
                })
                tools_resp = ui_srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert tools_resp is not None
                tools = {t["name"]: t for t in tools_resp["result"]["tools"]}

                self.assertIn("show_fleet_card", tools)
                self.assertIn("app_load_fleet_card", tools)

                show_def = tools["show_fleet_card"]
                self.assertEqual(show_def["_meta"], {"ui": {"resourceUri": CARD_RESOURCE_URI}})
                self.assertTrue(show_def["annotations"]["readOnlyHint"])
                self.assertFalse(show_def["annotations"]["destructiveHint"])
                self.assertFalse(show_def["inputSchema"]["additionalProperties"])

                load_def = tools["app_load_fleet_card"]
                self.assertEqual(load_def["_meta"], {"ui": {"visibility": ["app"]}})
                self.assertTrue(load_def["annotations"]["readOnlyHint"])
                self.assertFalse(load_def["annotations"]["destructiveHint"])
                self.assertFalse(load_def["inputSchema"]["additionalProperties"])

                # Non-UI CLI client sees show_fleet_card (without _meta) and NOT app_load_fleet_card
                cli_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    fleet_context=FleetToolsContext(board_db=board_db, auto_launch=False),
                    fleet_auto_launch=False,
                )
                cli_srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {}},
                })
                cli_list = cli_srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                assert cli_list is not None
                cli_tools = {t["name"]: t for t in cli_list["result"]["tools"]}
                self.assertIn("show_fleet_card", cli_tools)
                self.assertNotIn("_meta", cli_tools["show_fleet_card"])
                self.assertNotIn("app_load_fleet_card", cli_tools)

                blocked = self._call_tool(cli_srv, "app_load_fleet_card", {}, req_id=3)
                self.assertTrue(blocked["isError"])

            # HUD disabled hides & blocks both fleet card tools cleanly
            with _IsolatedEnv(
                state_dir,
                {"AGYIS_RELEASE_CHANNEL": "stable", "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "0"},
            ):
                off_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    fleet_context=FleetToolsContext(board_db=board_db, auto_launch=False),
                    fleet_auto_launch=False,
                )
                off_list = off_srv.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
                assert off_list is not None
                off_names = {t["name"] for t in off_list["result"]["tools"]}
                self.assertNotIn("show_fleet_card", off_names)
                self.assertNotIn("app_load_fleet_card", off_names)
                self.assertTrue(self._call_tool(off_srv, "show_fleet_card", {}, req_id=5)["isError"])
                self.assertTrue(self._call_tool(off_srv, "app_load_fleet_card", {}, req_id=6)["isError"])

    def test_snapshot_payload_accuracy_sanitization_cli_surface_and_empty_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir, state_dir, brain_dir = root / "ws", root / "state", root / "brain"
            for d in (ws_dir, state_dir, brain_dir):
                d.mkdir(parents=True, exist_ok=True)
            db_path = root / "board.db"
            board_db = FleetBoardDB(db_path)

            with _IsolatedEnv(
                state_dir,
                {"AGYIS_RELEASE_CHANNEL": "stable", "AGYIS_FLEET_BOARD_DB": str(db_path)},
            ):
                srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    fleet_context=FleetToolsContext(board_db=board_db, auto_launch=False),
                    fleet_auto_launch=False,
                )
                srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
                })

                # 1. Empty board graceful fallback (zero fleets)
                empty_res = self._call_tool(srv, "show_fleet_card", {}, req_id=10)
                self.assertNotIn("isError", empty_res)
                empty_sc = empty_res["structuredContent"]
                self.assertEqual(empty_sc["card_type"], FLEET_CARD_TYPE)
                self.assertEqual(empty_sc["fleet_id"], "")
                self.assertEqual(empty_sc["status"], "done")
                self.assertEqual(empty_sc["active_workers"], 0)
                self.assertEqual(empty_sc["total_workers"], 0)
                self.assertEqual(empty_sc["members"], [])
                self.assertIsNone(empty_sc["latest_post"])
                self.assertEqual(empty_sc["open_board"], OPEN_BOARD_URI)
                self.assertEqual(empty_sc["poll_interval_ms"], DEFAULT_POLL_INTERVAL_MS)
                self.assertIn("No active fleet", empty_res["content"][0]["text"])

                # Missing DB path fallback (does not raise) & sanitizer boundary contracts
                missing_snap = build_fleet_live_snapshot(None)
                self.assertEqual(missing_snap["status"], "done")
                self.assertEqual(missing_snap["members"], [])
                self.assertEqual(_sanitize_text(None, 72), "")
                self.assertEqual(_sanitize_text("unbounded", 0), "unbounded")

                # 2. Populate done fleet + active fleet with ANSI/long activity & >16 members
                done_fleet = board_db.create_fleet("Completed Release", fleet_id="fleet_done_01", status="done")
                board_db.upsert_member(
                    done_fleet["fleet_id"], "old-worker", node_alias="box1", state="stopped", steps=5, tokens_used=1200
                )

                active_fleet = board_db.create_fleet("Phase 2 Live Card Mission", fleet_id="fleet_live_02", status="active")
                fid = active_fleet["fleet_id"]
                board_db.upsert_member(
                    fid, "coordinator", node_alias="anchor", role="coordinator", state="waiting", steps=2, tokens_used=3000
                )
                board_db.upsert_member(
                    fid, "lead-coord", node_alias="anchor", role="coordinator", state="waiting", steps=1, tokens_used=500
                )
                dirty_activity = "\x1b[32mRunning\x1b[0m\npytest   " + ("x" * 100)
                board_db.upsert_member(
                    fid, "worker-alpha", node_alias="laptop", role="worker", state="working",
                    steps=14, tokens_used=48_500, activity=dirty_activity,
                )
                board_db.upsert_member(
                    fid, "worker-beta", node_alias="gpu-rig", role="verifier", state="waiting",
                    steps=6, tokens_used=1_000_000, activity="Awaiting Gate 2 diff",
                )
                board_db.upsert_member(
                    fid, "worker-gamma", node_alias="laptop", role="worker", state="killed",
                    steps=3, tokens_used=4_100, activity="Superseded",
                )
                # Add extra workers so total members exceed MAX_CARD_MEMBERS (16)
                for idx in range(15):
                    board_db.upsert_member(
                        fid, f"extra-{idx:02d}", node_alias="node-z", role="worker", state="stopped",
                        steps=idx, tokens_used=idx * 100,
                    )

                long_post = "Verified live card telemetry\nwith full details " + ("y" * 160)
                p1 = board_db.post_message(fid, "worker-alpha", long_post, kind="post")

                # Measure snapshot latency (<5ms typical; assert generous <50ms upper bound for CI)
                t0 = time.perf_counter()
                snap = build_fleet_live_snapshot(board_db)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(elapsed_ms, ci_budget(50.0))

                self.assertEqual(snap["fleet_id"], fid)
                self.assertEqual(snap["title"], "Phase 2 Live Card Mission")
                self.assertEqual(snap["status"], "active")
                self.assertEqual(snap["head_seq"], p1["seq"])
                self.assertEqual(snap["active_workers"], 1)
                self.assertEqual(snap["total_workers"], 18)
                self.assertEqual(len(snap["members"]), MAX_CARD_MEMBERS)

                # Active worker prioritized first and activity sanitized + capped to 72 chars
                alpha = snap["members"][0]
                self.assertEqual(alpha["name"], "worker-alpha")
                self.assertEqual(alpha["node"], "laptop")
                self.assertEqual(alpha["role"], "worker")
                self.assertEqual(alpha["state"], "working")
                self.assertEqual(alpha["steps"], 14)
                self.assertEqual(alpha["tokens"], 48_500)
                self.assertEqual(alpha["last_post_seq"], p1["seq"])
                self.assertNotIn("\x1b", alpha["activity"])
                self.assertNotIn("\n", alpha["activity"])
                self.assertLessEqual(len(alpha["activity"]), MAX_ACTIVITY_CHARS)
                self.assertTrue(alpha["activity"].endswith("…"))

                lp = snap["latest_post"]
                assert lp is not None
                self.assertEqual(lp["seq"], p1["seq"])
                self.assertEqual(lp["agent"], "worker-alpha")
                self.assertEqual(lp["kind"], "post")
                self.assertNotIn("\n", lp["text_preview"])
                self.assertLessEqual(len(lp["text_preview"]), MAX_POST_PREVIEW_CHARS)
                self.assertTrue(lp["text_preview"].endswith("…"))

                # 3. app_load_fleet_card returns fresh structuredContent
                load_res = self._call_tool(srv, "app_load_fleet_card", {"fleet_id": fid}, req_id=11)
                self.assertNotIn("isError", load_res)
                self.assertEqual(load_res["structuredContent"]["fleet_id"], fid)
                self.assertEqual(load_res["structuredContent"]["active_workers"], 1)

                # Explicit done fleet_id resolves that fleet with status='done'
                done_res = self._call_tool(srv, "app_load_fleet_card", {"fleet_id": "fleet_done_01"}, req_id=12)
                self.assertEqual(done_res["structuredContent"]["status"], "done")
                self.assertEqual(done_res["structuredContent"]["fleet_id"], "fleet_done_01")

                # 4. Desktop vs CLI surface formatting
                desk_res = self._call_tool(srv, "show_fleet_card", {"fleet_id": fid}, req_id=13)
                desk_text = desk_res["content"][0]["text"]
                self.assertIn(OPEN_BOARD_URI, desk_text)
                self.assertEqual(desk_res["structuredContent"]["card_type"], FLEET_CARD_TYPE)

                cli_explicit = self._call_tool(srv, "show_fleet_card", {"fleet_id": fid, "surface": "cli"}, req_id=14)
                cli_text = cli_explicit["content"][0]["text"]
                self.assertNotIn("sidecar://", cli_text)
                self.assertIn("| Member | Node | Role | State | Steps | Tokens | Activity |", cli_text)
                self.assertIn("`worker-alpha`", cli_text)
                self.assertIn("`WORKING`", cli_text)
                self.assertIn("| 48.5k |", cli_text)
                self.assertIn("| 1.0M |", cli_text)

                # Auto-detected CLI surface (non-UI client initialize) omits sidecar:// noise
                cli_srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    fleet_context=FleetToolsContext(board_db=board_db, auto_launch=False),
                    fleet_auto_launch=False,
                )
                cli_srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})
                cli_auto = self._call_tool(cli_srv, "show_fleet_card", {}, req_id=15)
                self.assertNotIn("sidecar://", cli_auto["content"][0]["text"])
                self.assertIn("| Member | Node | Role | State | Steps | Tokens | Activity |", cli_auto["content"][0]["text"])

                # Invalid argument validation
                self.assertTrue(self._call_tool(srv, "show_fleet_card", {"fleet_id": 123}, req_id=16)["isError"])
                self.assertTrue(self._call_tool(srv, "show_fleet_card", {"surface": "bogus"}, req_id=17)["isError"])

    def test_mcp_app_card_html_fleet_live_rendering_and_polling_lifecycle(self) -> None:
        html = importlib.resources.files("harness.gui.assets").joinpath("mcp_app_card.html").read_text(encoding="utf-8")
        for token in (
            "fleet_live",
            "renderFleetLive",
            "app_load_fleet_card",
            "app.callServerTool",
            "visibilitychange",
            "pagehide",
            "beforeunload",
            "scrollbar-width: thin",
            "@supports not (scrollbar-color: auto)",
        ):
            self.assertIn(token, html, f"mcp_app_card.html missing {token!r}")
        self.assertNotIn("innerHTML", html)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify mcp_app_card.html runtime behavior")
        assert node_bin is not None
        match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", html)
        assert match is not None

        harness_js = r"""
const posted = [];
const listeners = {};
const elements = {};
const timers = new Map();
let nextTimerId = 1;

global.setTimeout = (fn, ms) => {
  const id = nextTimerId++;
  timers.set(id, { fn, ms });
  return id;
};
global.clearTimeout = (id) => { timers.delete(id); };

function makeEl(id) {
  return {
    id, textContent: "", className: "", title: "", dataset: {},
    scrollWidth: 360, scrollHeight: 176,
    style: { display: "", setProperty() {} },
    children: [],
    appendChild(ch) { this.children.push(ch); return ch; }
  };
}
function collectText(node) {
  let out = node.textContent || "";
  for (const c of (node.children || [])) out += " " + collectText(c);
  return out;
}

global.window = {
  parent: { postMessage(msg) { posted.push(msg); } },
  addEventListener(ev, fn) { (listeners["win:" + ev] ||= []).push(fn); }
};
global.window.parent.window = global.window.parent;
global.document = {
  hidden: false,
  documentElement: makeEl("root"),
  getElementById(id) { return (elements[id] ||= makeEl(id)); },
  createElement(tag) { return makeEl("dyn:" + tag); },
  createTextNode(t) { return { textContent: String(t) }; },
  addEventListener(ev, fn) { (listeners["doc:" + ev] ||= []).push(fn); }
};
""" + match.group(1) + r"""
(async () => {
  const onMsg = listeners["win:message"][0];
  const onVis = listeners["doc:visibilitychange"][0];
  const onPageHide = listeners["win:pagehide"][0];

  // 1. Render active fleet_live card
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      card_type: "fleet_live",
      fleet_id: "fleet_abc123",
      title: "Phase 2 Parity Fleet",
      status: "active",
      head_seq: 7,
      active_workers: 1,
      total_workers: 4,
      poll_interval_ms: 2500,
      open_board: "sidecar://agyis-harness/fleet_board/",
      members: [
        { name: "w-live", node: "laptop", role: "worker", state: "working", steps: 12, tokens: 45200, last_post_seq: 7, activity: "Coding card" },
        { name: "w-wait", node: "gpu-box", role: "verifier", state: "waiting", steps: 3, tokens: 8200, last_post_seq: 5, activity: "" },
        { name: "w-stop", node: "local", role: "worker", state: "stopped", steps: 1, tokens: 900, last_post_seq: 2, activity: "" },
        { name: "w-kill", node: "node-2", role: "worker", state: "killed", steps: 0, tokens: 0, last_post_seq: 0, activity: "" }
      ],
      latest_post: { seq: 7, agent: "w-live", kind: "post", text_preview: "Added live polling card" }
    }
  } } });

  if (elements["card-title"].textContent !== "Phase 2 Parity Fleet") {
    throw new Error("Wrong title: " + elements["card-title"].textContent);
  }
  if (elements["card-badge"].textContent !== "ACTIVE · 1/4") {
    throw new Error("Wrong badge: " + elements["card-badge"].textContent);
  }
  if (elements["fleet-seq"].textContent !== "#7") {
    throw new Error("Wrong seq: " + elements["fleet-seq"].textContent);
  }
  const listText = collectText(elements["card-fleet-list"]);
  for (const tok of ["w-live", "laptop", "WORKING", "12st", "45.2k", "WAITING", "STOPPED", "KILLED"]) {
    if (!listText.includes(tok)) {
      throw new Error("Missing worker row token " + tok + " in: " + listText);
    }
  }
  const footerText = collectText(elements["card-fleet-footer"]);
  if (!footerText.includes("#7 w-live") || !footerText.includes("Added live polling card")) {
    throw new Error("Bad footer: " + footerText);
  }
  const pollTimers1 = Array.from(timers.entries()).filter(([, t]) => t.ms === 2500);
  if (pollTimers1.length !== 1) {
    throw new Error("Expected exactly 1 active 2500ms poll timer, got " + pollTimers1.length);
  }

  // 2. visibilitychange hidden pauses polling; visible resumes
  global.document.hidden = true;
  onVis();
  if (Array.from(timers.values()).some((t) => t.ms === 2500)) {
    throw new Error("Poll timer was not cleared when document.hidden=true");
  }
  global.document.hidden = false;
  onVis();
  const pollTimers2 = Array.from(timers.entries()).filter(([, t]) => t.ms === 2500);
  if (pollTimers2.length !== 1) {
    throw new Error("Poll timer did not resume when document became visible");
  }

  // 3. Fire poll timer -> sends tools/call app_load_fleet_card, then reply status=done stops polling
  const [tid, tentry] = pollTimers2[0];
  timers.delete(tid);
  tentry.fn();
  const pollReq = posted.find((m) => m.method === "tools/call" && m.params && m.params.name === "app_load_fleet_card");
  if (!pollReq || pollReq.params.arguments.fleet_id !== "fleet_abc123") {
    throw new Error("Missing app_load_fleet_card poll RPC: " + JSON.stringify(posted));
  }
  onMsg({ data: { jsonrpc: "2.0", id: pollReq.id, result: {
    structuredContent: {
      card_type: "fleet_live",
      fleet_id: "fleet_abc123",
      title: "Phase 2 Parity Fleet",
      status: "done",
      head_seq: 8,
      active_workers: 0,
      total_workers: 4,
      poll_interval_ms: 2500,
      members: [],
      latest_post: { seq: 8, agent: "coordinator", kind: "done", text_preview: "All done" }
    }
  } } });
  await Promise.resolve();
  await Promise.resolve();
  if (elements["card-badge"].textContent !== "DONE · 0/4") {
    throw new Error("Did not update badge to DONE: " + elements["card-badge"].textContent);
  }
  if (Array.from(timers.values()).some((t) => t.ms === 2500)) {
    throw new Error("Poll timer leaked after status became done");
  }

  // 4. Re-activate then pagehide clears timer cleanly
  onMsg({ data: { jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {
    structuredContent: {
      card_type: "fleet_live",
      fleet_id: "fleet_abc123",
      title: "Reopened",
      status: "active",
      head_seq: 9,
      active_workers: 1,
      total_workers: 1,
      poll_interval_ms: 2500,
      members: [],
      latest_post: null
    }
  } } });
  if (!Array.from(timers.values()).some((t) => t.ms === 2500)) {
    throw new Error("Expected poll timer after re-activating fleet");
  }
  onPageHide();
  if (timers.size !== 0) {
    throw new Error("Timers not cleared on pagehide: " + timers.size);
  }
  console.log("FLEET_LIVE_CARD_OK");
  process.exit(0);
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run([node_bin, "-"], input=harness_js, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("FLEET_LIVE_CARD_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
