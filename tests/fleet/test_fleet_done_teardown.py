# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for v2.2.0-rc2 fleet lifecycle fixes (<1.0s):
1. P0: `stop_fleet` & process-group reaping on `[done]` closeout (MCP, HTTP broker, `close_fleet`)
2. P1: Abandoned fleet closeout via `FleetBoardDB.close_fleet` & `agyis fleet close`
3. P2: Silent worker stream EOF without terminal post -> single `@coordinator [stall]` + wakeup
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import unittest
from unittest.mock import patch

import pytest

from harness.cli import main as cli_main
from harness.commands import fleet as fleet_cmd, fleet_board as fleet_board_cmd
from harness.fleet.auto_resume import format_eof_stall_escalation
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, WakeupCoalescer, WorkerHandle
from harness.fleet.board_mentions import parse_post
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.mcp_tools import FleetToolsContext
from harness.gui.mcp_app import MCPAppServer
from harness.remote.runner import RemoteRunner

pytestmark = pytest.mark.integration


class _FakeWorkerProc:
    """Hermetic duck-typed Popen replacement tracking terminate/kill/wait calls."""

    def __init__(
        self,
        stdout_lines: Optional[List[str]] = None,
        *,
        timeout_on_first_wait: bool = False,
        exit_rc: int = 0,
    ) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(stdout_lines or []))
        self.stderr = io.StringIO()
        self._rc: Optional[int] = None
        self._exit_rc = exit_rc
        self._timeout_first = timeout_on_first_wait
        self.terminated = False
        self.killed = False
        self.wait_calls = 0

    def poll(self) -> Optional[int]:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        if not self._timeout_first:
            self._rc = self._exit_rc

    def kill(self) -> None:
        self.killed = True
        self._rc = -9

    def wait(self, timeout: Optional[float] = None) -> int:
        self.wait_calls += 1
        if self._timeout_first and self.wait_calls == 1:
            raise subprocess.TimeoutExpired(cmd=["fake"], timeout=timeout or 2.0)
        if self._rc is None:
            self._rc = self._exit_rc
        return self._rc


def _http_post_json(port: int, path: str, body: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        hdrs = {"Content-Type": "application/json", **(headers or {})}
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        return resp.status, json.loads(raw) if raw else {}
    finally:
        conn.close()


def _run_cli_json(argv: List[str]) -> Tuple[int, Dict[str, Any]]:
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rc = cli_main(argv)
    text = buf_out.getvalue().strip()
    return rc, (json.loads(text) if text.startswith("{") else {"raw_stdout": text, "raw_stderr": buf_err.getvalue().strip()})


class TestFleetDoneTeardownAndReaping(unittest.TestCase):
    """Verify P0 `stop_fleet`, process-group reaping, MCP `[done]`, and HTTP broker `[done]` teardown."""

    def test_stop_fleet_stops_target_handles_only_and_preserves_share_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Fleet A", fleet_id="flt_a", repo_root=str(root))
            db.create_fleet("Fleet B", fleet_id="flt_b", repo_root=str(root))
            driver = FleetBoardDriver(db, anchor_port=40921, token_file=root / "tok.json", enable_peer_relay=False)
            self.addCleanup(driver.close)

            wt_a1 = root / ".worktrees" / "fleet-flt_a-w1"
            wt_a2 = root / ".worktrees" / "fleet-flt_a-w2"
            wt_a1.mkdir(parents=True)
            wt_a2.mkdir(parents=True)
            (wt_a1 / "marker.txt").write_text("keep-me", encoding="utf-8")

            p_a1, p_a2, p_b1 = _FakeWorkerProc(), _FakeWorkerProc(), _FakeWorkerProc()
            driver.registry.register(WorkerHandle("flt_a", "w1", "local", proc=p_a1, stdin=p_a1.stdin, workspace_path=str(wt_a1), branch_name="fleet/flt_a/w1", state="waiting"))
            driver.registry.register(WorkerHandle("flt_a", "w2", "remote-1", proc=p_a2, stdin=p_a2.stdin, workspace_path=str(wt_a2), branch_name="fleet/flt_a/w2", state="working"))
            driver.registry.register(WorkerHandle("flt_b", "wb", "local", proc=p_b1, stdin=p_b1.stdin, state="working"))

            res = driver.stop_fleet("flt_a")
            self.assertTrue(res["ok"])
            self.assertEqual(res["stopped_count"], 2)
            self.assertEqual(sorted(res["stopped_workers"]), ["w1", "w2"])
            self.assertTrue(p_a1.terminated and p_a1.wait_calls >= 1)
            self.assertTrue(p_a2.terminated and p_a2.wait_calls >= 1)
            self.assertEqual(driver.registry.list_handles("flt_a"), [])

            # Unrelated fleet handle stays untouched, and share worktrees are NOT deleted
            self.assertFalse(p_b1.terminated)
            self.assertEqual(len(driver.registry.list_handles("flt_b")), 1)
            self.assertTrue((wt_a1 / "marker.txt").is_file())
            self.assertTrue(wt_a2.is_dir())

            # Idempotent second call
            res2 = driver.stop_fleet("flt_a")
            self.assertEqual(res2["stopped_count"], 0)
            self.assertEqual(res2["stopped_workers"], [])

    def test_terminate_proc_reaps_posix_process_group_and_fake_timeout_reap(self) -> None:
        # 1) Fake proc timing out on SIGTERM -> kills AND calls wait() again to reap
        stubborn = _FakeWorkerProc(timeout_on_first_wait=True)
        FleetBoardDriver._terminate_proc(stubborn)
        self.assertTrue(stubborn.terminated)
        self.assertTrue(stubborn.killed)
        self.assertEqual(stubborn.wait_calls, 2)

        # 2) Real POSIX session-leader Popen spawning a child process -> both terminated & reaped
        if os.name == "posix":
            script = (
                "import subprocess, sys, threading\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import threading; threading.Event().wait()'])\n"
                "print(child.pid, flush=True)\n"
                "threading.Event().wait()\n"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                start_new_session=True,
            )
            child_pid = 0
            child_dead = False
            try:
                assert proc.stdout is not None
                child_pid = int(proc.stdout.readline().strip())
                self.assertGreater(child_pid, 0)
                FleetBoardDriver._terminate_proc(proc)
                self.assertIsNotNone(proc.poll())
                from harness.utils.proc import is_pid_alive

                poll_ev = threading.Event()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if not is_pid_alive(child_pid):
                        child_dead = True
                        break
                    poll_ev.wait(0.01)
                self.assertTrue(child_dead, f"Child process {child_pid} in process group leaked after _terminate_proc")
            finally:
                if proc.stdout is not None:
                    proc.stdout.close()
                if not child_dead:
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    if child_pid > 0:
                        with contextlib.suppress(OSError):
                            os.kill(child_pid, signal.SIGKILL)
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)

            # 3) Leader exits promptly on SIGTERM while child ignores SIGTERM -> escalates to SIGKILL on pgid
            stubborn_script = (
                "import signal, subprocess, sys, threading\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "subprocess.Popen([sys.executable, '-c', "
                "'import os, signal, threading; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print(os.getpid(), flush=True); threading.Event().wait()'])\n"
                "threading.Event().wait()\n"
            )
            leader = subprocess.Popen(
                [sys.executable, "-c", stubborn_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                start_new_session=True,
            )
            stubborn_child_pid = 0
            child_dead = False
            try:
                assert leader.stdout is not None
                stubborn_child_pid = int(leader.stdout.readline().strip())
                self.assertGreater(stubborn_child_pid, 0)
                FleetBoardDriver._terminate_proc(leader)
                self.assertIsNotNone(leader.poll())
                from harness.utils.proc import is_pid_alive

                poll_ev = threading.Event()
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if not is_pid_alive(stubborn_child_pid):
                        child_dead = True
                        break
                    poll_ev.wait(0.01)
                self.assertTrue(
                    child_dead,
                    f"SIGTERM-ignoring child {stubborn_child_pid} leaked after leader exited in _terminate_proc",
                )
            finally:
                if leader.stdout is not None:
                    leader.stdout.close()
                if not child_dead:
                    with contextlib.suppress(OSError):
                        os.killpg(leader.pid, signal.SIGKILL)
                    if stubborn_child_pid > 0:
                        with contextlib.suppress(OSError):
                            os.kill(stubborn_child_pid, signal.SIGKILL)
                if leader.poll() is None:
                    leader.kill()
                    leader.wait(timeout=2)

    def test_mcp_fleet_post_coord_done_stops_handles_and_preserves_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, state_dir, brain_dir = root / "repo", root / "state", root / "brain"
            for d in (ws, state_dir, brain_dir):
                d.mkdir(parents=True)
            db = FleetBoardDB(root / "board.db")
            jobs_db = FleetJobsDB(root / "jobs.db")
            driver = FleetBoardDriver(db, anchor_port=40922, token_file=root / "tok.json", enable_peer_relay=False)
            self.addCleanup(driver.close)
            ctx = FleetToolsContext(
                board_db=db, jobs_db=jobs_db, driver=driver, state_dir=state_dir,
                manifest=FleetManifest(anchor="local", nodes=[FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)]),
                allow_remote_http=False,
            )
            srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws, state_dir=state_dir, fleet_context=ctx)

            def _call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
                resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
                assert resp is not None
                return resp["result"]

            fid = _call("fleet_init_session", {"title": "Teardown Mission", "workspace_root": str(ws)})["structuredContent"]["fleet_id"]
            wt1 = ws / ".worktrees" / f"fleet-{fid}-w1"
            wt1.mkdir(parents=True)
            (wt1 / "work.py").write_text("ok = True\n", encoding="utf-8")
            db.upsert_member(fid, "w1", node_alias="local", transport="headless_stream", workspace_mode="share", workspace_path=str(wt1), branch_name=f"fleet/{fid}/w1", state="waiting")
            db.upsert_member(fid, "w2", node_alias="remote-1", transport="headless_stream", state="working")

            p1, p2 = _FakeWorkerProc(), _FakeWorkerProc()
            driver.registry.register(WorkerHandle(fid, "w1", "local", proc=p1, stdin=p1.stdin, workspace_path=str(wt1), state="waiting"))
            driver.registry.register(WorkerHandle(fid, "w2", "remote-1", proc=p2, stdin=p2.stdin, state="working"))

            # Non-closeout posts must NOT stop workers
            r_mention = _call("fleet_post", {"fleet_id": fid, "agent": "coordinator", "text": "@w1 [done] reviewing slice"})
            self.assertFalse(r_mention["structuredContent"]["fleet_closed"])
            self.assertEqual(r_mention["structuredContent"]["stopped_count"], 0)
            self.assertFalse(p1.terminated or p2.terminated)

            r_worker = _call("fleet_post", {"fleet_id": fid, "agent": "w1", "text": "@coordinator [done] committed"})
            self.assertFalse(r_worker["structuredContent"]["fleet_closed"])
            self.assertEqual(r_worker["structuredContent"]["stopped_count"], 0)
            self.assertFalse(p1.terminated or p2.terminated)

            # Coordinator [done] closeout stops all registered handles without touching worktrees
            r_done = _call("fleet_post", {"fleet_id": fid, "agent": "coordinator", "text": "[done] verified and merged"})
            sc = r_done["structuredContent"]
            self.assertTrue(sc["fleet_closed"])
            self.assertEqual(sc["stopped_count"], 2)
            self.assertEqual(sorted(sc["stopped_workers"]), ["w1", "w2"])
            self.assertTrue(p1.terminated and p2.terminated)
            self.assertEqual(driver.registry.list_handles(fid), [])
            self.assertEqual((db.get_fleet(fid) or {}).get("status"), "done")
            self.assertTrue((wt1 / "work.py").is_file())

    def test_http_board_post_and_close_fleet_stop_registered_handles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("HTTP Teardown", fleet_id="flt_http", repo_root=str(root))
            db.upsert_member("flt_http", "coordinator", role="coordinator", state="working")
            db.upsert_member("flt_http", "pod-1", node_alias="gpu", transport="headless_stream", state="waiting")
            driver = FleetBoardDriver(db, anchor_port=40923, token_file=root / "tok.json", enable_peer_relay=False)
            self.addCleanup(driver.close)

            p1 = _FakeWorkerProc()
            driver.registry.register(WorkerHandle("flt_http", "pod-1", "gpu", proc=p1, stdin=p1.stdin, state="waiting"))

            with FleetBoardServer(
                port=0, mode="ephemeral", board_db=db, broker_file=root / "broker.json",
                token_file=root / "tok.json", driver=driver,
            ) as srv:
                tok = srv.register_token("flt_http")
                # Non-closeout HTTP post must NOT stop workers
                st_non, pay_non = _http_post_json(
                    srv.port, "/api/board/post",
                    {"fleet_id": "flt_http", "agent": "coordinator", "text": "@pod-1 checking status"},
                    headers={"Authorization": f"Bearer {tok}"},
                )
                self.assertEqual(st_non, 201)
                self.assertFalse(pay_non["fleet_closed"])
                self.assertEqual(pay_non["stopped_count"], 0)
                self.assertFalse(p1.terminated)

                status, payload = _http_post_json(
                    srv.port, "/api/board/post",
                    {"fleet_id": "flt_http", "agent": "coordinator", "text": "[done] all green"},
                    headers={"Authorization": f"Bearer {tok}"},
                )
                self.assertEqual(status, 201)
                self.assertTrue(payload["fleet_closed"])
                self.assertEqual(payload["stopped_count"], 1)
                self.assertEqual(payload["stopped_workers"], ["pod-1"])
                self.assertTrue(p1.terminated)
                self.assertEqual(driver.registry.list_handles("flt_http"), [])

            # Also verify driver.close_fleet stops live handles on an active fleet
            db.create_fleet("Close Fleet Test", fleet_id="flt_cf", repo_root=str(root))
            db.upsert_member("flt_cf", "pod-2", node_alias="local", transport="headless_stream", state="working")
            p2 = _FakeWorkerProc()
            driver.registry.register(WorkerHandle("flt_cf", "pod-2", "local", proc=p2, stdin=p2.stdin, state="working"))
            cf_res = driver.close_fleet("flt_cf", reason="operator closeout")
            self.assertTrue(cf_res["ok"])
            self.assertEqual(cf_res["stopped_count"], 1)
            self.assertEqual(cf_res["stopped_workers"], ["pod-2"])
            self.assertTrue(p2.terminated)
            self.assertEqual((db.get_fleet("flt_cf") or {}).get("status"), "done")


class TestAbandonedFleetCloseoutCLI(unittest.TestCase):
    """Verify P1 `FleetBoardDB.close_fleet` and `agyis fleet close` CLI command."""

    def test_close_fleet_db_abandoned_and_mixed_members_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")

            # Abandoned 0-message, 0-worker fleet (like fleet_3119926530)
            db.create_fleet("Abandoned Empty Fleet", fleet_id="fleet_3119926530", repo_root=str(root))
            res1 = db.close_fleet("fleet_3119926530", reason="abandoned 10h")
            self.assertTrue(res1["ok"])
            self.assertFalse(res1["already_closed"])
            self.assertEqual(res1["fleet"]["status"], "done")
            self.assertEqual(res1["stopped_members"], [])
            self.assertIsNotNone(res1["message"])
            self.assertIn("abandoned 10h", res1["message"]["text"])
            self.assertTrue(res1["message"]["is_done"])

            # Idempotent re-close does not spam duplicate [done] records
            msg_count_before = len(db.read_messages("fleet_3119926530", limit=20))
            res2 = db.close_fleet("fleet_3119926530", reason="second close")
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["already_closed"])
            self.assertIsNone(res2["message"])
            self.assertEqual(len(db.read_messages("fleet_3119926530", limit=20)), msg_count_before)

            # Mixed member states: working/waiting -> stopped; killed/failed preserved
            db.create_fleet("Mixed Fleet", fleet_id="flt_mix", repo_root=str(root))
            db.upsert_member("flt_mix", "coordinator", role="coordinator", state="working")
            db.upsert_member("flt_mix", "w-wait", role="worker", state="waiting")
            db.upsert_member("flt_mix", "w-killed", role="worker", state="killed", activity="cleaned")
            db.upsert_member("flt_mix", "w-failed", role="worker", state="failed", activity="oom")

            res_mix = db.close_fleet("flt_mix", reason="manual shutdown")
            self.assertEqual(sorted(res_mix["stopped_members"]), ["coordinator", "w-wait"])
            by_name = {m["name"]: m for m in db.list_members("flt_mix")}
            self.assertEqual(by_name["coordinator"]["state"], "stopped")
            self.assertEqual(by_name["w-wait"]["state"], "stopped")
            self.assertEqual(by_name["w-killed"]["state"], "killed")
            self.assertEqual(by_name["w-failed"]["state"], "failed")

            with self.assertRaises(ValueError):
                db.close_fleet("fleet_missing")

    def test_cli_fleet_close_abandoned_and_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_file = root / "board.db"
            db = FleetBoardDB(db_file)
            db.create_fleet("Abandoned CLI", fleet_id="fleet_abandoned_cli", repo_root=str(root))

            rc, out = _run_cli_json(["fleet", "close", "fleet_abandoned_cli", "--reason", "stale session", "--db", str(db_file), "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(out["ok"])
            self.assertFalse(out["already_closed"])
            self.assertEqual(out["fleet"]["status"], "done")
            self.assertEqual(out["reason"], "stale session")
            self.assertIn("stale session", out["message"]["text"])
            self.assertEqual(out["stopped_count"], 0)
            self.assertEqual((db.get_fleet("fleet_abandoned_cli") or {}).get("status"), "done")

            # Idempotent CLI re-close
            rc2, out2 = _run_cli_json(["fleet", "close", "fleet_abandoned_cli", "--db", str(db_file), "--json"])
            self.assertEqual(rc2, 0)
            self.assertTrue(out2["already_closed"])

            # Unknown fleet returns exit 1 cleanly
            rc_err, out_err = _run_cli_json(["fleet", "close", "fleet_nope", "--db", str(db_file), "--json"])
            self.assertEqual(rc_err, 1)
            self.assertFalse(out_err["ok"])

            # Verify fleet plan subcommand & fleet bare usage message both work cleanly
            self.assertIn("close", fleet_board_cmd.BOARD_WRITE_CMDS)
            rc_plan, out_plan = _run_cli_json(["fleet", "plan", "--fleet", "fleet_abandoned_cli", "--title", "Closed Goal", "--db", str(db_file), "--json"])
            self.assertEqual(rc_plan, 0)
            self.assertEqual(out_plan["plan"]["goal"]["title"], "Closed Goal")

            rc_usage, out_usage = _run_cli_json(["fleet"])
            self.assertEqual(rc_usage, 1)
            self.assertIn("close", out_usage["raw_stderr"])
            self.assertTrue(callable(fleet_cmd.cmd_fleet))


class TestSilentWorkerStreamEOFEscalation(unittest.TestCase):
    """Verify P2 silent worker EOF without `[done]` posts single bounded `@coordinator [stall]`."""

    def test_silent_worker_eof_posts_single_stall_and_wakes_coordinator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Silent EOF Flight", fleet_id="flt_eof", coordinator_cid="cid-coord-eof", repo_root=str(root))
            db.upsert_member("flt_eof", "coordinator", role="coordinator", state="waiting", conversation_id="cid-coord-eof")
            db.upsert_member("flt_eof", "docs-worker", node_alias="local", role="worker", transport="headless_stream", state="starting")
            db.post_message("flt_eof", "coordinator", "@docs-worker update docs and post [done]", kind="brief")

            wakes: List[Dict[str, Any]] = []
            coalescer = WakeupCoalescer(
                window_seconds=0.0,
                ls_sender=lambda cid, msg, _c: (wakes.append({"cid": cid, "msg": msg}) or {"success": True, "transport_used": "agentapi"}),
                board_db=db,
            )
            eof_proc = _FakeWorkerProc(
                stdout_lines=[
                    json.dumps({"event": "init", "session_id": "cid-docs"}) + "\n",
                    json.dumps({"event": "result", "result": {"status": "success", "response": "finished silently", "steps": 7}}) + "\n",
                ],
                exit_rc=0,
            )
            eof_proc._rc = 0
            # Poll returns None during spawn + brief send, then 0 once stream drains
            poll_seq: List[Optional[int]] = [None, None, 0]
            eof_proc.poll = lambda: poll_seq.pop(0) if len(poll_seq) > 1 else poll_seq[0]  # type: ignore[method-assign]

            driver = FleetBoardDriver(
                db, anchor_port=40924, popen_factory=lambda _argv, **_kw: eof_proc,
                ssh_runner=RemoteRunner(socket_dir=root / "ssh"), wakeup_coalescer=coalescer,
                token_file=root / "tok.json", start_reader_threads=True, enable_peer_relay=False,
            )
            self.addCleanup(driver.close)

            node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)
            with patch.dict(os.environ, {"ANTIGRAVITY_AGENTAPI_EXE": "", "ANTIGRAVITY_LS_ADDRESS": "", "ANTIGRAVITY_CSRF_TOKEN": ""}):
                handle = driver.spawn_headless_stream_worker("flt_eof", "docs-worker", node, brief="@docs-worker update docs")
                assert handle._stdout_thread is not None
                handle._stdout_thread.join(timeout=2.0)

            stalls = [m for m in db.read_messages("flt_eof", since=0, limit=50) if m.get("kind") == "stall"]
            self.assertEqual(len(stalls), 1)
            self.assertIn("docs-worker", stalls[0]["text"])
            self.assertIn("exited before posting", stalls[0]["text"])
            self.assertIn("finished silently", stalls[0]["text"])
            self.assertTrue(stalls[0]["is_stall"])
            self.assertFalse(stalls[0]["is_done"])
            self.assertEqual(len(wakes), 1)
            self.assertEqual(wakes[0]["cid"], "cid-coord-eof")

            # Calling escalate_stream_eof / check_auto_resume again never spams duplicates
            dup = driver.auto_resume.escalate_stream_eof(handle, prev_state="waiting")
            self.assertEqual(dup["action"], "noop")
            self.assertEqual(dup["reason"], "already_escalated")
            self.assertEqual(driver.check_auto_resume("flt_eof"), [])
            self.assertEqual(len([m for m in db.read_messages("flt_eof", since=0, limit=50) if m.get("kind") == "stall"]), 1)

            # Verify formatting sanitizes embedded [done]/[blocker] tags in activity
            sanitized = format_eof_stall_escalation("w-x", steps=2, activity="printed [done] and [blocker]", exit_code=1)
            parsed = parse_post(sanitized)
            self.assertTrue(parsed["is_stall"])
            self.assertFalse(parsed["is_done"])
            self.assertIn("rc=1", sanitized)
            self.assertIn("printed `[done]` and `[blocker]`", sanitized)

    def test_eof_skips_escalation_when_done_exempt_killed_stopped_or_fleet_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("EOF Guard Flight", fleet_id="flt_guard", repo_root=str(root))
            db.upsert_member("flt_guard", "coordinator", role="coordinator", state="waiting")
            db.upsert_member("flt_guard", "w-done", role="worker", state="working")
            db.upsert_member("flt_guard", "fleet-monitor", role="monitor", state="working")
            db.upsert_member("flt_guard", "w-killed", role="worker", state="killed")
            db.upsert_member("flt_guard", "w-stopped", role="worker", state="stopped")
            db.post_message("flt_guard", "w-done", "@coordinator [done] finished cleanly")

            driver = FleetBoardDriver(db, anchor_port=40925, token_file=root / "tok.json", enable_peer_relay=False)
            self.addCleanup(driver.close)

            # 1) Terminal [done] already posted
            h_done = WorkerHandle("flt_guard", "w-done", "local", stdout=io.StringIO(""), state="working", turns_sent=1)
            driver._drain_lines(h_done)

            # 2) Exempt monitor role/name
            h_mon = WorkerHandle("flt_guard", "fleet-monitor", "local", stdout=io.StringIO(""), role="monitor", state="working", turns_sent=1)
            driver._drain_lines(h_mon)

            # 3) Member already killed or stopped in DB / handle already stopped
            h_kill = WorkerHandle("flt_guard", "w-killed", "local", stdout=io.StringIO(""), state="working", turns_sent=1)
            driver._drain_lines(h_kill)
            h_stop = WorkerHandle("flt_guard", "w-stopped", "local", stdout=io.StringIO(""), state="stopped", turns_sent=1)
            driver._drain_lines(h_stop)

            # 4) Fleet already closed (status='done')
            db.create_fleet("Closed Flight", fleet_id="flt_closed", status="done", repo_root=str(root))
            db.upsert_member("flt_closed", "w-after", role="worker", state="working")
            h_closed = WorkerHandle("flt_closed", "w-after", "local", stdout=io.StringIO(""), state="working", turns_sent=1)
            driver._drain_lines(h_closed)

            self.assertEqual([m for m in db.read_messages("flt_guard", since=0, limit=50) if m.get("kind") == "stall"], [])
            self.assertEqual([m for m in db.read_messages("flt_closed", since=0, limit=50) if m.get("kind") == "stall"], [])


if __name__ == "__main__":
    unittest.main()
