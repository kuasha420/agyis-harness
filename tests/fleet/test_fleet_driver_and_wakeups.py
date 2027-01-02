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

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import patch

import pytest

from harness.cli import main as cli_main

pytestmark = pytest.mark.integration

from harness.fleet.board_client import remote_board_post, remote_board_read
from harness.fleet.board_db import FleetBoardDB, wait_for_board_event
from harness.fleet.board_driver import (
    FleetBoardDriver,
    MAX_ACTIVE_WORKERS,
    REMOTE_PATH_EXPORT,
    WakeupCoalescer,
    WorkerHandle,
    WorkerRegistry,
    _REMOTE_STDIN_ENV_EXEC,
    _read_allocated_remote_port,
    apply_stream_event,
    build_bootstrap_stdin_payload,
    build_reverse_tunnel_args,
    build_stream_ssh_command,
    dispatch_visible_worker,
    format_nested_swarm_prompt,
    generate_fleet_token,
    ingest_cloud_4b_status,
    load_subswarm_watcher_script,
    parse_stream_json_event,
    send_turn_to_worker,
)
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.remote.runner import RemoteRunner


class _FakePipeProc:
    """Hermetic duck-typed subprocess.Popen replacement with in-memory stdin/stdout pipes."""

    def __init__(
        self,
        argv: List[str],
        stdout_lines: Optional[List[str]] = None,
        stderr_lines: Optional[List[str]] = None,
    ) -> None:
        self.argv = list(argv)
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(stdout_lines or []))
        self.stderr = io.StringIO("".join(stderr_lines or []))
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

            driver = FleetBoardDriver(
                db,
                anchor_port=40912,
                popen_factory=_fake_popen,
                ssh_runner=runner,
                broker_file=root / "broker.json",
                token_file=root / "tokens.json",
            )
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
            driver_handles: List[WorkerHandle] = [handle]
            try:

                self.assertEqual(len(launched), 1)
                argv = launched[0].argv
                joined = " ".join(argv)
                # Tunnel & stream-json flags present, with ControlMaster explicitly disabled so -R works!
                self.assertIn("-T", argv)
                self.assertIn("-R", argv)
                self.assertIn("127.0.0.1:0:127.0.0.1:40912", argv)
                self.assertIn("ControlMaster=no", argv)
                self.assertIn("ControlPath=none", argv)
                self.assertIn("ControlPersist=no", argv)
                self.assertFalse(any("ControlMaster=auto" in a for a in argv))
                self.assertFalse(any("cm_%C" in a for a in argv))
                self.assertIn("-p", argv)
                self.assertIn("2222", argv)
                self.assertIn("worker@gpu-node.example.test", argv)
                self.assertIn("--input-format", joined)
                self.assertIn("--output-format", joined)
                self.assertIn("stream-json", joined)
                self.assertIn("--mode auto --dangerously-skip-permissions", joined)
                self.assertIn("--model", joined)
                self.assertIn("gemini-4-neon", joined)
                # Opt-out skip_permissions=False omits --mode auto --dangerously-skip-permissions
                no_skip_joined = " ".join(build_stream_ssh_command(node, anchor_port=40912, runner=runner, skip_permissions=False))
                self.assertNotIn("--dangerously-skip-permissions", no_skip_joined)
                self.assertNotIn("--mode", no_skip_joined)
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
                driver_handles.append(
                    driver.spawn_headless_stream_worker(
                        "flt_stream",
                        "gpu-worker-2",
                        "gpu-node",
                        manifest=manifest,
                        remote_bind_port=41001,
                    )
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

                # Verify local node command skips SSH -R flags while preserving stream-json + default skip_permissions
                local_node = FleetNode(alias="anchor", ssh_host="localhost", role="anchor", is_local=True)
                local_argv = build_stream_ssh_command(local_node, anchor_port=40625)
                self.assertNotIn("-R", local_argv)
                self.assertIn("stream-json", local_argv)
                self.assertIn("--mode", local_argv)
                self.assertIn("auto", local_argv)
                self.assertIn("--dangerously-skip-permissions", local_argv)
                local_opt_out = build_stream_ssh_command(local_node, anchor_port=40625, skip_permissions=False)
                self.assertNotIn("--dangerously-skip-permissions", local_opt_out)

                # Verify remote PATH export appends user bins AFTER $PATH, tilde ~/ expands via "$HOME"/...
                self.assertTrue(REMOTE_PATH_EXPORT.startswith('export PATH="$PATH:'))
                self.assertIn(f"{REMOTE_PATH_EXPORT}; cd ", joined)
                no_ws_argv = build_stream_ssh_command(node, anchor_port=40912, runner=runner)
                self.assertIn(f"{REMOTE_PATH_EXPORT}; exec ", " ".join(no_ws_argv))
                tilde_argv = build_stream_ssh_command(
                    node, anchor_port=40912, workspace_path="~/repos/proj/.worktrees/w1", runner=runner
                )
                tilde_joined = " ".join(tilde_argv)
                self.assertIn('cd "$HOME"/repos/proj/.worktrees/w1 && exec ', tilde_joined)
                self.assertNotIn("'~/repos/proj/.worktrees/w1'", tilde_joined)
                self.assertIn(".local", _REMOTE_STDIN_ENV_EXEC)
                self.assertIn("antigravity", _REMOTE_STDIN_ENV_EXEC)

                # Verify immediate SSH exit and BrokenPipeError on bootstrap never leak dead handles
                class _DeadExitProc(_FakePipeProc):
                    def __init__(self, argv: List[str]) -> None:
                        super().__init__(argv, stderr_lines=["ssh: connect to host gpu port 22: Connection refused\n"])
                        self._rc = 255

                dead_driver = FleetBoardDriver(
                    db, anchor_port=40912, token_file=root / "tokens.json",
                    popen_factory=lambda a, **_kw: _DeadExitProc(a), ssh_runner=runner,
                )
                with self.assertRaises(RuntimeError) as ctx_dead:
                    dead_driver.spawn_headless_stream_worker("flt_stream", "dead-w", node, brief="fail fast")
                self.assertIn("Connection refused", str(ctx_dead.exception))
                self.assertIsNone(dead_driver.registry.get("flt_stream", "dead-w"))

                class _BrokenPipeStdin:
                    def write(self, _s: str) -> int:
                        raise BrokenPipeError("broken stdin pipe")

                    def flush(self) -> None:
                        pass

                class _BrokenPipeProc(_FakePipeProc):
                    def __init__(self, argv: List[str]) -> None:
                        super().__init__(argv, stderr_lines=["Permission denied (publickey)\n"])
                        self.stdin = _BrokenPipeStdin()  # type: ignore[assignment]

                bp_driver = FleetBoardDriver(
                    db, anchor_port=40912, token_file=root / "tokens.json",
                    popen_factory=lambda a, **_kw: _BrokenPipeProc(a), ssh_runner=runner,
                )
                with self.assertRaises(RuntimeError) as ctx_bp:
                    bp_driver.spawn_headless_stream_worker("flt_stream", "bp-w", node, brief="broken pipe")
                self.assertIn("Permission denied", str(ctx_bp.exception))
                self.assertIsNone(bp_driver.registry.get("flt_stream", "bp-w"))
            finally:
                for h in driver_handles:
                    for t in (h._stdout_thread, h._stderr_thread):
                        if t is not None and t.is_alive():
                            t.join(timeout=2.0)
                bp_driver.close() if "bp_driver" in locals() else None
                dead_driver.close() if "dead_driver" in locals() else None
                driver.close()

    def test_broker_discovery_persisted_token_ephemeral_fallback_and_allocated_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Broker Test", fleet_id="flt_brk", coordinator_cid="cid-root", repo_root=str(root))
            db.upsert_member("flt_brk", "gpu-w1", node_alias="gpu-node", transport="headless_stream")
            broker_file = root / "broker.json"
            token_file = root / "broker_tokens.json"
            node = FleetNode(alias="gpu-node", ssh_host="dev@gpu.example.test", role="worker")
            runner = RemoteRunner(socket_dir=root / "ssh")
            launched: List[_FakePipeProc] = []

            def _fake_popen_alloc(argv: List[str], **_kwargs: Any) -> _FakePipeProc:
                proc = _FakePipeProc(
                    argv,
                    stderr_lines=[
                        "Warning: Permanently added 'gpu.example.test'\n",
                        "Allocated port 54321 for remote forward to 127.0.0.1:0\n",
                    ],
                )
                launched.append(proc)
                return proc

            # 1) Active loopback FleetBoardServer discovered + persisted token immediately authorized
            with FleetBoardServer(
                board_db=db, broker_file=broker_file, token_file=token_file, mode="sidecar"
            ) as srv:
                driver = FleetBoardDriver(
                    db,
                    anchor_port=None,
                    broker_file=broker_file,
                    token_file=token_file,
                    popen_factory=_fake_popen_alloc,
                    ssh_runner=runner,
                )
                handle = driver.spawn_headless_stream_worker("flt_brk", "gpu-w1", node, brief="Run checks")
                try:
                    self.assertEqual(driver.anchor_port, srv.port)
                    self.assertIn(f"127.0.0.1:0:127.0.0.1:{srv.port}", launched[0].argv)
                    self.assertEqual(handle.remote_bind_port, 54321)
                    self.assertIn("Warning: Permanently added 'gpu.example.test'", list(handle.stderr_tail))
                    boot = json.loads(launched[0].stdin.getvalue().splitlines()[0])
                    self.assertEqual(boot["env"]["AGYIS_FLEET_BOARD_URL"], "http://127.0.0.1:54321/api/board")
                    tok = boot["env"]["AGYIS_FLEET_TOKEN"]

                    # Persisted token is immediately accepted by the live sidecar FleetBoardServer
                    post_res = remote_board_post(srv.url, tok, fleet_id="flt_brk", agent="gpu-w1", text="@coordinator ready")
                    self.assertTrue(post_res["ok"])
                    read_res = remote_board_read(srv.url, tok, fleet_id="flt_brk", since=0)
                    self.assertTrue(read_res["ok"])
                    self.assertEqual(len(read_res["messages"]), 1)

                    # Second driver instance reuses persisted token without invalidating existing workers
                    driver2 = FleetBoardDriver(db, anchor_port=None, broker_file=broker_file, token_file=token_file)
                    try:
                        self.assertEqual(driver2.get_or_create_token("flt_brk"), tok)
                    finally:
                        driver2.close()
                    driver.stop_worker("flt_brk", "gpu-w1")
                finally:
                    for t in (handle._stdout_thread, handle._stderr_thread):
                        if t is not None and t.is_alive():
                            t.join(timeout=2.0)
                    driver.close()

            # 2) When no broker is active and auto_start_broker=True, ephemeral broker auto-starts & closes cleanly
            eph_broker_file = root / "eph_broker.json"
            eph_token_file = root / "eph_tokens.json"
            eph_driver = FleetBoardDriver(
                db,
                anchor_port=None,
                broker_file=eph_broker_file,
                token_file=eph_token_file,
                auto_start_broker=True,
                popen_factory=_fake_popen_alloc,
                ssh_runner=runner,
            )
            try:
                info = eph_driver.ensure_broker()
                self.assertEqual(info["mode"], "ephemeral")
                self.assertGreater(info["port"], 0)
                self.assertEqual(eph_driver.anchor_port, info["port"])
                self.assertTrue(eph_broker_file.is_file())
                eph_tok = eph_driver.get_or_create_token("flt_brk")
                r_post = remote_board_post(info["url"], eph_tok, fleet_id="flt_brk", agent="gpu-w1", text="via ephemeral")
                self.assertTrue(r_post["ok"])
            finally:
                eph_driver.close()
            self.assertFalse(eph_broker_file.exists())

    def test_background_reader_threads_with_os_pipes_and_live_nested_result_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Pipe Reader Test", fleet_id="flt_pipe")
            db.upsert_member("flt_pipe", "live-w1", node_alias="gpu-node", state="starting")
            db.upsert_member("flt_pipe", "eof-w2", node_alias="gpu-node", state="starting")
            node = FleetNode(alias="gpu-node", ssh_host="dev@gpu.example.test", role="worker")
            runner = RemoteRunner(socket_dir=root / "ssh")

            # Real OS pipes for stdout + stderr to verify select()-based port parsing & live daemon drain
            out_r, out_w = os.pipe()
            err_r, err_w = os.pipe()
            out_rf, out_wf = os.fdopen(out_r, "r", encoding="utf-8"), os.fdopen(out_w, "w", encoding="utf-8")
            err_rf, err_wf = os.fdopen(err_r, "r", encoding="utf-8"), os.fdopen(err_w, "w", encoding="utf-8")

            class _RealPipeMockProc:
                def __init__(self) -> None:
                    self.stdin = io.StringIO()
                    self.stdout = out_rf
                    self.stderr = err_rf
                    self._rc: Optional[int] = None

                def poll(self) -> Optional[int]:
                    return self._rc

                def terminate(self) -> None:
                    self._rc = 0

                def wait(self, timeout: Optional[float] = None) -> int:
                    self._rc = 0
                    return 0

            # Pre-write SSH tunnel allocation onto real OS pipe BEFORE spawn
            err_wf.write("SSH mux ready\nAllocated port 55123 for remote forward to 127.0.0.1:40912\n")
            err_wf.flush()

            driver = FleetBoardDriver(
                db,
                anchor_port=40912,
                token_file=root / "tokens.json",
                popen_factory=lambda _argv, **_kw: _RealPipeMockProc(),
                ssh_runner=runner,
                start_reader_threads=True,
            )
            handle = driver.spawn_headless_stream_worker("flt_pipe", "live-w1", node, brief="Run live task")
            try:
                self.assertEqual(handle.remote_bind_port, 55123)
                boot = json.loads(handle.stdin.getvalue().splitlines()[0])  # type: ignore[union-attr]
                self.assertEqual(boot["env"]["AGYIS_FLEET_BOARD_URL"], "http://127.0.0.1:55123/api/board")

                # Stream trailing stderr + live `agy` nested result JSON through real OS pipes
                err_wf.write("stderr trailing line after alloc\n")
                err_wf.close()
                out_wf.write(
                    json.dumps({
                        "event": "result",
                        "result": {
                            "conversation_id": "cid-live-nested-1",
                            "status": "success",
                            "response": "Completed live task cleanly.",
                            "model": "gemini-4-neon",
                            "usage": {"total_tokens": 3456},
                        },
                    })
                    + "\n"
                )
                out_wf.close()

                assert handle._stdout_thread is not None and handle._stderr_thread is not None
                handle._stdout_thread.join(timeout=2.0)
                handle._stderr_thread.join(timeout=2.0)
                out_rf.close()
                err_rf.close()
            finally:
                with contextlib.suppress(OSError):
                    err_wf.close()
                with contextlib.suppress(OSError):
                    out_wf.close()
                for t in (handle._stdout_thread, handle._stderr_thread):
                    if t is not None and t.is_alive():
                        t.join(timeout=2.0)
                with contextlib.suppress(OSError):
                    out_rf.close()
                with contextlib.suppress(OSError):
                    err_rf.close()
                driver.close()

            # Clean `result` preserves "waiting" on EOF, increments single-turn steps to 1, and drains stderr tail
            self.assertEqual(handle.state, "waiting")
            self.assertEqual(handle.steps, 1)
            self.assertIn("SSH mux ready", list(handle.stderr_tail))
            self.assertIn("stderr trailing line after alloc", list(handle.stderr_tail))
            m1 = db.get_member("flt_pipe", "live-w1")
            assert m1 is not None
            self.assertEqual(m1["state"], "waiting")
            self.assertEqual(m1["conversation_id"], "cid-live-nested-1")
            self.assertEqual(m1["model"], "gemini-4-neon")
            self.assertEqual(m1["steps"], 1)
            self.assertEqual(m1["tokens_used"], 3456)
            self.assertEqual(m1["activity"], "Completed live task cleanly.")

            # Unexpected EOF while working marks handle & board_db stopped
            eof_proc = _FakePipeProc(["agy"], stdout_lines=[json.dumps({"event": "init", "session_id": "cid-eof"}) + "\n"])
            driver_eof = FleetBoardDriver(
                db,
                anchor_port=40912,
                token_file=root / "tokens.json",
                popen_factory=lambda _argv, **_kw: eof_proc,
                ssh_runner=runner,
                start_reader_threads=True,
            )
            h_eof = driver_eof.spawn_headless_stream_worker("flt_pipe", "eof-w2", node, brief="Crash mid-turn")
            try:
                assert h_eof._stdout_thread is not None and h_eof._stderr_thread is not None
                h_eof._stdout_thread.join(timeout=2.0)
                h_eof._stderr_thread.join(timeout=2.0)
            finally:
                for t in (h_eof._stdout_thread, h_eof._stderr_thread):
                    if t is not None and t.is_alive():
                        t.join(timeout=2.0)
                driver_eof.close()
            self.assertEqual(h_eof.state, "stopped")
            m2 = db.get_member("flt_pipe", "eof-w2")
            assert m2 is not None
            self.assertEqual(m2["state"], "stopped")

            # Verify nested error result & empty-dict result never stringify dicts
            err_ev = parse_stream_json_event(
                json.dumps({
                    "event": "result",
                    "result": {
                        "conversation_id": "cid-err-9",
                        "status": "error",
                        "error": "Model quota exhausted",
                        "usage": {"input_tokens": 120, "output_tokens": 30},
                    },
                })
            )
            assert err_ev is not None
            self.assertEqual(err_ev["kind"], "result")
            self.assertEqual(err_ev["state"], "stopped")
            self.assertTrue(err_ev["is_error"])
            self.assertEqual(err_ev["error"], "Model quota exhausted")
            self.assertEqual(err_ev["tokens_used"], 150)

            empty_nested = parse_stream_json_event(json.dumps({"event": "result", "result": {"status": "success"}}))
            assert empty_nested is not None
            self.assertEqual(empty_nested["activity"], "turn complete; waiting")
            self.assertNotIn("{", empty_nested["activity"])

            # Direct EOF check on _read_allocated_remote_port with closed OS pipe (stops immediately, no timeout wait)
            p_r, p_w = os.pipe()
            os.write(p_w, b"no port here\n")
            os.close(p_w)
            with os.fdopen(p_r, "r", encoding="utf-8") as rf:
                port_none, cap = _read_allocated_remote_port(rf, timeout=5.0)
            self.assertIsNone(port_none)
            self.assertEqual(cap, ["no port here"])

    def test_cli_detached_supervisor_real_subprocess_no_sigpipe_and_broker_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_file = root / "sup_board.db"
            db = FleetBoardDB(db_file)
            db.create_fleet("Detached CLI", fleet_id="flt_sup", repo_root=str(root))
            fake_bin = root / "fake_bin"
            fake_bin.mkdir(parents=True, exist_ok=True)
            sup_broker = root / "sup_broker.json"
            sup_tokens = root / "sup_tokens.json"
            iso_home = root / "iso_home"
            poison_bin = iso_home / ".local" / "bin"
            poison_bin.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                fake_agy_py = fake_bin / "fake_agy.py"
                fake_agy_py.write_text(
                    "import sys\n"
                    "t1 = sys.stdin.readline()\n"
                    "if not t1:\n"
                    "    raise SystemExit(1)\n"
                    "print('{\"event\":\"result\",\"result\":{\"conversation_id\":\"cid-cli-sup\",\"status\":\"success\",\"response\":\"turn 1 ok\",\"usage\":{\"total_tokens\":500}}}', flush=True)\n"
                    "t2 = sys.stdin.readline()\n"
                    "if not t2:\n"
                    "    raise SystemExit(1)\n"
                    "if 'follow-up-turn-2' in t2:\n"
                    "    print('{\"event\":\"result\",\"result\":{\"conversation_id\":\"cid-cli-sup\",\"status\":\"success\",\"response\":\"turn 2 ok\",\"usage\":{\"total_tokens\":777}}}', flush=True)\n",
                    encoding="utf-8",
                )
                (fake_bin / "agy.cmd").write_text(
                    f'@echo off\r\n"{sys.executable}" "%~dp0fake_agy.py" %*\r\n',
                    encoding="utf-8",
                )
                (poison_bin / "agy.cmd").write_text(
                    "@echo off\r\necho SHADOWED_BY_HOME_LOCAL_BIN 1>&2\r\nexit /b 99\r\n",
                    encoding="utf-8",
                )
            else:
                fake_agy = fake_bin / "agy"
                fake_agy.write_text(
                    "#!/bin/sh\n"
                    "IFS= read -r _turn1 || exit 1\n"
                    'printf \'%s\\n\' \'{"event":"result","result":{"conversation_id":"cid-cli-sup","status":"success","response":"turn 1 ok","usage":{"total_tokens":500}}}\'\n'
                    "IFS= read -r _turn2 || exit 1\n"
                    "case \"$_turn2\" in\n"
                    "  *follow-up-turn-2*)\n"
                    '    printf \'%s\\n\' \'{"event":"result","result":{"conversation_id":"cid-cli-sup","status":"success","response":"turn 2 ok","usage":{"total_tokens":777}}}\'\n'
                    "    ;;\n"
                    "esac\n",
                    encoding="utf-8",
                )
                fake_agy.chmod(fake_agy.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                poison_agy = poison_bin / "agy"
                poison_agy.write_text("#!/bin/sh\necho SHADOWED_BY_HOME_LOCAL_BIN >&2\nexit 99\n", encoding="utf-8")
                poison_agy.chmod(poison_agy.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

            buf = io.StringIO()
            with patch.dict(
                os.environ,
                {
                    "HOME": str(iso_home),
                    "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                    "AGYIS_FLEET_BROKER_FILE": str(sup_broker),
                    "AGYIS_FLEET_TOKEN_FILE": str(sup_tokens),
                    "AGYIS_HARNESS_STATE_DIR": str(root / "sup_state"),
                    "AGYIS_DATA_DIR": str(root / "sup_data"),
                },
            ), contextlib.redirect_stdout(buf):
                rc = cli_main([
                    "fleet", "add", "w-detached", "--fleet", "flt_sup", "--node", "local",
                    "--brief", "run detached fake agy", "--db", str(db_file), "--json",
                ])
            self.assertEqual(rc, 0)
            det_data = json.loads(buf.getvalue())
            self.assertTrue(det_data["launch"]["ok"])
            sup_pid = int(det_data["launch"].get("supervisor_pid") or 0)
            self.assertGreater(sup_pid, 0)

            # Wait for turn 1 result, then post @w-detached follow-up turn 2 to prove live mention forwarding!
            poll_ev = threading.Event()
            deadline = time.monotonic() + 10.0
            mem_t1: Dict[str, Any] = {}
            while time.monotonic() < deadline:
                mem_t1 = db.get_member("flt_sup", "w-detached") or {}
                if mem_t1.get("state") == "waiting" and mem_t1.get("tokens_used") == 500:
                    break
                poll_ev.wait(0.01)
            self.assertEqual(mem_t1.get("tokens_used"), 500)
            self.assertEqual(mem_t1.get("activity"), "turn 1 ok")
            db.post_message("flt_sup", "coordinator", "@w-detached follow-up-turn-2")

            from harness.utils.proc import is_pid_alive

            mem_det: Dict[str, Any] = {}
            sup_gone = False
            while time.monotonic() < deadline:
                mem_det = db.get_member("flt_sup", "w-detached") or {}
                sup_gone = not is_pid_alive(sup_pid)
                if mem_det.get("state") == "waiting" and mem_det.get("tokens_used") == 777 and not sup_broker.exists() and sup_gone:
                    break
                poll_ev.wait(0.01)
            self.assertTrue(sup_gone)
            self.assertEqual(mem_det.get("state"), "waiting")
            self.assertEqual(mem_det.get("steps"), 1)
            self.assertEqual(mem_det.get("tokens_used"), 777)
            self.assertEqual(mem_det.get("activity"), "turn 2 ok")
            self.assertEqual(mem_det.get("conversation_id"), "cid-cli-sup")
            self.assertFalse(sup_broker.exists())

    def test_path_append_non_shadowing_nested_lead_prompt_and_live_subswarm_watcher_push(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) PATH append fallback: $HOME/.local/bin IS appended and found when command isn't in initial PATH
            fake_home = root / "home"
            home_bin = fake_home / ".local" / "bin"
            fake_bin = root / "fake_bin"
            empty_bin = root / "empty_bin"
            for d in (home_bin, fake_bin, empty_bin):
                d.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                (home_bin / "agy_home_only.cmd").write_text("@echo FROM_HOME_LOCAL_BIN\r\n", encoding="utf-8")
                (fake_bin / "agy.cmd").write_text(
                    "@echo off\r\nset /p _line=\r\necho %_line%\r\nset /p _eof=\r\nexit /b 0\r\n",
                    encoding="utf-8",
                )
                fallback_env = {
                    "HOME": str(fake_home),
                    "USERPROFILE": str(fake_home),
                    "PATH": str(empty_bin),
                    "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
                    "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
                }
            else:
                (home_bin / "agy").write_text("#!/bin/sh\necho SHADOWED >&2\nexit 99\n", encoding="utf-8")
                (home_bin / "agy_home_only").write_text("#!/bin/sh\necho FROM_HOME_LOCAL_BIN\n", encoding="utf-8")
                (fake_bin / "agy").write_text("#!/bin/sh\nIFS= read -r _line || true\nprintf '%s\\n' \"$_line\"\nIFS= read -r _eof || true\n", encoding="utf-8")
                for p in (home_bin / "agy", home_bin / "agy_home_only", fake_bin / "agy"):
                    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                fallback_env = {"HOME": str(fake_home), "PATH": str(empty_bin)}

            boot_line = json.dumps({"event": "fleet_bootstrap", "env": {"AGYIS_FLEET_ID": "flt_p"}}) + "\n"
            r_fallback = subprocess.run(
                [sys.executable, "-s", "-c", _REMOTE_STDIN_ENV_EXEC, "agy_home_only"],
                input=boot_line, capture_output=True, text=True, timeout=5.0, check=False,
                env=fallback_env,
            )
            self.assertEqual(r_fallback.returncode, 0)
            self.assertEqual(r_fallback.stdout.strip(), "FROM_HOME_LOCAL_BIN")

            # 2) format_nested_swarm_prompt & spawn_headless_stream_worker nested_swarm=True / role="lead"
            self.assertEqual(format_nested_swarm_prompt("build api", nested_swarm=True), "/swarm build api")
            self.assertEqual(format_nested_swarm_prompt("@lead-1 build api", role="lead"), "/swarm @lead-1 build api")
            self.assertEqual(format_nested_swarm_prompt("/swarm build api", nested_swarm=True), "/swarm build api")
            self.assertEqual(format_nested_swarm_prompt("@lead-1 /swarm build api", role="lead"), "/swarm @lead-1 build api")
            self.assertEqual(format_nested_swarm_prompt("build api", nested_swarm=False, role="worker"), "build api")

            db = FleetBoardDB(root / "nested.db")
            db.create_fleet("Nested Swarm", fleet_id="flt_nest", repo_root=str(root))
            db.upsert_member("flt_nest", "lead-1", node_alias="gpu-node", role="lead", transport="headless_stream")
            node = FleetNode(alias="gpu-node", ssh_host="dev@gpu.example.test", role="worker")
            launched: List[_FakePipeProc] = []
            driver = FleetBoardDriver(
                db, anchor_port=40912, token_file=root / "nest_tokens.json",
                popen_factory=lambda a, **_kw: (launched.append(p := _FakePipeProc(a)) or p),
                ssh_runner=RemoteRunner(socket_dir=root / "ssh"),
            )
            h_lead = driver.spawn_headless_stream_worker("flt_nest", "lead-1", node, brief="@lead-1 Coordinate backend", nested_swarm=True, role="lead")
            try:
                lines = [json.loads(ln) for ln in launched[0].stdin.getvalue().splitlines() if ln.strip()]
                self.assertEqual(lines[0]["env"]["AGYIS_FLEET_WATCH_SUBSWARM"], "1")
                self.assertTrue(lines[0].get("watcher_src"))
                self.assertNotIn(lines[0]["env"]["AGYIS_FLEET_TOKEN"], lines[0]["watcher_src"])
                self.assertEqual(lines[1]["message"]["content"], "/swarm @lead-1 Coordinate backend")
                m_lead = db.get_member("flt_nest", "lead-1")
                assert m_lead is not None
                self.assertTrue(m_lead["metadata"].get("nested_swarm"))
            finally:
                for t in (h_lead._stdout_thread, h_lead._stderr_thread):
                    if t is not None and t.is_alive():
                        t.join(timeout=2.0)
                driver.close()

            # 3) In-process security & bounds regression checks on subswarm_watcher (zero extra subprocesses!)
            watcher_src = load_subswarm_watcher_script()
            from harness.fleet.assets import subswarm_watcher as sw_mod
            self.assertIsNone(sw_mod._parse_activity_url("http://192.168.1.9:40912/api/board"))
            self.assertIsNone(sw_mod._parse_activity_url("https://127.0.0.1:40912/api/board"))
            self.assertEqual(sw_mod._parse_activity_url("http://127.0.0.1:40912/api/board"), ("127.0.0.1", 40912, "/api/board/activity"))
            self.assertEqual(sw_mod._parse_activity_url("http://[::1]:40912/api/board"), ("::1", 40912, "/api/board/activity"))

            sec_root = root / "sec_app-cli"
            sec_brain = sec_root / "brain"
            outside = root / "outside_secret"
            outside.mkdir(parents=True, exist_ok=True)
            ext_members = outside / "members.json"
            ext_members.write_text(json.dumps({"title": "LEAKED", "members": {"x": {"role": "worker"}}}), encoding="utf-8")
            ext_board = outside / "board.jsonl"
            ext_board.write_text(json.dumps({"seq": 9, "agent": "x", "text": "LEAKED"}) + "\n", encoding="utf-8")
            # Symlinked cid dir, .system_generated, swarm dir, and files inside swarm dir MUST all be rejected
            ext_cid = outside / "real_cid"
            (ext_cid / ".system_generated" / "swarm").mkdir(parents=True, exist_ok=True)
            (ext_cid / ".system_generated" / "swarm" / "members.json").write_text(ext_members.read_text(encoding="utf-8"), encoding="utf-8")
            from tests.helpers.fs import symlink_or_skip

            sec_brain.mkdir(parents=True, exist_ok=True)
            symlink_or_skip(self, sec_brain / "sym-cid", ext_cid)
            (sec_brain / "sym-sys").mkdir()
            symlink_or_skip(self, sec_brain / "sym-sys" / ".system_generated", ext_cid / ".system_generated")
            (sec_brain / "sym-sw" / ".system_generated").mkdir(parents=True)
            symlink_or_skip(self, sec_brain / "sym-sw" / ".system_generated" / "swarm", ext_cid / ".system_generated" / "swarm")
            sym_files_sd = sec_brain / "sym-files" / ".system_generated" / "swarm"
            sym_files_sd.mkdir(parents=True)
            symlink_or_skip(self, sym_files_sd / "members.json", ext_members)
            symlink_or_skip(self, sym_files_sd / "board.jsonl", ext_board)
            for bad_cid in ("sym-cid", "sym-sys", "sym-sw", "sym-files"):
                self.assertIsNone(sw_mod._find_latest_swarm([sec_root], bad_cid, 0))
            self.assertIsNone(sw_mod._find_latest_swarm([sec_root], "", 0))
            self.assertIsNone(sw_mod._read_json(sym_files_sd / "members.json"))
            self.assertEqual(sw_mod._read_board(sym_files_sd / "board.jsonl")[0], 0)
            # Oversized JSON (> MAX_JSON_BYTES) rejected; > MAX_WORKERS capped at 64; oversized board.jsonl bounded-tailed
            cap_sd = sec_brain / "cap-test" / ".system_generated" / "swarm"
            cap_sd.mkdir(parents=True)
            (cap_sd / "plan.json").write_text('{"big":"' + ("x" * (sw_mod.MAX_JSON_BYTES + 128)) + '"}', encoding="utf-8")
            self.assertIsNone(sw_mod._read_json(cap_sd / "plan.json"))
            (cap_sd / "members.json").write_text(json.dumps({"title": "Cap", "members": {f"w-{i:03d}": {"role": "worker", "phase": "RUNNING"} for i in range(80)}}), encoding="utf-8")
            pad_line = json.dumps({"seq": 1, "agent": "w-001", "text": "z" * 32768}) + "\n"
            (cap_sd / "board.jsonl").write_text(
                (pad_line * 18) + json.dumps({"seq": 560, "agent": "w-001", "text": "tail-marker"}) + "\n",
                encoding="utf-8",
            )
            cap_rollup = sw_mod._build_rollup(cap_sd, "cap-test", "cli", time.time_ns())
            self.assertEqual(len(cap_rollup["workers"]), sw_mod.MAX_WORKERS)
            self.assertEqual(cap_rollup["head"], 560)
            self.assertIsNone(cap_rollup["plan"])
            self.assertEqual(cap_rollup["recent_messages"][-1]["text"], "tail-marker")

            # 4) Combined real end-to-end subprocess: _REMOTE_STDIN_ENV_EXEC picks fake_bin/agy (beats poison ~/.local/bin/agy),
            #    spawns subswarm_watcher child pushing live rollups + live board.jsonl append to FleetBoardServer,
            #    and watcher exits automatically when parent agy exits!
            swarm_dir = fake_home / ".gemini" / "antigravity-cli" / "brain" / "cid-sub-99" / ".system_generated" / "swarm"
            swarm_dir.mkdir(parents=True, exist_ok=True)
            (swarm_dir / "swarm.json").write_text(json.dumps({"swarm_id": "cid-sub-99", "created_at": "2026-12-26T00:00:00Z"}), encoding="utf-8")
            (swarm_dir / "members.json").write_text(json.dumps({
                "title": "Backend Sub-Swarm",
                "members": {
                    "sub-a": {"role": "worker", "phase": "RUNNING", "wake_mode": "working", "steps": 3, "model": "gemini-4-neon"},
                    "sub-b": {"role": "verifier", "phase": "RUNNING", "wake_mode": "mentions", "steps": 1},
                },
            }), encoding="utf-8")
            (swarm_dir / "plan.json").write_text(json.dumps({"goal": {"title": "Backend Sub-Swarm"}, "tasks": {"sub-a": "Build API"}}), encoding="utf-8")
            (swarm_dir / "board.jsonl").write_text(
                json.dumps({"seq": 1, "agent": "sub-a", "text": "@sub-b ready\nScreenshot: /tmp/frame1.png | api green", "time": "2026-12-26T00:01:00Z"}) + "\n",
                encoding="utf-8",
            )
            pid_file = root / "watcher_child.pid"
            marker = "from __future__ import annotations\n"
            spy_watcher = watcher_src.replace(
                marker,
                marker + f"import os as _os, pathlib as _pl; _pl.Path({str(pid_file)!r}).write_text(str(_os.getpid()), encoding='utf-8')\n",
                1,
            )

            with FleetBoardServer(
                board_db=db, broker_file=root / "w_broker.json", token_file=root / "w_tokens.json",
                app_data_roots=[fake_home / ".gemini" / "antigravity-cli"],
            ) as srv:
                tok = srv.register_token("flt_nest")
                boot_watch = build_bootstrap_stdin_payload(
                    fleet_id="flt_nest", worker_name="lead-1", fleet_token=tok,
                    board_url=f"{srv.url}/api/board",
                    extra_env={"AGYIS_FLEET_WATCH_SUBSWARM": "1", "AGYIS_FLEET_WATCH_INTERVAL": "0.01"},
                    watcher_src=spy_watcher,
                )
                parent_env = (
                    {
                        "HOME": str(fake_home),
                        "USERPROFILE": str(fake_home),
                        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                        "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
                        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
                    }
                    if os.name == "nt"
                    else {"HOME": str(fake_home), "PATH": f"{fake_bin}{os.pathsep}/usr/bin{os.pathsep}/bin"}
                )
                parent_proc = subprocess.Popen(
                    [sys.executable, "-s", "-c", _REMOTE_STDIN_ENV_EXEC, "agy"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    env=parent_env,
                )
                assert parent_proc.stdin is not None and parent_proc.stdout is not None and parent_proc.stderr is not None
                try:
                    parent_proc.stdin.write(boot_watch)
                    parent_proc.stdin.write(json.dumps({"event": "user", "message": {"content": "/swarm go"}}) + "\n")
                    parent_proc.stdin.flush()
                    echoed = parent_proc.stdout.readline().strip()
                    self.assertEqual(json.loads(echoed)["message"]["content"], "/swarm go")

                    def _fetch_fleet() -> Dict[str, Any]:
                        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=2.0)
                        try:
                            conn.request("GET", "/api/fleet?fleet_id=flt_nest")
                            return json.loads(conn.getresponse().read().decode("utf-8"))
                        finally:
                            conn.close()

                    poll_ev = threading.Event()
                    deadline = time.monotonic() + 5.0
                    sub_snap: Optional[Dict[str, Any]] = None
                    full_snap: Dict[str, Any] = {}
                    while time.monotonic() < deadline:
                        full_snap = _fetch_fleet()
                        mem = next((m for m in full_snap.get("members", []) if m.get("name") == "lead-1"), {})
                        if isinstance(mem.get("sub_swarm"), dict):
                            sub_snap = mem["sub_swarm"]
                            break
                        poll_ev.wait(0.01)
                    assert sub_snap is not None, "subswarm_watcher did not push sub_swarm to /api/fleet"
                    self.assertEqual(sub_snap["swarm_id"], "cid-sub-99")
                    self.assertEqual(sub_snap["surface"], "cli")
                    self.assertEqual(sub_snap["title"], "Backend Sub-Swarm")
                    self.assertEqual(sub_snap["head"], 1)
                    self.assertEqual(sub_snap["active_count"], 2)
                    self.assertEqual(sub_snap["total_count"], 2)
                    self.assertNotIn("workers", sub_snap)
                    top_sub = next((s for s in full_snap.get("sub_swarms", []) if s.get("swarm_id") == "cid-sub-99"), None)
                    assert top_sub is not None
                    self.assertEqual(len(top_sub["workers"]), 2)
                    self.assertEqual(top_sub["recent_edges"][0]["to"], "sub-b")
                    self.assertEqual(top_sub["screenshots"][0]["path"], "/tmp/frame1.png")

                    with open(swarm_dir / "board.jsonl", "a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"seq": 2, "agent": "sub-b", "text": "@sub-a [done] verified", "time": "2026-12-26T00:02:00Z"}) + "\n")
                    deadline2 = time.monotonic() + 5.0
                    updated_head = 1
                    while time.monotonic() < deadline2:
                        snap2 = _fetch_fleet()
                        mem2 = next((m for m in snap2.get("members", []) if m.get("name") == "lead-1"), {})
                        updated_head = int((mem2.get("sub_swarm") or {}).get("head") or 0)
                        if updated_head >= 2:
                            break
                        poll_ev.wait(0.01)
                    self.assertEqual(updated_head, 2)
                finally:
                    parent_proc.stdin.close()
                    parent_proc.stdout.close()
                    parent_proc.stderr.close()
                    self.assertEqual(parent_proc.wait(timeout=2.0), 0)

                self.assertTrue(pid_file.is_file())
                w_pid = int(pid_file.read_text(encoding="utf-8").strip())
                from harness.utils.proc import is_pid_alive

                gone_deadline = time.monotonic() + 5.0
                child_gone = False
                while time.monotonic() < gone_deadline:
                    if not is_pid_alive(w_pid):
                        child_gone = True
                        break
                    poll_ev.wait(0.01)
                self.assertTrue(child_gone, f"subswarm_watcher pid={w_pid} outlived its parent agy process")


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

            with patch("harness.fleet.board_wakeups.steer_conversation", side_effect=_fake_steer):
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
