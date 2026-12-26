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
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main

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
    generate_fleet_token,
    ingest_cloud_4b_status,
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

            # Verify remote PATH export precedes cd/exec, tilde ~/ expands via "$HOME"/..., and stdin bootstrapper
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
                self.assertEqual(driver2.get_or_create_token("flt_brk"), tok)
                driver.stop_worker("flt_brk", "gpu-w1")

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
            assert h_eof._stdout_thread is not None and h_eof._stderr_thread is not None
            h_eof._stdout_thread.join(timeout=2.0)
            h_eof._stderr_thread.join(timeout=2.0)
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
            sup_broker = root / "sup_broker.json"
            sup_tokens = root / "sup_tokens.json"

            buf = io.StringIO()
            with patch.dict(
                os.environ,
                {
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
            deadline = time.monotonic() + 3.0
            mem_t1: Dict[str, Any] = {}
            while time.monotonic() < deadline:
                mem_t1 = db.get_member("flt_sup", "w-detached") or {}
                if mem_t1.get("state") == "waiting" and mem_t1.get("tokens_used") == 500:
                    break
                time.sleep(0.02)
            self.assertEqual(mem_t1.get("tokens_used"), 500)
            self.assertEqual(mem_t1.get("activity"), "turn 1 ok")
            db.post_message("flt_sup", "coordinator", "@w-detached follow-up-turn-2")

            mem_det: Dict[str, Any] = {}
            sup_gone = False
            while time.monotonic() < deadline:
                mem_det = db.get_member("flt_sup", "w-detached") or {}
                try:
                    os.kill(sup_pid, 0)
                    sup_gone = False
                except OSError:
                    sup_gone = True
                if mem_det.get("state") == "waiting" and mem_det.get("tokens_used") == 777 and not sup_broker.exists() and sup_gone:
                    break
                time.sleep(0.02)
            self.assertTrue(sup_gone)
            self.assertEqual(mem_det.get("state"), "waiting")
            self.assertEqual(mem_det.get("steps"), 1)
            self.assertEqual(mem_det.get("tokens_used"), 777)
            self.assertEqual(mem_det.get("activity"), "turn 2 ok")
            self.assertEqual(mem_det.get("conversation_id"), "cid-cli-sup")
            self.assertFalse(sup_broker.exists())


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
