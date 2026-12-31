# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for the 8 `fleet_*` MCP tools (Wave 6 Phase 2 F6),
`fleet_board_v1` kill-switch toggling, quota/cleanroom enforcement, and
`pre_invocation_hook` zero-token Fleet status pill strips.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import patch

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, WakeupCoalescer, WorkerHandle
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.mcp_tools import (
    FLEET_BOARD_FEATURE_FLAG,
    FLEET_MCP_TOOL_NAMES,
    FleetToolsContext,
    OPEN_BOARD_PILL,
    build_fleet_tool_definitions,
    is_fleet_board_enabled,
)
from harness.fleet.status import write_fleet_nodes_snapshot
from harness.gui.mcp_app import MCPAppServer, _mk_tool
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.runtime.feature_flags import set_feature_flag
from tests._ci_timing import ci_budget


def _fake_usage_ok(remaining_pct: float = 82.0) -> Any:
    def _runner(_cmd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            [],
            0,
            stdout=json.dumps({"pools": [{"pool": "gemini", "remaining_pct": remaining_pct}]}),
            stderr="",
        )

    return _runner


def _init_git_repo(repo_dir: Path, filename: str = "app.py", content: str = "x = 1\n") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, capture_output=True, text=True, check=True)
    with (repo_dir / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write("[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n")
    subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=repo_dir, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Fleet Test"], cwd=repo_dir, capture_output=True, check=True)
    (repo_dir / filename).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", filename], cwd=repo_dir, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, capture_output=True, check=True)


class _FakeAliveProc:
    def __init__(self) -> None:
        self.stdin = io.StringIO()
        self.terminated = False

    def poll(self) -> Optional[int]:
        return 0 if self.terminated else None

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: Optional[float] = None) -> int:
        return 0


class TestFleetMcpToolsAndKillSwitch(unittest.TestCase):
    """End-to-end JSON-RPC tests for all 8 `fleet_*` tools via `MCPAppServer`."""

    _template_tmp: tempfile.TemporaryDirectory[str]
    _template_ws: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._template_tmp = tempfile.TemporaryDirectory()
        cls._template_ws = Path(cls._template_tmp.name) / "repo"
        _init_git_repo(cls._template_ws)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._template_tmp.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "repo"
        shutil.copytree(self._template_ws, self.ws, ignore=shutil.ignore_patterns("*.lock"))
        self.state_dir = self.root / "state"
        self.cfg_dir = self.root / "cfg"
        self.brain_dir = self.root / "brain"
        for d in (self.state_dir, self.cfg_dir, self.brain_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.board_db = FleetBoardDB(self.root / "board.db")
        self.jobs_db = FleetJobsDB(self.root / "jobs.db")

        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": str(self.root / "data"),
                "AGYIS_FLEET_BOARD_DB": str(self.board_db.db_path),
                "AGYIS_FLEET_BOARD_URL": "",
                "AGYIS_FLEET_TOKEN": "",
                "AGYIS_FLEET_ID": "",
                "AGYIS_FLEET_WORKER": "",
                "AGYIS_FLEET_BROKER_FILE": "",
                "AGYIS_FLEET_TOKEN_FILE": "",
                "AGYIS_FLEET_NODES_FILE": "",
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURES": "",
                "AGYIS_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "",
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def _make_server(self, *, ctx: Optional[FleetToolsContext] = None) -> MCPAppServer:
        if ctx is None:
            wakes: List[Dict[str, Any]] = []
            coalescer = WakeupCoalescer(
                window_seconds=0.0,
                ls_sender=lambda cid, msg, _c: (wakes.append({"cid": cid, "msg": msg}) or {"success": True, "transport_used": "agentapi"}),
                board_db=self.board_db,
            )
            driver = FleetBoardDriver(self.board_db, wakeup_coalescer=coalescer)
            self.addCleanup(driver.close)
            ctx = FleetToolsContext(
                board_db=self.board_db,
                jobs_db=self.jobs_db,
                driver=driver,
                state_dir=self.state_dir,
                usage_runner=_fake_usage_ok(82.0),
                manifest=FleetManifest(
                    anchor="anchor",
                    nodes=[
                        FleetNode(alias="anchor", ssh_host="localhost", role="anchor", repo_roots=(str(self.ws),), is_local=True),
                        FleetNode(alias="gpu-node", ssh_host="gpu.example.test", role="worker", repo_roots=(str(self.ws),), is_local=True),
                    ],
                ),
            )
            self._wakes = wakes
        return MCPAppServer(
            brain_dir=self.brain_dir,
            workspace_root=self.ws,
            state_dir=self.state_dir,
            fleet_context=ctx,
        )

    def _call(self, srv: MCPAppServer, name: str, arguments: Dict[str, Any], req_id: int = 1) -> Dict[str, Any]:
        resp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        assert resp is not None
        return resp["result"]

    def test_kill_switch_and_independent_cli_exposure(self) -> None:
        srv = self._make_server()
        # Non-UI CLI client still receives all 8 fleet_* tools without _meta
        srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed is not None
        names = {t["name"] for t in listed["result"]["tools"]}
        self.assertTrue(FLEET_MCP_TOOL_NAMES.issubset(names))
        self.assertTrue(all("_meta" not in t for t in listed["result"]["tools"]))

        # AGYIS_FLEET_BOARD_V1=0 disables all 8 fleet_* tools cleanly
        with patch.dict(os.environ, {"AGYIS_FLEET_BOARD_V1": "0"}):
            self.assertFalse(is_fleet_board_enabled(workspace_root=self.ws))
            off_list = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            assert off_list is not None
            off_names = {t["name"] for t in off_list["result"]["tools"]}
            self.assertTrue(FLEET_MCP_TOOL_NAMES.isdisjoint(off_names))
            blocked = self._call(srv, "fleet_status", {}, req_id=4)
            self.assertTrue(blocked["isError"])
            self.assertIn("fleet_board_v1", blocked["content"][0]["text"])

        # Feature flag disable also gates cleanly
        set_feature_flag(FLEET_BOARD_FEATURE_FLAG, False, scope="workspace", workspace_root=self.ws)
        self.assertFalse(is_fleet_board_enabled(workspace_root=self.ws))
        set_feature_flag(FLEET_BOARD_FEATURE_FLAG, None, scope="workspace", workspace_root=self.ws)
        self.assertTrue(is_fleet_board_enabled(workspace_root=self.ws))

        # Disabling interactive_cockpit_mcp leaves all 8 fleet_* tools active
        with patch.dict(os.environ, {"AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "0"}):
            hud_off = srv.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/list"})
            assert hud_off is not None
            self.assertEqual({t["name"] for t in hud_off["result"]["tools"]}, FLEET_MCP_TOOL_NAMES)

    def test_all_eight_fleet_tools_full_lifecycle(self) -> None:
        srv = self._make_server()
        ctx: FleetToolsContext = srv._fleet_context

        # 1. fleet_init_session (create + resume by coordinator_cid)
        init1 = self._call(srv, "fleet_init_session", {"title": "Wave 6 Mission", "coordinator_cid": "cid-coord-1", "workspace_root": str(self.ws)})
        self.assertNotIn("isError", init1)
        fid = init1["structuredContent"]["fleet_id"]
        self.assertEqual(init1["structuredContent"]["open_board"], OPEN_BOARD_PILL)
        self.assertIn(OPEN_BOARD_PILL, init1["content"][0]["text"])

        init2 = self._call(srv, "fleet_init_session", {"coordinator_cid": "cid-coord-1"})
        self.assertTrue(init2["structuredContent"]["resumed"])
        self.assertEqual(init2["structuredContent"]["fleet_id"], fid)

        # 2. fleet_plan updates plan.json + refreshes FLEET_LEDGER.md
        plan_res = self._call(
            srv,
            "fleet_plan",
            {
                "fleet_id": fid,
                "goal": {"title": "Ship Wave 6", "line": "Verify driver, MCP tools, and landing."},
                "tasks": {"author-1": "Build feature", "verifier": "Run audits"},
                "threads": [{"id": "t1", "title": "Core", "goal": "Green gates", "tasks": ["author-1", "verifier"]}],
            },
        )
        self.assertNotIn("isError", plan_res)
        self.assertEqual(self.board_db.get_plan(fid)["goal"]["title"], "Ship Wave 6")  # type: ignore[index]
        self.assertTrue(Path(plan_res["structuredContent"]["fleet_ledger_path"]).is_file())

        # 3. fleet_add with tasks sharding, channels, and auto-posted @name briefs
        add_shards = self._call(
            srv,
            "fleet_add",
            {
                "fleet_id": fid,
                "name": "author",
                "brief": "Implement module",
                "node": "gpu-node",
                "workspace": "share",
                "channels": ["backend"],
                "tasks": ["slice A", "slice B"],
                "provision": True,
            },
        )
        self.assertNotIn("isError", add_shards)
        added_names = [m["name"] for m in add_shards["structuredContent"]["members"]]
        self.assertEqual(added_names, ["author-1", "author-2"])
        self.assertEqual(len(add_shards["structuredContent"]["brief_posts"]), 2)
        self.assertIn("@author-1", add_shards["structuredContent"]["brief_posts"][0]["text"])
        self.assertIn("Shard target: slice A", add_shards["structuredContent"]["brief_posts"][0]["text"])

        # Attach fake active stream handle to author-1 so fleet_post delivers a live multi-turn wake
        fake_proc = _FakeAliveProc()
        assert ctx.driver is not None
        ctx.driver.registry.register(
            WorkerHandle(
                fleet_id=fid,
                worker_name="author-1",
                node_alias="gpu-node",
                transport="headless_stream",
                proc=fake_proc,
                stdin=fake_proc.stdin,
                state="waiting",
            )
        )

        # 4. fleet_post wakes remote worker over stdin NDJSON + wakes Anchor coordinator
        post_w = self._call(srv, "fleet_post", {"fleet_id": fid, "text": "@author-1 check #1", "channel": "backend"})
        self.assertNotIn("isError", post_w)
        self.assertEqual(post_w["structuredContent"]["wake_targets"], ["author-1"])
        # Under heavy parallel load, the background PeerWakeupRelay thread may claim
        # seq before deliver_followup() and flush stream.write() moments later.
        deadline = time.monotonic() + ci_budget(1.0)
        written: List[Dict[str, Any]] = []
        while time.monotonic() < deadline:
            raw_lines = [
                ln.strip()
                for ln in fake_proc.stdin.getvalue().splitlines(keepends=True)
                if ln.endswith("\n") and ln.strip()
            ]
            if raw_lines:
                written = [json.loads(ln) for ln in raw_lines]
                break
            time.sleep(0.005)
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0]["event"], "user")
        self.assertIn("check #1", written[0]["message"]["content"])

        post_c = self._call(
            srv,
            "fleet_post",
            {"fleet_id": fid, "agent": "author-1", "text": "@coordinator [done] committed branch"},
        )
        self.assertNotIn("isError", post_c)
        self.assertEqual(len(self._wakes), 1)
        self.assertEqual(self._wakes[0]["cid"], "cid-coord-1")

        # 5. fleet_read (paging since=0 + status=true compact table)
        rd_msgs = self._call(srv, "fleet_read", {"fleet_id": fid, "since": 0, "limit": 10})
        self.assertGreaterEqual(rd_msgs["structuredContent"]["count"], 4)
        rd_status = self._call(srv, "fleet_read", {"fleet_id": fid, "status": True})
        self.assertIn("| `author-1` |", rd_status["content"][0]["text"])

        # 6. fleet_status merges roster + cached fleet_nodes.json hardware/GPU + quota + pill
        (self.state_dir / "fleet_nodes.json").write_text(
            json.dumps({
                "nodes": [{"alias": "gpu-node", "reachable": True, "cpu_load": "0.42", "ram_used_mb": 4096, "ram_total_mb": 32768, "gpu": "NVIDIA RTX 4090"}],
                "quota": {"decision": "allow", "remaining_pct": 82.0},
            }),
            encoding="utf-8",
        )
        stat = self._call(srv, "fleet_status", {"fleet_id": fid})
        self.assertNotIn("isError", stat)
        stat_md = stat["content"][0]["text"]
        self.assertIn("NVIDIA RTX 4090", stat_md)
        self.assertIn("82.0%", stat_md)
        self.assertIn(OPEN_BOARD_PILL, stat_md)

        # 7. fleet_kill warns & blocks unlanded share worker unless force=True or landed
        kill_blocked = self._call(srv, "fleet_kill", {"fleet_id": fid, "name": "author-1"})
        self.assertTrue(kill_blocked["isError"])
        self.assertTrue(kill_blocked["structuredContent"]["unlanded_warning"])

        # Commit a real change in author-1's provisioned worktree, then run fleet_land with stubbed Gate 2
        m1 = self.board_db.get_member(fid, "author-1")
        assert m1 is not None
        wt1 = Path(m1["workspace_path"])
        (wt1 / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
        subprocess.run(["git", "add", "feature.py"], cwd=wt1, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "feat: add feature"], cwd=wt1, capture_output=True, check=True)

        ctx.gate_runner = lambda cmd, _cwd, _to: subprocess.CompletedProcess(list(cmd), 0, stdout='{"score": 100.0}', stderr="")
        land_res = self._call(srv, "fleet_land", {"fleet_id": fid, "worker": "author-1"})
        self.assertNotIn("isError", land_res)
        self.assertTrue(land_res["structuredContent"]["gate2_passed"])
        self.assertIn("git merge --no-ff -S", land_res["content"][0]["text"])

        # 8. Now fleet_kill succeeds cleanly for landed author-1 (and force=True kills unlanded author-2)
        kill_ok = self._call(srv, "fleet_kill", {"fleet_id": fid, "name": "author-1", "reason": "landed"})
        self.assertNotIn("isError", kill_ok)
        self.assertTrue(fake_proc.terminated)
        self.assertEqual(self.board_db.get_member(fid, "author-1")["state"], "killed")  # type: ignore[index]
        self.assertFalse(wt1.exists())

        kill_forced = self._call(srv, "fleet_kill", {"fleet_id": fid, "name": "author-2", "force": True})
        self.assertNotIn("isError", kill_forced)
        self.assertEqual(self.board_db.get_member(fid, "author-2")["state"], "killed")  # type: ignore[index]

    def test_quota_d8_and_cleanroom_d11_enforcement_on_fleet_add(self) -> None:
        # D8 hard-floor (<5%) blocks fleet_add unless force=True
        ctx_low = FleetToolsContext(
            board_db=self.board_db,
            jobs_db=self.jobs_db,
            state_dir=self.state_dir,
            usage_runner=_fake_usage_ok(3.0),
        )
        srv = self._make_server(ctx=ctx_low)
        init_res = self._call(srv, "fleet_init_session", {"title": "Gates", "workspace_root": str(self.ws)})
        fid = init_res["structuredContent"]["fleet_id"]

        blocked_q = self._call(srv, "fleet_add", {"fleet_id": fid, "name": "w1", "brief": "work"})
        self.assertTrue(blocked_q["isError"])
        self.assertEqual(blocked_q["structuredContent"]["gate"], "quota_d8")

        forced_q = self._call(srv, "fleet_add", {"fleet_id": fid, "name": "w1", "brief": "work", "force": True})
        self.assertNotIn("isError", forced_q)
        self.assertEqual(forced_q["structuredContent"]["quota"]["decision"], "allow_forced")

        # D11 cleanroom gate blocks --cloud when tracked .dirtyroom/ artifact exists
        dr_dir = self.ws / ".dirtyroom"
        dr_dir.mkdir(exist_ok=True)
        (dr_dir / "leak.txt").write_text("sensitive", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".dirtyroom/leak.txt"], cwd=self.ws, capture_output=True, check=True)

        ctx_ok = FleetToolsContext(
            board_db=self.board_db,
            jobs_db=self.jobs_db,
            state_dir=self.state_dir,
            usage_runner=_fake_usage_ok(90.0),
        )
        srv_clean = self._make_server(ctx=ctx_ok)
        blocked_c = self._call(
            srv_clean,
            "fleet_add",
            {"fleet_id": fid, "name": "cloud-1", "brief": "cloud build", "cloud": True},
        )
        self.assertTrue(blocked_c["isError"])
        self.assertEqual(blocked_c["structuredContent"]["gate"], "cleanroom_d11")
        self.assertTrue(blocked_c["structuredContent"]["cleanroom"]["blocked"])

        # Visible auto_launch failure propagates cleanly as isError=True (never swallowed)
        def _fail_local_visible(_cmd: str, _stdin: Optional[str], _timeout: float) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess([], 42, stdout="", stderr="LS unreachable")

        ctx_vis_fail = FleetToolsContext(
            board_db=self.board_db,
            jobs_db=self.jobs_db,
            state_dir=self.state_dir,
            usage_runner=_fake_usage_ok(90.0),
            local_runner=_fail_local_visible,
            manifest=FleetManifest(
                anchor="anchor",
                nodes=[FleetNode(alias="anchor", ssh_host="localhost", role="anchor", repo_roots=(str(self.ws),), is_local=True)],
            ),
            auto_launch=True,
        )
        srv_vis_fail = self._make_server(ctx=ctx_vis_fail)
        vis_err = self._call(
            srv_vis_fail,
            "fleet_add",
            {"fleet_id": fid, "name": "vis-1", "brief": "open ui", "node": "anchor", "transport": "visible"},
        )
        self.assertTrue(vis_err["isError"])
        self.assertIn("LS unreachable", vis_err["content"][0]["text"])

    def test_auto_launch_default_share_provision_remote_http_sidecar_wake_unified_nodes_and_preview(self) -> None:
        # 1) Provision schema omits default=False; role includes "lead" and nested_swarm defaults False
        defs = {t["name"]: t for t in build_fleet_tool_definitions(_mk_tool)}
        add_props = defs["fleet_add"]["inputSchema"]["properties"]
        self.assertNotIn("default", add_props["provision"])
        self.assertIn("lead", add_props["role"]["enum"])
        self.assertEqual(add_props["nested_swarm"], {"type": "boolean", "default": False})

        srv_prov = self._make_server()
        init_p = self._call(srv_prov, "fleet_init_session", {"title": "Prov Default", "workspace_root": str(self.ws)})
        fid_p = init_p["structuredContent"]["fleet_id"]

        add_default_prov = self._call(
            srv_prov,
            "fleet_add",
            {"fleet_id": fid_p, "name": "sh-auto", "brief": "work", "node": "anchor", "workspace": "share"},
        )
        self.assertNotIn("isError", add_default_prov)
        wt_auto = add_default_prov["structuredContent"]["members"][0]["workspace_path"]
        self.assertTrue(wt_auto and Path(wt_auto).is_dir())

        add_opt_out = self._call(
            srv_prov,
            "fleet_add",
            {"fleet_id": fid_p, "name": "sh-no", "brief": "work", "node": "anchor", "workspace": "share", "provision": False},
        )
        self.assertNotIn("isError", add_opt_out)
        self.assertEqual(add_opt_out["structuredContent"]["members"][0]["workspace_path"], "")

        # 2) Live MCPAppServer() defaults fleet_auto_launch=True, launches worker, and serve() EOF closes ephemeral broker
        launched_argv: List[List[str]] = []

        def _fake_popen(argv: List[str], **_kw: Any) -> _FakeAliveProc:
            launched_argv.append(list(argv))
            return _FakeAliveProc()

        eph_broker_file = self.root / "mcp_eof_broker.json"
        with patch.dict(os.environ, {"AGYIS_FLEET_BROKER_FILE": str(eph_broker_file)}):
            live_srv = MCPAppServer(brain_dir=self.brain_dir, workspace_root=self.ws, state_dir=self.state_dir)
            self.assertTrue(live_srv._fleet_auto_launch)
            init_live = self._call(live_srv, "fleet_init_session", {"title": "Live Launch", "workspace_root": str(self.ws)})
            self.assertNotIn("isError", init_live)
            live_ctx: FleetToolsContext = live_srv._fleet_context
            self.assertTrue(live_ctx.auto_launch)
            assert live_ctx.driver is not None
            self.assertTrue(live_ctx.driver._auto_start_broker)
            live_ctx.usage_runner = _fake_usage_ok(90.0)
            live_ctx.driver._popen = _fake_popen
            add_live = self._call(
                live_srv,
                "fleet_add",
                {"fleet_id": init_live["structuredContent"]["fleet_id"], "name": "live-w", "brief": "run now", "node": "local"},
            )
            self.assertNotIn("isError", add_live)
            self.assertEqual(len(launched_argv), 1)
            self.assertIn("stream-json", launched_argv[0])
            self.assertTrue(eph_broker_file.is_file())

            # Failed SSH spawn (BrokenPipeError) returns clean isError=True and marks member failed (no crash/leak)
            class _FailPipeProc:
                def __init__(self) -> None:
                    self.stderr = io.StringIO("ssh: Host unreachable\n")
                    self.stdin = self

                def poll(self) -> Optional[int]:
                    return None

                def write(self, _s: str) -> int:
                    raise BrokenPipeError("broken pipe")

                def flush(self) -> None:
                    pass

                def terminate(self) -> None:
                    pass

                def wait(self, timeout: Optional[float] = None) -> int:
                    return 255

            live_ctx.driver._popen = lambda _a, **_kw: _FailPipeProc()
            bad_add = self._call(
                live_srv,
                "fleet_add",
                {"fleet_id": init_live["structuredContent"]["fleet_id"], "name": "bad-w", "brief": "boom", "node": "local"},
            )
            self.assertTrue(bad_add["isError"])
            self.assertIn("broken pipe", bad_add["content"][0]["text"])
            self.assertIsNone(live_ctx.driver.registry.get(init_live["structuredContent"]["fleet_id"], "bad-w"))
            bad_mem = self.board_db.get_member(init_live["structuredContent"]["fleet_id"], "bad-w")
            assert bad_mem is not None
            self.assertEqual(bad_mem["state"], "failed")

            # Clean serve() EOF automatically stops ephemeral broker and deletes broker.json
            self.assertEqual(live_srv.serve(stdin=io.StringIO(""), stdout=io.StringIO()), 0)
            self.assertFalse(eph_broker_file.exists())

        # 3 & 4) Shared FleetBoardServer verifies BOTH remote HTTP forwarding (never creating remote local DB)
        #        AND local Anchor sidecar `/api/board/wake` delegation when local MCP process lacks LS env
        sidecar_wakes: List[Dict[str, Any]] = []
        sidecar_coalescer = WakeupCoalescer(
            window_seconds=0.0,
            ls_sender=lambda cid, msg, _c: (sidecar_wakes.append({"cid": cid, "msg": msg}) or {"success": True, "transport_used": "agentapi"}),
            board_db=self.board_db,
        )
        self.board_db.create_fleet("Shared Sidecar", fleet_id="flt_rem", coordinator_cid="cid-desktop-9", repo_root=str(self.ws))
        self.board_db.upsert_member("flt_rem", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        self.board_db.upsert_member("flt_rem", "gpu-w1", node_alias="gpu-node", state="working")
        sc_broker_file = self.root / "sc_broker.json"
        sc_token_file = self.root / "sc_tokens.json"
        remote_local_db = self.root / "remote_should_never_exist.db"

        with FleetBoardServer(
            board_db=self.board_db, broker_file=sc_broker_file, token_file=sc_token_file, wakeup_coalescer=sidecar_coalescer
        ) as srv_http:
            tok = srv_http.register_token("flt_rem")
            long_body = ("A" * 240) + " TAIL_VISIBLE_240"
            very_long_body = "B" * 2150
            with patch.dict(
                os.environ,
                {
                    "AGYIS_FLEET_BOARD_DB": str(remote_local_db),
                    "AGYIS_FLEET_BOARD_URL": f"{srv_http.url}/api/board",
                    "AGYIS_FLEET_TOKEN": tok,
                    "AGYIS_FLEET_ID": "flt_rem",
                    "AGYIS_FLEET_WORKER": "gpu-w1",
                },
            ):
                rem_mcp = MCPAppServer(brain_dir=self.brain_dir, workspace_root=self.ws, state_dir=self.state_dir)
                p1 = self._call(rem_mcp, "fleet_post", {"text": f"@coordinator {long_body}"})
                self.assertNotIn("isError", p1)
                self.assertTrue(p1["structuredContent"]["remote"])
                self.assertFalse(remote_local_db.exists())
                p2 = self._call(rem_mcp, "fleet_post", {"text": very_long_body})
                self.assertNotIn("isError", p2)

                r_msgs = self._call(rem_mcp, "fleet_read", {"since": 0})
                self.assertNotIn("isError", r_msgs)
                self.assertTrue(r_msgs["structuredContent"]["remote"])
                self.assertEqual(r_msgs["structuredContent"]["count"], 2)
                preview_txt = r_msgs["content"][0]["text"]
                self.assertIn("TAIL_VISIBLE_240", preview_txt)
                self.assertIn(("B" * 2000) + "...", preview_txt)

                r_stat = self._call(rem_mcp, "fleet_read", {"status": True})
                self.assertNotIn("isError", r_stat)
                self.assertIn("| `gpu-w1` |", r_stat["content"][0]["text"])
                self.assertFalse(remote_local_db.exists())

            anchor_msgs = self.board_db.read_messages("flt_rem", since=0)
            self.assertEqual([m["agent"] for m in anchor_msgs], ["gpu-w1", "gpu-w1"])
            sidecar_wakes.clear()

            # Local Anchor fleet_post delegates coordinator wakeup to active sidecar /api/board/wake when local process lacks LS env
            no_ls_driver = FleetBoardDriver(self.board_db, broker_file=sc_broker_file, token_file=sc_token_file)
            self.addCleanup(no_ls_driver.close)
            no_ls_ctx = FleetToolsContext(
                board_db=self.board_db, jobs_db=self.jobs_db, driver=no_ls_driver, state_dir=self.state_dir
            )
            no_ls_srv = self._make_server(ctx=no_ls_ctx)
            with patch.dict(
                os.environ,
                {"ANTIGRAVITY_AGENTAPI_EXE": "", "ANTIGRAVITY_LS_ADDRESS": "", "ANTIGRAVITY_CSRF_TOKEN": ""},
            ):
                w_post = self._call(
                    no_ls_srv,
                    "fleet_post",
                    {"fleet_id": "flt_rem", "agent": "gpu-w1", "text": "@coordinator [done] sidecar wake test"},
                )
            self.assertNotIn("isError", w_post)
            self.assertEqual(len(sidecar_wakes), 1)
            self.assertEqual(sidecar_wakes[0]["cid"], "cid-desktop-9")
            dispatches = w_post["structuredContent"]["wakeup_dispatches"]
            self.assertEqual(dispatches[0]["mode"], "desktop_ls")
            self.assertEqual(dispatches[0]["delegated_via"], "sidecar_broker")

        # 5) Unified fleet_nodes.json under divergent PLUGIN_DATA state_dir
        plugin_state_dir = self.root / "plugin_data_split" / "state"
        plugin_state_dir.mkdir(parents=True, exist_ok=True)
        write_fleet_nodes_snapshot({
            "nodes": [{"alias": "split-gpu", "reachable": True, "cpu_load": "0.10", "ram_used_mb": 2048, "ram_total_mb": 65536, "gpu": "NVIDIA RTX 5090"}],
            "quota": {"decision": "allow", "remaining_pct": 91.5},
        })
        split_ctx = FleetToolsContext(
            board_db=self.board_db, jobs_db=self.jobs_db, state_dir=plugin_state_dir, usage_runner=_fake_usage_ok(91.5)
        )
        split_srv = MCPAppServer(brain_dir=self.brain_dir, workspace_root=self.ws, state_dir=plugin_state_dir, fleet_context=split_ctx)
        split_stat = self._call(split_srv, "fleet_status", {"fleet_id": "flt_rem"})
        self.assertNotIn("isError", split_stat)
        self.assertIn("NVIDIA RTX 5090", split_stat["content"][0]["text"])
        self.assertIn("91.5%", split_stat["content"][0]["text"])

    def test_fleet_add_lead_and_nested_swarm_schema_dispatch_and_metadata(self) -> None:
        launched_procs: List[_FakeAliveProc] = []
        launched_argvs: List[List[str]] = []

        def _fake_popen(argv: List[str], **_kw: Any) -> _FakeAliveProc:
            proc = _FakeAliveProc()
            launched_procs.append(proc)
            launched_argvs.append(list(argv))
            return proc

        driver = FleetBoardDriver(self.board_db, anchor_port=40999, popen_factory=_fake_popen, token_file=self.root / "lead_toks.json")
        self.addCleanup(driver.close)
        vis_prompts: List[str] = []

        def _fake_local_vis(_cmd: str, stdin_txt: Optional[str], _timeout: float) -> subprocess.CompletedProcess[str]:
            payload = json.loads(stdin_txt or "{}")
            vis_prompts.append(str(payload.get("prompt") or (payload.get("payload") or {}).get("prompt") or ""))
            return subprocess.CompletedProcess([], 0, stdout=json.dumps({"ok": True, "conversation_id": "vis-lead-cid"}), stderr="")

        ctx = FleetToolsContext(
            board_db=self.board_db, jobs_db=self.jobs_db, driver=driver, state_dir=self.state_dir,
            usage_runner=_fake_usage_ok(90.0), local_runner=_fake_local_vis, auto_launch=True,
            manifest=FleetManifest(
                anchor="anchor",
                nodes=[FleetNode(alias="anchor", ssh_host="localhost", role="anchor", repo_roots=(str(self.ws),), is_local=True)],
            ),
        )
        srv = self._make_server(ctx=ctx)
        fid = self._call(srv, "fleet_init_session", {"title": "Nested MCP", "workspace_root": str(self.ws)})["structuredContent"]["fleet_id"]

        res = self._call(
            srv, "fleet_add",
            {"fleet_id": fid, "name": "lead-api", "brief": "Coordinate backend sub-swarm", "node": "anchor", "role": "lead", "nested_swarm": True},
        )
        self.assertNotIn("isError", res)
        mem = res["structuredContent"]["members"][0]
        self.assertEqual(mem["role"], "lead")
        self.assertTrue(mem["metadata"]["nested_swarm"])
        # Public board brief stays clean without /swarm clutter
        self.assertEqual(res["structuredContent"]["brief_posts"][0]["text"], "@lead-api Coordinate backend sub-swarm")
        # Headless stream launch gets --mode auto --dangerously-skip-permissions, WATCH_SUBSWARM=1, and /swarm Turn-1 prompt
        self.assertIn("--mode", launched_argvs[0])
        self.assertIn("--dangerously-skip-permissions", launched_argvs[0])
        stdin_lines = [json.loads(ln) for ln in launched_procs[0].stdin.getvalue().splitlines() if ln.strip()]
        self.assertEqual(stdin_lines[0]["env"]["AGYIS_FLEET_WATCH_SUBSWARM"], "1")
        self.assertTrue(stdin_lines[0].get("watcher_src"))
        self.assertEqual(stdin_lines[1]["message"]["content"], "/swarm @lead-api Coordinate backend sub-swarm")

        # Visible lead worker also prefixes /swarm and preserves nested_swarm metadata
        vis_res = self._call(
            srv, "fleet_add",
            {"fleet_id": fid, "name": "lead-vis", "brief": "Run visible swarm", "node": "anchor", "role": "lead", "transport": "visible"},
        )
        self.assertNotIn("isError", vis_res)
        self.assertTrue(vis_res["structuredContent"]["members"][0]["metadata"]["nested_swarm"])
        self.assertTrue(any(p.startswith("/swarm ") for p in vis_prompts))


class TestPreInvocationZeroTokenFleetStrip(unittest.TestCase):
    """Verify PreInvocation hook zero-token Fleet status pill vs nominal `{injectSteps: []}` silence."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.app_dir = self.root / "app"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.state_dir = self.root / "state"
        self.cfg_dir = self.root / "cfg"
        for d in (self.ws, self.brain_dir, self.db_dir, self.state_dir, self.cfg_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.board_db_path = self.root / "fleet" / "board.db"

        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_APP_DATA_DIR": str(self.app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
                "AGYIS_BRAIN_DIR": str(self.brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(self.brain_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_FLEET_BOARD_DB": str(self.board_db_path),
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_FLEET_BOARD_V1": "",
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
                "AGYIS_RE_ACTIVE": "",
            },
            clear=True,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_nominal_silent_and_active_fleet_zero_token_user_markdown_strip(self) -> None:
        cid = "80000000-0000-4000-8000-000000000001"
        other_cid = "80000000-0000-4000-8000-000000000002"
        (self.brain_dir / cid).mkdir(parents=True)
        (self.brain_dir / other_cid).mkdir(parents=True)

        # 1. No board.db on disk -> strictly zero steps, never creates board.db
        res_empty = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 0, "step_count": 0},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_empty, {"injectSteps": []})
        self.assertFalse(self.board_db_path.exists())

        # 2. Active fleet bound to `cid`: unrelated `other_cid` stays strictly silent
        db = FleetBoardDB(self.board_db_path)
        db.create_fleet("Live Fleet", fleet_id="flt_live", coordinator_cid=cid, repo_root=str(self.ws))
        db.upsert_member("flt_live", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        db.upsert_member("flt_live", "w1", role="worker", state="working")

        res_other = evaluate_pre_invocation(
            {"conversationId": other_cid, "invocationNum": 0, "step_count": 0},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_other, {"injectSteps": []})

        # 3. Matching `cid` on invocationNum == 0 emits zero-token user_markdown strip once
        res_init = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 0, "step_count": 0},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_init["injectSteps"]), 1)
        sys_msg = res_init["injectSteps"][0]["systemMessage"]
        self.assertEqual(sys_msg["systemMessage"], "")  # Strictly 0 model tokens!
        self.assertIn(OPEN_BOARD_PILL, sys_msg["metadata"]["user_markdown"])
        self.assertIn("flt_live", sys_msg["metadata"]["user_markdown"])

        # 4. Subsequent turn with zero new unread events / harvests stays strictly silent
        res_repeat = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 1, "step_count": 1},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_repeat, {"injectSteps": []})

        # 5. New unread @coordinator [done] + Gate 2 harvest emits zero-token pill strip once
        db.post_message("flt_live", "w1", "@coordinator [done] ready for landing")
        db.record_harvest("flt_live", "w1", branch_name="fleet/flt_live/w1", status="landed", gate2_verdict="PASS")
        res_event = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 2, "step_count": 2},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_event["injectSteps"]), 1)
        ev_msg = res_event["injectSteps"][0]["systemMessage"]
        self.assertEqual(ev_msg["systemMessage"], "")
        self.assertIn("1` unread", ev_msg["metadata"]["user_markdown"])
        self.assertIn("1` Gate 2 harvest", ev_msg["metadata"]["user_markdown"])
        self.assertIn(OPEN_BOARD_PILL, ev_msg["metadata"]["user_markdown"])

        # 6. Regression: 55 peer chatter posts before @coordinator [done] & @#backend never blind-spot hook
        for i in range(1, 56):
            db.post_message("flt_live", "w1", f"peer chatter #{i}")
        db.post_message("flt_live", "w1", "@coordinator [done] post #56 after chatter")
        res_after_55 = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 3, "step_count": 3},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_after_55["injectSteps"]), 1)
        self.assertEqual(res_after_55["injectSteps"][0]["systemMessage"]["systemMessage"], "")
        self.assertIn("1` unread", res_after_55["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"])
        # Immediately silent on next turn because last_seq advanced past #56
        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid, "invocationNum": 4, "step_count": 4},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )
        # Non-main @#channel mention also surfaces to coordinator (*)
        db.create_channel("flt_live", "backend")
        db.post_message("flt_live", "w1", "@#backend schema ready", channel="backend")
        res_ch = evaluate_pre_invocation(
            {"conversationId": cid, "invocationNum": 5, "step_count": 5},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_ch["injectSteps"]), 1)
        self.assertEqual(res_ch["injectSteps"][0]["systemMessage"]["systemMessage"], "")

        # 7. Kill-switch AGYIS_FLEET_BOARD_V1=0 silences new events too
        db.post_message("flt_live", "w1", "@coordinator [stall] second event")
        with patch.dict(os.environ, {"AGYIS_FLEET_BOARD_V1": "0"}):
            res_off = evaluate_pre_invocation(
                {"conversationId": cid, "invocationNum": 6, "step_count": 6},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            )
            self.assertEqual(res_off, {"injectSteps": []})


if __name__ == "__main__":
    unittest.main()
