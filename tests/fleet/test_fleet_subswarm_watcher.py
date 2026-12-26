#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for live mid-turn token/activity streaming, multi-pod isolation, and monotonic activity guards."""

from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from harness.fleet.assets import subswarm_watcher as sw_mod
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import (
    FleetBoardDriver,
    WorkerHandle,
    _REMOTE_STDIN_ENV_EXEC,
    apply_stream_event,
    build_bootstrap_stdin_payload,
    load_subswarm_watcher_script,
    parse_stream_json_event,
)
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.manifest import FleetNode
from harness.remote.runner import RemoteRunner


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    val = int(n)
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_field_varint(fn: int, val: int) -> bytes:
    return _pb_varint((fn << 3) | 0) + _pb_varint(val)


def _pb_field_bytes(fn: int, raw: bytes) -> bytes:
    return _pb_varint((fn << 3) | 2) + _pb_varint(len(raw)) + raw


def _make_gen_metadata_blob(inp: int, out: int, cache_read: int = 0, model: str = "gemini-4-neon") -> bytes:
    usage = _pb_field_varint(1, 1532) + _pb_field_varint(2, inp) + _pb_field_varint(3, out)
    if cache_read:
        usage += _pb_field_varint(5, cache_read)
    inner = _pb_field_bytes(4, usage)
    if model:
        inner += _pb_field_bytes(19, model.encode("utf-8"))
    return _pb_field_bytes(1, inner)


def _make_tool_step_meta(tool_name: str, secret_args: str = '{"CommandLine":"SECRET_SHOULD_NEVER_LEAK"}') -> bytes:
    tool_call = _pb_field_bytes(1, b"call_123") + _pb_field_bytes(2, tool_name.encode("utf-8")) + _pb_field_bytes(3, secret_args.encode("utf-8"))
    return _pb_field_bytes(4, tool_call)


def _make_traj_meta_blob(workspace_path: Path, cid: str) -> bytes:
    uri = f"file://{workspace_path}".encode("utf-8")
    ws_msg = _pb_field_bytes(1, uri) + _pb_field_bytes(2, uri)
    return _pb_field_bytes(1, ws_msg) + _pb_field_bytes(6, cid.encode("utf-8")) + _pb_field_bytes(7, uri)


def _create_conv_db(
    db_path: Path, *, cid: str, workspace: Path, generations: list[tuple[int, int, int, str]],
    steps: list[tuple[int, int, bytes]], wal_keep_open: bool = False,
) -> sqlite3.Connection | None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE trajectory_meta (trajectory_id TEXT PRIMARY KEY, cascade_id TEXT, trajectory_type INTEGER, source INTEGER)")
    conn.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
    conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB, size INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER NOT NULL DEFAULT 0, status INTEGER NOT NULL DEFAULT 0, metadata BLOB)")
    with conn:
        conn.execute("INSERT INTO trajectory_meta VALUES (?, ?, 4, 17)", (f"traj-{cid}", cid))
        conn.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (_make_traj_meta_blob(workspace, cid),))
        for idx, (inp, out, cache_r, model) in enumerate(generations):
            conn.execute("INSERT INTO gen_metadata VALUES (?, ?, 0)", (idx, _make_gen_metadata_blob(inp, out, cache_r, model)))
        for idx, (stype, status, meta) in enumerate(steps):
            conn.execute("INSERT INTO steps VALUES (?, ?, ?, ?)", (idx, stype, status, meta))
    if wal_keep_open:
        return conn
    conn.close()
    return None


def _http_req(port: int, method: str, path: str, *, headers: dict[str, str] | None = None, body: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        hdrs = dict(headers or {})
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.update({"Content-Type": "application/json", "Content-Length": str(len(raw))})
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


class _FakePipeProc:
    def __init__(self, argv: list[str]) -> None:
        self.argv = list(argv)
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self._rc = 0

    def wait(self, timeout: float | None = None) -> int:
        self._rc = 0
        return 0


class TestLiveMidTurnTokenStreaming(unittest.TestCase):
    """Verify parse_stream_json_event, multi-pod DB isolation, monotonic /api/board/activity, and live watcher push."""

    def test_parse_stream_json_event_nested_usage_rich_activity_and_monotonic_apply(self) -> None:
        # 1) usageMetadata.totalTokenCount + tool_call.name on step_update
        ev1 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "status": "running",
            "tool_call": {"name": "edit_file"},
            "usageMetadata": {"totalTokenCount": 4200, "promptTokenCount": 3500, "cachedContentTokenCount": 2000, "candidatesTokenCount": 700},
            "step": {"index": 12, "model": "gemini-4-neon"},
        }))
        assert ev1 is not None
        self.assertEqual(ev1["kind"], "step_update")
        self.assertEqual(ev1["tokens_used"], 4200)
        self.assertEqual(ev1["steps"], 12)
        self.assertEqual(ev1["model"], "gemini-4-neon")
        self.assertEqual(ev1["activity"], "tool: edit_file")
        self.assertTrue(ev1["activity_explicit"])

        # 2) step.usage with cache_read_input_tokens + step.tool_name
        ev2 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "step": {
                "tool_name": "run_command",
                "usage": {"input_tokens": 1000, "cache_read_input_tokens": 500, "output_tokens": 250},
            },
        }))
        assert ev2 is not None
        self.assertEqual(ev2["tokens_used"], 1750)
        self.assertEqual(ev2["activity"], "tool: run_command")
        self.assertTrue(ev2["activity_explicit"])

        # 3) token_usage + step.type fallback
        ev3 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "token_usage": {"prompt_tokens": 800, "completion_tokens": 120},
            "step": {"type": "thinking"},
        }))
        assert ev3 is not None
        self.assertEqual(ev3["tokens_used"], 920)
        self.assertEqual(ev3["activity"], "thinking")
        self.assertTrue(ev3["activity_explicit"])

        # 4) Gemini usageMetadata without totalTokenCount does not double-count cachedContentTokenCount
        ev4 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "usageMetadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "candidatesTokenCount": 200},
        }))
        assert ev4 is not None
        self.assertEqual(ev4["tokens_used"], 1200)
        self.assertEqual(ev4["activity"], "working")
        self.assertFalse(ev4["activity_explicit"])

        # 5) apply_stream_event keeps monotonic tokens/steps & preserves richer watcher activity on bare step_update
        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            db.create_fleet("Mono Stream", fleet_id="flt_ms")
            db.upsert_member("flt_ms", "pod-a", node_alias="desktop", state="working", steps=25, tokens_used=50000, activity="tool: run_command")
            handle = WorkerHandle(fleet_id="flt_ms", worker_name="pod-a", node_alias="desktop", state="working")

            # Bare step_update must NOT clobber "tool: run_command" with "working" or drop tokens from 50000 to 1200
            apply_stream_event(db, "flt_ms", "pod-a", json.dumps({"event": "step_update", "usage": {"total_tokens": 1200}}), handle=handle)
            m = db.get_member("flt_ms", "pod-a")
            assert m is not None
            self.assertEqual(m["activity"], "tool: run_command")
            self.assertEqual(m["tokens_used"], 50000)
            self.assertEqual(m["steps"], 25)

            # Higher token count advances cleanly, and terminal result updates activity & waiting state
            apply_stream_event(db, "flt_ms", "pod-a", json.dumps({"event": "result", "result": {"response": "All tests green", "usage": {"total_tokens": 64000}}}), handle=handle)
            m2 = db.get_member("flt_ms", "pod-a")
            assert m2 is not None
            self.assertEqual(m2["state"], "waiting")
            self.assertEqual(m2["tokens_used"], 64000)
            self.assertEqual(m2["activity"], "All tests green")

    def test_spawn_headless_stream_worker_enables_watcher_for_all_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("All Watch", fleet_id="flt_aw", repo_root=str(root))
            db.upsert_member("flt_aw", "pod-reg", node_alias="gpu", transport="headless_stream")
            db.upsert_member("flt_aw", "pod-lead", node_alias="gpu", role="lead", transport="headless_stream")
            node = FleetNode(alias="gpu", ssh_host="dev@gpu.test", role="worker")
            launched: list[_FakePipeProc] = []
            driver = FleetBoardDriver(
                db, anchor_port=40912, token_file=root / "tokens.json",
                popen_factory=lambda a, **_kw: (launched.append(p := _FakePipeProc(a)) or p),
                ssh_runner=RemoteRunner(socket_dir=root / "ssh"),
            )

            # Regular worker gets AGYIS_FLEET_WATCH_TOKENS=1 + workspace + watcher_src (not WATCH_SUBSWARM)
            driver.spawn_headless_stream_worker("flt_aw", "pod-reg", node, brief="Implement feature", workspace_path="/srv/wt-reg")
            reg_boot = json.loads(launched[0].stdin.getvalue().splitlines()[0])
            self.assertEqual(reg_boot["env"]["AGYIS_FLEET_WATCH_TOKENS"], "1")
            self.assertEqual(reg_boot["env"]["AGYIS_FLEET_WORKSPACE"], "/srv/wt-reg")
            self.assertNotIn("AGYIS_FLEET_WATCH_SUBSWARM", reg_boot["env"])
            self.assertTrue(reg_boot.get("watcher_src"))
            self.assertNotIn(reg_boot["env"]["AGYIS_FLEET_TOKEN"], reg_boot["watcher_src"])

            # Nested lead gets BOTH AGYIS_FLEET_WATCH_TOKENS=1 and AGYIS_FLEET_WATCH_SUBSWARM=1
            driver.spawn_headless_stream_worker("flt_aw", "pod-lead", node, brief="Lead sub-swarm", workspace_path="/srv/wt-lead", nested_swarm=True, role="lead")
            lead_boot = json.loads(launched[1].stdin.getvalue().splitlines()[0])
            self.assertEqual(lead_boot["env"]["AGYIS_FLEET_WATCH_TOKENS"], "1")
            self.assertEqual(lead_boot["env"]["AGYIS_FLEET_WATCH_SUBSWARM"], "1")
            self.assertTrue(lead_boot.get("watcher_src"))

    def test_conv_watcher_multi_pod_isolation_wal_incremental_and_pii_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli_root = root / "antigravity-cli"
            conv_dir = cli_root / "conversations"
            wt_a = root / "wt-pod-desktop-a"
            wt_b = root / "wt-pod-desktop-imani"
            wt_c = root / "wt-pod-idle"
            shared_ws = root / "shared-inherit-repo"
            for d in (wt_a, wt_b, wt_c, shared_ws):
                d.mkdir(parents=True, exist_ok=True)

            # Create TWO concurrent pods' WAL DBs in the SAME conversations/ dir (like desktop!)
            conn_a = _create_conv_db(
                conv_dir / "cid-pod-a.db", cid="cid-pod-a", workspace=wt_a,
                generations=[(30000, 1200, 0, "gemini-4-neon"), (25000, 800, 30000, "gemini-4-neon")],
                steps=[
                    (14, 3, b""),
                    (132, 3, _make_tool_step_meta("write_file", '{"Content":"TOP_SECRET_CREDENTIAL"}')),
                    (101, 3, b""),  # checkpoint should peek back to real tool step!
                ],
                wal_keep_open=True,
            )
            conn_b = _create_conv_db(
                conv_dir / "cid-pod-b.db", cid="cid-pod-b", workspace=wt_b,
                generations=[(10000, 500, 0, "gemini-4-carbon")],
                steps=[(14, 3, b""), (132, 2, _make_tool_step_meta("run_command", '{"CommandLine":"API_KEY=xyz"}'))],
                wal_keep_open=True,
            )
            assert conn_a is not None and conn_b is not None
            try:
                min_mt = time.time_ns() - sw_mod.FRESH_GRACE_NS
                w_a = sw_mod._ConvWatcher([cli_root], sw_mod._ConvWatcher.norm_ws(str(wt_a)), min_mt)
                w_b = sw_mod._ConvWatcher([cli_root], sw_mod._ConvWatcher.norm_ws(str(wt_b)), min_mt)
                w_c = sw_mod._ConvWatcher([cli_root], sw_mod._ConvWatcher.norm_ws(str(wt_c)), min_mt)

                # Each worktree pod resolves ONLY its own DB (zero cross-contamination!)
                found_a = w_a.find_db("")
                found_b = w_b.find_db("")
                found_c = w_c.find_db("")
                assert found_a is not None and found_b is not None
                self.assertEqual(found_a[1], "cid-pod-a")
                self.assertEqual(found_b[1], "cid-pod-b")
                self.assertIsNone(found_c)

                # Token math = sum(input + output), excluding cache_read! Zero PII in activity!
                tel_a = w_a.poll(*found_a)
                self.assertEqual(tel_a, (30000 + 1200 + 25000 + 800, 3, "tool: write_file", "gemini-4-neon"))
                self.assertNotIn("SECRET", str(tel_a))
                # Unchanged DB sig -> zero-cost noop
                self.assertIsNone(w_a.poll(*found_a))

                tel_b = w_b.poll(*found_b)
                self.assertEqual(tel_b, (10500, 2, "tool: run_command", "gemini-4-carbon"))
                self.assertNotIn("API_KEY", str(tel_b))

                # Live uncheckpointed WAL append immediately visible to ?mode=ro incremental poll!
                with conn_a:
                    conn_a.execute("INSERT INTO gen_metadata VALUES (2, ?, 0)", (_make_gen_metadata_blob(4000, 300, 55000, "gemini-4-neon"),))
                    conn_a.execute("INSERT INTO steps VALUES (3, 15, 3, ?)", (b"",))
                found_a2 = w_a.find_db("cid-pod-a")
                assert found_a2 is not None
                tel_a2 = w_a.poll(*found_a2)
                self.assertEqual(tel_a2, (57000 + 4300, 4, "thinking", "gemini-4-neon"))

                # Same-workspace ws:inherit ambiguity check: 2 DBs in same dir MUST refuse to guess without pinned_cid!
                _create_conv_db(conv_dir / "cid-inh-1.db", cid="cid-inh-1", workspace=shared_ws, generations=[(500, 50, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                _create_conv_db(conv_dir / "cid-inh-2.db", cid="cid-inh-2", workspace=shared_ws, generations=[(900, 90, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                w_inh = sw_mod._ConvWatcher([cli_root], sw_mod._ConvWatcher.norm_ws(str(shared_ws)), min_mt)
                self.assertIsNone(w_inh.find_db(""))
                f_inh1 = w_inh.find_db("cid-inh-1")
                assert f_inh1 is not None
                self.assertEqual(w_inh.poll(*f_inh1), (550, 1, "processing prompt", "gemini-4-neon"))

                # Symlinked .db file rejected cleanly
                outside_db = root / "outside.db"
                _create_conv_db(outside_db, cid="cid-sym", workspace=wt_c, generations=[(9999, 1, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                (conv_dir / "cid-sym.db").symlink_to(outside_db)
                self.assertIsNone(w_c.find_db("cid-sym"))
                self.assertIsNone(w_c.find_db(""))

                # Corrupt protobuf blobs fail-open cleanly
                self.assertEqual(sw_mod._ConvWatcher.decode_gen_usage(b"\xff\xff\xff\xff\xff"), (0, ""))
                self.assertEqual(sw_mod._ConvWatcher.decode_step_tool(b"\x22\xff\x01"), "")
            finally:
                conn_a.close()
                conn_b.close()

    def test_api_board_activity_monotonic_terminal_guard_and_get_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Activity Guard", fleet_id="flt_ag", repo_root=str(root))
            db.upsert_member("flt_ag", "pod-1", node_alias="desktop", state="working", conversation_id="cid-pod-1", workspace_path="/wt/pod-1", steps=10, tokens_used=12000, activity="working")
            db.upsert_member("flt_ag", "pod-wait", node_alias="desktop", state="waiting", conversation_id="cid-wait", steps=40, tokens_used=50000, activity="Implemented Atlas & Yagorath")
            db.upsert_member("flt_ag", "pod-dead", node_alias="desktop", state="killed", steps=5, tokens_used=2000, activity="killed by operator")

            with FleetBoardServer(board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_secret") as srv:
                tok = srv.register_token("flt_ag")

                # GET /api/board/activity requires Bearer auth (401 without auth or UI-only token)
                st_401, _ = _http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-1")
                self.assertEqual(st_401, 401)
                st_ui, _ = _http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-1", headers={"X-Sidecar-Token": "ui_secret"})
                self.assertEqual(st_ui, 401)

                st_get, data_get = _http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-1", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(st_get, 200)
                self.assertEqual(data_get["conversation_id"], "cid-pod-1")
                self.assertEqual(data_get["workspace_path"], "/wt/pod-1")
                self.assertEqual(data_get["tokens_used"], 12000)

                # Monotonic POST: lower tokens_used & steps NEVER decrease DB counters
                st_m1, d_m1 = _http_req(
                    srv.port, "POST", "/api/board/activity",
                    headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": 4000, "steps": 3, "activity": "tool: read_file", "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_m1, 200)
                self.assertEqual(d_m1["member"]["tokens_used"], 12000)
                self.assertEqual(d_m1["member"]["steps"], 10)
                self.assertEqual(d_m1["member"]["activity"], "tool: read_file")

                # Watcher POST with generic "working" does NOT clobber richer "tool: read_file"
                st_m2, d_m2 = _http_req(
                    srv.port, "POST", "/api/board/activity",
                    headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": 25000, "steps": 18, "activity": "working", "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_m2, 200)
                self.assertEqual(d_m2["member"]["tokens_used"], 25000)
                self.assertEqual(d_m2["member"]["steps"], 18)
                self.assertEqual(d_m2["member"]["activity"], "tool: read_file")

                # Terminal/idle protection: watcher POST on waiting member keeps state="waiting" & rich summary while updating monotonic tokens
                st_w, d_w = _http_req(
                    srv.port, "POST", "/api/board/activity",
                    headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-wait", "state": "working", "activity": "tool: run_command", "tokens_used": 62000, "steps": 45, "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_w, 200)
                self.assertEqual(d_w["member"]["state"], "waiting")
                self.assertEqual(d_w["member"]["activity"], "Implemented Atlas & Yagorath")
                self.assertEqual(d_w["member"]["tokens_used"], 62000)
                self.assertEqual(d_w["member"]["steps"], 45)

                # Killed member NEVER resurrected via /api/board/activity
                st_k, d_k = _http_req(
                    srv.port, "POST", "/api/board/activity",
                    headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-dead", "state": "working", "activity": "zombie", "tokens_used": 100},
                )
                self.assertEqual(st_k, 200)
                self.assertEqual(d_k["member"]["state"], "killed")
                self.assertEqual(d_k["member"]["activity"], "killed by operator")
                self.assertEqual(d_k["member"]["tokens_used"], 2000)

    def test_end_to_end_live_watcher_subprocess_two_concurrent_pods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            cli_root = fake_home / ".gemini" / "antigravity-cli"
            conv_dir = cli_root / "conversations"
            wt_a, wt_b = root / "wt-a", root / "wt-b"
            fake_bin = root / "bin"
            for d in (wt_a, wt_b, fake_bin):
                d.mkdir(parents=True, exist_ok=True)
            fake_agy = fake_bin / "agy"
            fake_agy.write_text("#!/bin/sh\nIFS= read -r _eof || true\n", encoding="utf-8")
            fake_agy.chmod(fake_agy.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

            # Unrelated coordinator swarm on same host MUST NOT attach to non-nested workers!
            unrel_sw = fake_home / ".gemini" / "antigravity" / "brain" / "cid-other-coord" / ".system_generated" / "swarm"
            unrel_sw.mkdir(parents=True, exist_ok=True)
            (unrel_sw / "swarm.json").write_text(json.dumps({"swarm_id": "cid-other-coord"}), encoding="utf-8")
            (unrel_sw / "members.json").write_text(json.dumps({"title": "Unrelated Swarm", "members": {"x": {"role": "worker"}}}), encoding="utf-8")

            conn_a = _create_conv_db(
                conv_dir / "cid-e2e-a.db", cid="cid-e2e-a", workspace=wt_a,
                generations=[(40000, 1500, 0, "gemini-4-neon")],
                steps=[(14, 3, b""), (132, 2, _make_tool_step_meta("run_command"))],
                wal_keep_open=True,
            )
            conn_b = _create_conv_db(
                conv_dir / "cid-e2e-b.db", cid="cid-e2e-b", workspace=wt_b,
                generations=[(12000, 300, 0, "gemini-4-carbon")],
                steps=[(14, 3, b""), (132, 2, _make_tool_step_meta("edit_file"))],
                wal_keep_open=True,
            )
            assert conn_a is not None and conn_b is not None

            db = FleetBoardDB(root / "board.db")
            db.create_fleet("E2E Live Tokens", fleet_id="flt_e2e", repo_root=str(root))
            # pod-a has conversation_id pre-populated (tests Tier 1 GET /api/board/activity lookup!)
            db.upsert_member("flt_e2e", "pod-a", node_alias="desktop", state="working", conversation_id="cid-e2e-a", workspace_path=str(wt_a))
            # pod-b starts with conversation_id="" (tests Tier 2 workspace-isolated discovery!)
            db.upsert_member("flt_e2e", "pod-b", node_alias="desktop", state="working", conversation_id="", workspace_path=str(wt_b))

            watcher_src = load_subswarm_watcher_script()
            procs: list[subprocess.Popen[str]] = []
            try:
                with FleetBoardServer(board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", app_data_roots=[cli_root]) as srv:
                    tok = srv.register_token("flt_e2e")
                    for w_name, ws in (("pod-a", wt_a), ("pod-b", wt_b)):
                        boot = build_bootstrap_stdin_payload(
                            fleet_id="flt_e2e", worker_name=w_name, fleet_token=tok,
                            board_url=f"{srv.url}/api/board",
                            extra_env={"AGYIS_FLEET_WATCH_TOKENS": "1", "AGYIS_FLEET_WORKSPACE": str(ws), "AGYIS_FLEET_WATCH_INTERVAL": "0.02"},
                            watcher_src=watcher_src,
                        )
                        p = subprocess.Popen(
                            [sys.executable, "-s", "-c", _REMOTE_STDIN_ENV_EXEC, "agy"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(ws),
                            env={"HOME": str(fake_home), "PATH": f"{fake_bin}{os.pathsep}/usr/bin{os.pathsep}/bin"},
                        )
                        assert p.stdin is not None
                        p.stdin.write(boot)
                        p.stdin.flush()
                        procs.append(p)

                    deadline = time.monotonic() + 3.0
                    ma = mb = None
                    while time.monotonic() < deadline:
                        ma = db.get_member("flt_e2e", "pod-a")
                        mb = db.get_member("flt_e2e", "pod-b")
                        if ma and mb and ma["tokens_used"] == 41500 and mb["tokens_used"] == 12300:
                            break
                        time.sleep(0.02)
                    assert ma is not None and mb is not None
                    self.assertEqual(ma["tokens_used"], 41500)
                    self.assertEqual(ma["activity"], "tool: run_command")
                    self.assertEqual(ma["model"], "gemini-4-neon")
                    self.assertNotIn("sub_swarm", ma["metadata"])

                    self.assertEqual(mb["tokens_used"], 12300)
                    self.assertEqual(mb["activity"], "tool: edit_file")
                    self.assertEqual(mb["model"], "gemini-4-carbon")
                    self.assertEqual(mb["conversation_id"], "cid-e2e-b")
                    self.assertNotIn("sub_swarm", mb["metadata"])

                    # Append mid-turn WAL generation to pod-a ONLY -> pod-a advances, pod-b stays isolated at 12300!
                    with conn_a:
                        conn_a.execute("INSERT INTO gen_metadata VALUES (1, ?, 0)", (_make_gen_metadata_blob(8000, 500, 40000, "gemini-4-neon"),))
                        conn_a.execute("INSERT INTO steps VALUES (2, 132, 2, ?)", (_make_tool_step_meta("write_file"),))
                    deadline2 = time.monotonic() + 3.0
                    while time.monotonic() < deadline2:
                        ma = db.get_member("flt_e2e", "pod-a")
                        if ma and ma["tokens_used"] == 50000 and ma["activity"] == "tool: write_file":
                            break
                        time.sleep(0.02)
                    mb_after = db.get_member("flt_e2e", "pod-b")
                    assert ma is not None and mb_after is not None
                    self.assertEqual(ma["tokens_used"], 50000)
                    self.assertEqual(ma["activity"], "tool: write_file")
                    self.assertEqual(mb_after["tokens_used"], 12300)
                    self.assertEqual(mb_after["activity"], "tool: edit_file")
            finally:
                for p in procs:
                    if p.stdin:
                        p.stdin.close()
                    if p.stdout:
                        p.stdout.close()
                    if p.stderr:
                        p.stderr.close()
                    p.wait(timeout=2.0)
                conn_a.close()
                conn_b.close()


if __name__ == "__main__":
    unittest.main()
