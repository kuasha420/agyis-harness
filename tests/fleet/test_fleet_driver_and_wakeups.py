# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for `harness.fleet.board_driver` (Wave 6 Phase 2 F2 + F4):
- Reverse `-R 127.0.0.1:0:127.0.0.1:<port>` SSH command construction & zero token-on-argv guarantee
- Persistent multi-turn `stream-json` stdin delivery & NDJSON `init`/`step_update`/`result`/`error` ingestion
- Visible remote transport bridge & Ring 4B job status ingestion
- Dual-mode zero-token `WakeupCoalescer` (Desktop LS push + CLI `wait-event` fallback, pluggable clock)
- Bounded `WorkerRegistry` (`MAX_ACTIVE_WORKERS = 64`)
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict, List, Optional
import unittest

from harness.fleet.board_db import FleetBoardDB, wait_for_board_event
from harness.fleet.board_driver import (
    FleetBoardDriver,
    MAX_ACTIVE_WORKERS,
    WakeupCoalescer,
    WorkerHandle,
    WorkerRegistry,
    apply_stream_event,
    build_bootstrap_stdin_payload,
    build_reverse_tunnel_args,
    build_stream_ssh_command,
    dispatch_visible_worker,
    generate_fleet_token,
    ingest_cloud_4b_status,
    parse_stream_json_event,
    send_turn_to_worker,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.remote.runner import RemoteRunner


class _FakePipeProc:
    """Hermetic duck-typed subprocess.Popen replacement with in-memory stdin/stdout pipes."""

    def __init__(self, argv: List[str], stdout_lines: Optional[List[str]] = None) -> None:
        self.argv = list(argv)
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(stdout_lines or []))
        self.stderr = io.StringIO()
        self._rc: Optional[int] = None
        self.terminated = False
        self.killed = False

    def poll(self) -> Optional[int]:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0

    def kill(self) -> None:
        self.killed = True
        self._rc = -9

    def wait(self, timeout: Optional[float] = None) -> int:
        if self._rc is None:
            self._rc = 0
        return self._rc


class TestStreamSSHCommandAndTokenSecurity(unittest.TestCase):
    """Verify `-R` loopback tunnel args and strict off-argv AGYIS_FLEET_TOKEN delivery."""

    def test_reverse_tunnel_args_and_validation(self) -> None:
        args = build_reverse_tunnel_args(40625)
        self.assertIn("ExitOnForwardFailure=yes", args)
        self.assertIn("-R", args)
        self.assertIn("127.0.0.1:0:127.0.0.1:40625", args)
        self.assertNotIn("0.0.0.0", " ".join(args))

        custom = build_reverse_tunnel_args(41000, remote_bind_port=41001)
        self.assertIn("127.0.0.1:41001:127.0.0.1:41000", custom)

        with self.assertRaises(ValueError):
            build_reverse_tunnel_args(0)
        with self.assertRaises(ValueError):
            build_reverse_tunnel_args(70000)
        with self.assertRaises(ValueError):
            build_reverse_tunnel_args(40625, remote_bind_port=-1)

    def test_stream_ssh_command_and_stdin_token_never_on_argv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Stream Test", fleet_id="flt_stream", coordinator_cid="cid-root", repo_root=str(root))
            db.upsert_member("flt_stream", "gpu-worker", node_alias="gpu-node", transport="headless_stream")

            node = FleetNode(
                alias="gpu-node",
                ssh_host="worker@gpu-node.example.test",
                ssh_port=2222,
                role="worker",
                repo_roots=("/srv/repos/project",),
            )
            manifest = FleetManifest(anchor="anchor", nodes=[node])
            runner = RemoteRunner(socket_dir=root / "ssh")
            launched: List[_FakePipeProc] = []

            def _fake_popen(argv: List[str], **_kwargs: Any) -> _FakePipeProc:
                proc = _FakePipeProc(argv)
                launched.append(proc)
                return proc

            driver = FleetBoardDriver(db, anchor_port=40912, popen_factory=_fake_popen, ssh_runner=runner)
            token = driver.get_or_create_token("flt_stream")
            self.assertGreaterEqual(len(token), 40)
            self.assertEqual(token, driver.get_or_create_token("flt_stream"))

            handle = driver.spawn_headless_stream_worker(
                "flt_stream",
                "gpu-worker",
                "gpu-node",
                brief="Implement parser tests",
                workspace_path="/srv/repos/project/.worktrees/fleet-flt_stream-gpu-worker",
                branch_name="fleet/flt_stream/gpu-worker",
                model="gemini-4-neon",
                effort="medium",
                manifest=manifest,
            )

            self.assertEqual(len(launched), 1)
            argv = launched[0].argv
            joined = " ".join(argv)
            # Tunnel & stream-json flags present
            self.assertIn("-T", argv)
            self.assertIn("-R", argv)
            self.assertIn("127.0.0.1:0:127.0.0.1:40912", argv)
            self.assertIn("-p", argv)
            self.assertIn("2222", argv)
            self.assertIn("worker@gpu-node.example.test", argv)
            self.assertIn("--input-format", joined)
            self.assertIn("--output-format", joined)
            self.assertIn("stream-json", joined)
            self.assertIn("--model", joined)
            self.assertIn("gemini-4-neon", joined)
            # CRITICAL SECURITY INVARIANT: AGYIS_FLEET_TOKEN NEVER on argv!
            self.assertNotIn(token, joined)
            self.assertNotIn("AGYIS_FLEET_TOKEN", joined)

            # Verify token & initial turn delivered strictly on persistent stdin as NDJSON
            stdin_lines = [json.loads(ln) for ln in launched[0].stdin.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(stdin_lines), 2)
            self.assertEqual(stdin_lines[0]["event"], "fleet_bootstrap")
            self.assertEqual(stdin_lines[0]["env"]["AGYIS_FLEET_TOKEN"], token)
            self.assertEqual(stdin_lines[0]["env"]["AGYIS_FLEET_ID"], "flt_stream")
            self.assertEqual(stdin_lines[0]["env"]["AGYIS_FLEET_WORKER"], "gpu-worker")
            self.assertEqual(stdin_lines[0]["env"]["AGYIS_FLEET_BOARD_URL"], "http://127.0.0.1:40912/api/board")
            self.assertEqual(stdin_lines[1], {"event": "user", "message": {"content": "Implement parser tests"}})
            self.assertEqual(handle.turns_sent, 1)

            # Multi-turn follow-up writes cleanly onto the exact same persistent stdin pipe
            turn2 = send_turn_to_worker(handle, "Address review comment #3", board_db=db)
            self.assertTrue(turn2["ok"])
            self.assertEqual(turn2["turns_sent"], 2)
            all_lines = [json.loads(ln) for ln in launched[0].stdin.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(all_lines), 3)
            self.assertEqual(all_lines[2], {"event": "user", "message": {"content": "Address review comment #3"}})

            # Stop worker terminates process and blocks further writes
            stop_res = driver.stop_worker("flt_stream", "gpu-worker")
            self.assertTrue(stop_res["stopped"])
            self.assertTrue(launched[0].terminated)
            after_stop = send_turn_to_worker(handle, "Should fail after stop")
            self.assertFalse(after_stop["ok"])

            # Verify explicit remote_bind_port propagates into default AGYIS_FLEET_BOARD_URL
            db.upsert_member("flt_stream", "gpu-worker-2", node_alias="gpu-node", transport="headless_stream")
            driver.spawn_headless_stream_worker(
                "flt_stream",
                "gpu-worker-2",
                "gpu-node",
                manifest=manifest,
                remote_bind_port=41001,
            )
            self.assertEqual(len(launched), 2)
            self.assertIn("127.0.0.1:41001:127.0.0.1:40912", launched[1].argv)
            boot2 = json.loads(launched[1].stdin.getvalue().splitlines()[0])
            self.assertEqual(boot2["env"]["AGYIS_FLEET_BOARD_URL"], "http://127.0.0.1:41001/api/board")
            driver.stop_worker("flt_stream", "gpu-worker-2")

            # Verify direct bootstrap payload helper and standalone token entropy
            t1, t2 = generate_fleet_token(), generate_fleet_token()
            self.assertNotEqual(t1, t2)
            boot_line = build_bootstrap_stdin_payload(
                fleet_id="flt_x", worker_name="w1", fleet_token=t1, board_url="http://127.0.0.1:40625/api/board"
            )
            self.assertTrue(boot_line.endswith("\n"))
            self.assertEqual(json.loads(boot_line)["env"]["AGYIS_FLEET_TOKEN"], t1)

            # Verify local node command skips SSH -R flags while preserving stream-json
            local_node = FleetNode(alias="anchor", ssh_host="localhost", role="anchor", is_local=True)
            local_argv = build_stream_ssh_command(local_node, anchor_port=40625)
            self.assertNotIn("-R", local_argv)
            self.assertIn("stream-json", local_argv)


class TestStreamEventIngestionAndBridges(unittest.TestCase):
    """Verify NDJSON event parsing, visible dispatch bridge, and Ring 4B status ingestion."""

    def test_ndjson_init_step_update_result_and_error_update_board_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            db.create_fleet("NDJSON Test", fleet_id="flt_nd")
            db.upsert_member("flt_nd", "parser", node_alias="node-a", state="starting")
            handle = WorkerHandle(fleet_id="flt_nd", worker_name="parser", node_alias="node-a")
            driver = FleetBoardDriver(db)

            stream_lines = [
                "not-json noise line\n",
                json.dumps({"event": "init", "session_id": "conv-remote-1", "model": "gemini-4-neon"}) + "\n",
                json.dumps({
                    "event": "step_update",
                    "activity": "running unittest suite",
                    "steps": 4,
                    "usage": {"input_tokens": 1200, "output_tokens": 300},
                }) + "\n",
                json.dumps({
                    "event": "result",
                    "summary": "all 12 tests passed",
                    "steps": 5,
                    "tokens_used": 2100,
                }) + "\n",
            ]
            ingested = driver.consume_worker_stream(handle, stream_lines)
            self.assertEqual([ev["event"]["kind"] for ev in ingested], ["init", "step_update", "result"])

            member = db.get_member("flt_nd", "parser")
            assert member is not None
            self.assertEqual(member["state"], "waiting")
            self.assertEqual(member["conversation_id"], "conv-remote-1")
            self.assertEqual(member["model"], "gemini-4-neon")
            self.assertEqual(member["steps"], 5)
            self.assertEqual(member["tokens_used"], 2100)
            self.assertIn("all 12 tests passed", member["activity"])

            # Error event marks member stopped and records last_error metadata
            err_res = apply_stream_event(
                db,
                "flt_nd",
                "parser",
                json.dumps({"event": "error", "error": "HTTP 429 quota exceeded"}),
                handle=handle,
            )
            assert err_res is not None
            self.assertEqual(err_res["event"]["state"], "stopped")
            m_err = db.get_member("flt_nd", "parser")
            assert m_err is not None
            self.assertEqual(m_err["state"], "stopped")
            self.assertIn("429", m_err["activity"])
            self.assertEqual(m_err["metadata"]["last_error"], "HTTP 429 quota exceeded")
            self.assertIsNone(parse_stream_json_event("{broken"))
            self.assertIsNone(parse_stream_json_event(json.dumps({"event": "unknown_noop"})))

    def test_visible_transport_bridge_and_ring4b_status_ingestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            jobs_db = FleetJobsDB(root / "jobs.db")
            db.create_fleet("Bridges", fleet_id="flt_br")
            db.upsert_member("flt_br", "vis-worker", node_alias="anchor", transport="visible", state="starting")
            db.upsert_member("flt_br", "cloud-worker", node_alias="cloud:gemini-api", transport="cloud_4b", state="starting")

            manifest = FleetManifest(
                anchor="anchor",
                nodes=[FleetNode(alias="anchor", ssh_host="localhost", role="anchor", is_local=True)],
            )
            reg = WorkerRegistry()

            def _fake_usage(_cmd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess([], 0, stdout=json.dumps({"pools": [{"pool": "gemini", "remaining_pct": 85.0}]}), stderr="")

            def _fake_local_exec(_cmd: str, _stdin: Optional[str], _timeout: float) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess([], 0, stdout=json.dumps({"conversation": {"id": "vis-cid-777"}}), stderr="")

            vis = dispatch_visible_worker(
                db,
                "flt_br",
                "vis-worker",
                "anchor",
                "Inspect UI layout",
                manifest=manifest,
                jobs_db=jobs_db,
                local_runner=_fake_local_exec,
                usage_runner=_fake_usage,
                registry=reg,
            )
            self.assertTrue(vis["ok"])
            self.assertEqual(vis["remote_conversation_id"], "vis-cid-777")
            m_vis = db.get_member("flt_br", "vis-worker")
            assert m_vis is not None
            self.assertEqual(m_vis["state"], "working")
            self.assertEqual(m_vis["conversation_id"], "vis-cid-777")
            self.assertIsNotNone(reg.get("flt_br", "vis-worker"))

            # Ring 4B status ingestion updates board_db and posts terminal [done]
            c_job = jobs_db.create_job(
                ring="ring4b",
                target="cloud:gemini-api:antigravity-preview-09-2026",
                mode="cloud_4b",
                status="running",
                prompt_summary="Run cloud lint",
                result={"remote_job_id": "rem-4b-99"},
            )

            def _fake_cloud_poll(_cmd: Any, _cwd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(
                    [],
                    0,
                    stdout=json.dumps({
                        "status": "completed",
                        "branch_or_pr": "PR #404",
                        "tokens_used": 18500,
                        "environment_id": "env-warm-1",
                    }),
                    stderr="",
                )

            c_res = ingest_cloud_4b_status(
                db,
                "flt_br",
                "cloud-worker",
                c_job["job_id"],
                jobs_db=jobs_db,
                cli_runner=_fake_cloud_poll,
                post_on_terminal=True,
            )
            self.assertTrue(c_res["ok"])
            self.assertEqual(c_res["cloud_status"], "completed")
            m_cloud = db.get_member("flt_br", "cloud-worker")
            assert m_cloud is not None
            self.assertEqual(m_cloud["state"], "done")
            self.assertEqual(m_cloud["tokens_used"], 18500)
            self.assertEqual(m_cloud["metadata"]["branch_or_pr"], "PR #404")
            self.assertIsNotNone(c_res["posted_message"])
            self.assertTrue(c_res["posted_message"]["is_done"])


class TestWakeupCoalescerAndBoundedRegistry(unittest.TestCase):
    """Verify dual-mode WakeupCoalescer (Desktop LS + CLI fallback) and MAX_ACTIVE_WORKERS cap."""

    def test_wakeup_coalescer_desktop_ls_burst_and_cli_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            db.create_fleet("Wakeup Fleet", fleet_id="flt_wk", coordinator_cid="cid-anchor-1")
            db.upsert_member("flt_wk", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
            db.upsert_member("flt_wk", "worker-1", role="worker", state="working")

            now = [100.0]
            pushed: List[Dict[str, Any]] = []

            def _fake_ls_sender(cid: str, msg: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
                pushed.append({"cid": cid, "msg": msg, "ctx": ctx})
                return {"success": True, "transport_used": "agentapi"}

            coalescer = WakeupCoalescer(
                window_seconds=1.5,
                clock=lambda: now[0],
                ls_sender=_fake_ls_sender,
                board_db=db,
            )
            m1 = db.post_message("flt_wk", "worker-1", "@coordinator first update")
            m2 = db.post_message("flt_wk", "worker-1", "@coordinator [done] finished slice")

            # Two posts within 0.5s coalesce without firing immediately
            r1 = coalescer.enqueue("flt_wk", m1)
            self.assertTrue(r1["queued"])
            self.assertFalse(r1["flushed"])
            now[0] += 0.5
            r2 = coalescer.enqueue("flt_wk", m2)
            self.assertTrue(r2["queued"])
            self.assertEqual(r2["pending_count"], 2)
            self.assertEqual(len(pushed), 0)

            # Advance clock past 1.5s window (zero real sleep!) -> single coalesced Desktop LS push
            now[0] += 1.2
            flushed = coalescer.flush_due("flt_wk")
            self.assertEqual(len(flushed), 1)
            res = flushed[0]
            self.assertEqual(res["mode"], "desktop_ls")
            self.assertFalse(res["fallback"])
            self.assertEqual(res["coalesced_count"], 2)
            self.assertEqual(res["seqs"], [m1["seq"], m2["seq"]])
            self.assertEqual(len(pushed), 1)
            self.assertEqual(pushed[0]["cid"], "cid-anchor-1")
            self.assertIn(f"[FLEET-WAKE fleet=flt_wk seqs={m1['seq']},{m2['seq']}]", pushed[0]["msg"])

            # Already-nudged seq is skipped cleanly
            dup = coalescer.enqueue("flt_wk", m2, force_flush=True)
            self.assertTrue(dup["skipped"])

            # CLI / sandbox fallback when LS push fails or unavailable
            def _failing_ls_sender(_cid: str, _msg: str, _ctx: Dict[str, Any]) -> Dict[str, Any]:
                return {"success": False, "status": "unavailable", "error": "LS connection refused"}

            cli_coalescer = WakeupCoalescer(
                window_seconds=0.0,
                clock=lambda: now[0],
                ls_sender=_failing_ls_sender,
                board_db=db,
            )
            m3 = db.post_message("flt_wk", "worker-1", "@coordinator [stall] tunnel offline")
            fb = cli_coalescer.enqueue("flt_wk", m3, force_flush=True)
            self.assertTrue(fb["ok"])
            self.assertEqual(fb["mode"], "cli_wait_event")
            self.assertTrue(fb["fallback"])
            self.assertEqual(fb["fallback_reason"], "LS connection refused")
            self.assertEqual(fb["ndjson_event"]["event"], "fleet_wake")
            self.assertEqual(fb["ndjson_event"]["seqs"], [m3["seq"]])

            # Verify wait_for_board_event immediately observes m3 after m2 (zero real sleep)
            wait_res = wait_for_board_event(
                db,
                "flt_wk",
                since=m2["seq"],
                target="coordinator",
                timeout=1.0,
                clock=lambda: now[0],
                sleeper=lambda _s: None,
            )
            self.assertTrue(wait_res["ok"])
            self.assertEqual([ev["seq"] for ev in wait_res["events"]], [m3["seq"]])

            # Default steer_conversation path passes synthetic caller_cid="fleet:<id>" to avoid self_target
            captured_steer: Dict[str, Any] = {}

            def _fake_steer(target_cid: str, message: str, **kwargs: Any) -> Dict[str, Any]:
                captured_steer.update({"target_cid": target_cid, "message": message, **kwargs})
                return {"success": True, "transport_used": "ls_rpc"}

            from unittest.mock import patch

            with patch("harness.fleet.board_driver.steer_conversation", side_effect=_fake_steer):
                default_coalescer = WakeupCoalescer(window_seconds=0.0, clock=lambda: now[0], board_db=db)
                m4 = db.post_message("flt_wk", "worker-1", "@coordinator [done] default steer check")
                d_res = default_coalescer.enqueue("flt_wk", m4, force_flush=True)
            self.assertTrue(d_res["ok"])
            self.assertEqual(d_res["mode"], "desktop_ls")
            self.assertEqual(d_res["transport_used"], "ls_rpc")
            self.assertEqual(captured_steer["target_cid"], "cid-anchor-1")
            self.assertEqual(captured_steer["caller_cid"], "fleet:flt_wk")

    def test_worker_registry_enforces_max_active_workers_bound_and_dead_eviction(self) -> None:
        reg = WorkerRegistry(max_workers=MAX_ACTIVE_WORKERS)
        for idx in range(MAX_ACTIVE_WORKERS):
            proc = _FakePipeProc(["agy"])
            reg.register(
                WorkerHandle(
                    fleet_id="flt_cap",
                    worker_name=f"w-{idx:02d}",
                    node_alias="node-a",
                    proc=proc,
                    stdin=proc.stdin,
                    state="working",
                )
            )
        self.assertEqual(len(reg), MAX_ACTIVE_WORKERS)

        # 65th active worker rejected deterministically
        extra_proc = _FakePipeProc(["agy"])
        with self.assertRaises(RuntimeError):
            reg.register(
                WorkerHandle(
                    fleet_id="flt_cap",
                    worker_name="w-overflow",
                    node_alias="node-a",
                    proc=extra_proc,
                    stdin=extra_proc.stdin,
                    state="working",
                )
            )

        # Once one worker stops, registry evicts the inactive handle to accept a new one while staying <= 64
        h0 = reg.get("flt_cap", "w-00")
        assert h0 is not None
        h0.state = "stopped"
        reg.register(
            WorkerHandle(
                fleet_id="flt_cap",
                worker_name="w-replacement",
                node_alias="node-a",
                proc=extra_proc,
                stdin=extra_proc.stdin,
                state="working",
            )
        )
        self.assertEqual(len(reg), MAX_ACTIVE_WORKERS)
        self.assertIsNone(reg.get("flt_cap", "w-00"))
        self.assertIsNotNone(reg.get("flt_cap", "w-replacement"))


if __name__ == "__main__":
    unittest.main()
