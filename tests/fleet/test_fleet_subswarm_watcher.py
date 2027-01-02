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
import threading
import time
import unittest
from unittest import mock

import pytest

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
from harness.fleet.board_stream import MAX_INT64_SAFE, prepare_activity_update
from harness.fleet.manifest import FleetNode
from harness.remote.runner import RemoteRunner
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.integration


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


def _make_gen_metadata_blob(
    inp: int, out: int, cache_read: int = 0, model: str = "gemini-4-neon", *, include_neg1_field9: bool = False,
) -> bytes:
    usage = _pb_field_varint(1, 1532) + _pb_field_varint(2, inp) + _pb_field_varint(3, out)
    if cache_read:
        usage += _pb_field_varint(5, cache_read)
    inner = _pb_field_bytes(4, usage)
    if include_neg1_field9:
        inner = _pb_field_bytes(9, _pb_field_varint(2, (1 << 64) - 1)) + inner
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

        ev3 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "token_usage": {"prompt_tokens": 800, "completion_tokens": 120},
            "step": {"type": "thinking"},
        }))
        assert ev3 is not None
        self.assertEqual(ev3["tokens_used"], 920)
        self.assertEqual(ev3["activity"], "thinking")
        self.assertTrue(ev3["activity_explicit"])

        ev4 = parse_stream_json_event(json.dumps({
            "event": "step_update",
            "usageMetadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "candidatesTokenCount": 200},
        }))
        assert ev4 is not None
        self.assertEqual(ev4["tokens_used"], 1200)
        self.assertEqual(ev4["activity"], "working")
        self.assertFalse(ev4["activity_explicit"])

        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            db.create_fleet("Mono Stream", fleet_id="flt_ms")
            db.upsert_member("flt_ms", "pod-a", node_alias="desktop", state="working", steps=25, tokens_used=50000, activity="tool: run_command")
            handle = WorkerHandle(fleet_id="flt_ms", worker_name="pod-a", node_alias="desktop", state="working")

            apply_stream_event(db, "flt_ms", "pod-a", json.dumps({"event": "step_update", "usage": {"total_tokens": 1200}}), handle=handle)
            m = db.get_member("flt_ms", "pod-a")
            assert m is not None
            self.assertEqual(m["activity"], "tool: run_command")
            self.assertEqual(m["tokens_used"], 50000)
            self.assertEqual(m["steps"], 25)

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

            handles: list[WorkerHandle] = []
            try:
                handles.append(
                    driver.spawn_headless_stream_worker("flt_aw", "pod-reg", node, brief="Implement feature", workspace_path="/srv/wt-reg")
                )
                reg_boot = json.loads(launched[0].stdin.getvalue().splitlines()[0])
                self.assertEqual(reg_boot["env"]["AGYIS_FLEET_WATCH_TOKENS"], "1")
                self.assertEqual(reg_boot["env"]["AGYIS_FLEET_WORKSPACE"], "/srv/wt-reg")
                self.assertNotIn("AGYIS_FLEET_WATCH_SUBSWARM", reg_boot["env"])
                self.assertTrue(reg_boot.get("watcher_src"))
                self.assertNotIn(reg_boot["env"]["AGYIS_FLEET_TOKEN"], reg_boot["watcher_src"])

                handles.append(
                    driver.spawn_headless_stream_worker("flt_aw", "pod-lead", node, brief="Lead sub-swarm", workspace_path="/srv/wt-lead", nested_swarm=True, role="lead")
                )
                lead_boot = json.loads(launched[1].stdin.getvalue().splitlines()[0])
                self.assertEqual(lead_boot["env"]["AGYIS_FLEET_WATCH_TOKENS"], "1")
                self.assertEqual(lead_boot["env"]["AGYIS_FLEET_WATCH_SUBSWARM"], "1")
                self.assertTrue(lead_boot.get("watcher_src"))
            finally:
                for h in handles:
                    for t in (h._stdout_thread, h._stderr_thread):
                        if t is not None and t.is_alive():
                            t.join(timeout=2.0)
                driver.close()

    def test_conv_watcher_multi_pod_isolation_wal_retry_and_adversarial_pb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli_root = root / "antigravity-cli"
            desk_root = root / "antigravity"
            conv_dir = cli_root / "conversations"
            wt_a, wt_b, wt_c, shared_ws = root / "wt-pod-a", root / "wt-pod-imani", root / "wt-pod-idle", root / "shared-repo"
            for d in (wt_a, wt_b, wt_c, shared_ws):
                d.mkdir(parents=True, exist_ok=True)

            # Active Desktop coordinator DB in shared_ws MUST NEVER be picked up by Tier-2 unpinned discovery!
            _create_conv_db(
                desk_root / "conversations" / "cid-coord-desk.db", cid="cid-coord-desk", workspace=shared_ws,
                generations=[(99000, 1000, 0, "gemini-4-neon")], steps=[(14, 3, b"")],
            )
            conn_a = _create_conv_db(
                conv_dir / "cid-pod-a.db", cid="cid-pod-a", workspace=wt_a,
                generations=[(30000, 1200, 0, "gemini-4-neon"), (25000, 800, 30000, "gemini-4-neon")],
                steps=[(14, 3, b""), (132, 3, _make_tool_step_meta("write_file", '{"Content":"TOP_SECRET_CREDENTIAL"}')), (101, 3, b"")],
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
                roots = [cli_root, desk_root]
                w_a = sw_mod._ConvWatcher(roots, sw_mod._ConvWatcher.norm_ws(str(wt_a)), min_mt)
                w_b = sw_mod._ConvWatcher(roots, sw_mod._ConvWatcher.norm_ws(str(wt_b)), min_mt)
                w_c = sw_mod._ConvWatcher(roots, sw_mod._ConvWatcher.norm_ws(str(wt_c)), min_mt)
                w_shared = sw_mod._ConvWatcher(roots, sw_mod._ConvWatcher.norm_ws(str(shared_ws)), min_mt)

                # Tier-2 Desktop fallback activates when CLI has no match, while respecting claimed_cids (e.g. coordinator_cid).
                desk_found = w_shared.find_db("")
                assert desk_found is not None
                self.assertEqual(desk_found[1], "cid-coord-desk")
                self.assertIsNone(w_shared.find_db("", claimed_cids={"cid-coord-desk"}))

                found_a, found_b, found_c = w_a.find_db(""), w_b.find_db(""), w_c.find_db("")
                assert found_a is not None and found_b is not None
                self.assertEqual(found_a[1], "cid-pod-a")
                self.assertEqual(found_b[1], "cid-pod-b")
                self.assertIsNone(found_c)

                # Token math = sum(input + output), excluding cache_read; zero PII; transient POST failure retries cleanly!
                tel_a = w_a.poll(*found_a)
                self.assertEqual(tel_a, (57000, 3, "tool: write_file", "gemini-4-neon"))
                self.assertNotIn("SECRET", str(tel_a))
                # Without mark_sent (simulating transient HTTP failure), next poll MUST retry instead of dropping!
                self.assertEqual(w_a.poll(*found_a), tel_a)
                # After HTTP 2xx mark_sent, unchanged sig returns None (zero SQLite open noop)
                w_a.mark_sent(found_a[1], found_a[2], *tel_a)
                self.assertIsNone(w_a.poll(*found_a))

                tel_b = w_b.poll(*found_b)
                self.assertEqual(tel_b, (10500, 2, "tool: run_command", "gemini-4-carbon"))
                self.assertNotIn("API_KEY", str(tel_b))

                # Live uncheckpointed WAL append immediately visible to ?mode=ro incremental poll!
                with conn_a:
                    conn_a.execute("INSERT INTO gen_metadata VALUES (2, ?, 0)", (_make_gen_metadata_blob(4000, 300, 55000, "gemini-4-neon", include_neg1_field9=True),))
                    conn_a.execute("INSERT INTO steps VALUES (3, 15, 3, ?)", (b"",))
                found_a2 = w_a.find_db("cid-pod-a")
                assert found_a2 is not None
                tel_a2 = w_a.poll(*found_a2)
                self.assertEqual(tel_a2, (61300, 4, "thinking", "gemini-4-neon"))

                # Staggered ws:inherit isolation: CLI roots take precedence over Desktop; claimed sibling DBs are skipped!
                _create_conv_db(conv_dir / "cid-inh-1.db", cid="cid-inh-1", workspace=shared_ws, generations=[(500, 50, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                self.assertIsNone(w_shared.find_db("", claimed_cids={"cid-inh-1", "cid-coord-desk"}))
                # Concurrent ws:inherit multi-worker discovery: selects freshest unclaimed DB rather than permanently returning None!
                _create_conv_db(conv_dir / "cid-inh-2.db", cid="cid-inh-2", workspace=shared_ws, generations=[(900, 90, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                f_inh_fresh = w_shared.find_db("", claimed_cids={"cid-coord-desk"})
                assert f_inh_fresh is not None
                self.assertEqual(f_inh_fresh[1], "cid-inh-2")
                f_inh_sib = w_shared.find_db("", claimed_cids={"cid-coord-desk", "cid-inh-2"})
                assert f_inh_sib is not None
                self.assertEqual(f_inh_sib[1], "cid-inh-1")
                f_inh1 = w_shared.find_db("cid-inh-1")
                assert f_inh1 is not None
                self.assertEqual(w_shared.poll(*f_inh1), (550, 1, "processing prompt", "gemini-4-neon"))

                # Symlinked .db file rejected cleanly
                outside_db = root / "outside.db"
                _create_conv_db(outside_db, cid="cid-sym", workspace=wt_c, generations=[(9999, 1, 0, "gemini-4-neon")], steps=[(14, 3, b"")])
                symlink_or_skip(self, conv_dir / "cid-sym.db", outside_db)
                self.assertIsNone(w_c.find_db("cid-sym"))
                self.assertIsNone(w_c.find_db(""))

                # Adversarial SQLite dynamic-typed non-bytes cells (TEXT/INTEGER) MUST NOT raise TypeError!
                bad_db = conv_dir / "cid-dyn-types.db"
                bconn = sqlite3.connect(str(bad_db))
                bconn.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
                bconn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB, size INTEGER)")
                bconn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB)")
                with bconn:
                    bconn.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', 'not-bytes-text')")
                    bconn.execute("INSERT INTO gen_metadata VALUES (0, 123456, 0)")
                    bconn.execute("INSERT INTO steps VALUES (0, 132, 3, 'text-not-bytes')")
                bconn.close()
                self.assertEqual(sw_mod._ConvWatcher.read_workspaces(bad_db), set())
                w_bad = sw_mod._ConvWatcher(roots, "", min_mt)
                sig_bad = sw_mod._ConvWatcher.db_sig(bad_db)
                assert sig_bad is not None
                self.assertEqual(w_bad.poll(bad_db, "cid-dyn-types", sig_bad), (0, 1, "working", ""))

                # Adversarial protobuf: invalid 10th varint byte (0x7F << 63) rejected; 524k-field 1 MiB blob bounded < 50ms!
                bad_varint_usage = _pb_field_bytes(1, _pb_field_bytes(4, b"\x10" + (b"\x80" * 9) + b"\x7f"))
                self.assertEqual(sw_mod._ConvWatcher.decode_gen_usage(bad_varint_usage), (0, ""))
                self.assertEqual(sw_mod._ConvWatcher.decode_gen_usage("not-bytes"), (0, ""))
                self.assertEqual(sw_mod._ConvWatcher.decode_step_tool(12345), "")
                fields = sw_mod._ConvWatcher._iter_pb(b"\x08\x01" * 524288)
                self.assertEqual(len(fields), sw_mod.MAX_PB_FIELDS)
            finally:
                conn_a.close()
                conn_b.close()

    def test_api_board_activity_monotonic_bounds_claimed_cids_and_terminal_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = FleetBoardDB(root / "board.db")
            db.create_fleet("Activity Guard", fleet_id="flt_ag", coordinator_cid="cid-coord-0", repo_root=str(root))
            db.upsert_member("flt_ag", "pod-1", node_alias="desktop", state="working", conversation_id="cid-pod-1", model="gemini-4-neon", workspace_path="/wt/pod-1", steps=10, tokens_used=12000, activity="working")
            db.upsert_member("flt_ag", "pod-2", node_alias="desktop", state="working", conversation_id="", workspace_path="/wt/pod-2", steps=0, tokens_used=0, activity="")
            db.upsert_member("flt_ag", "pod-wait", node_alias="desktop", state="waiting", conversation_id="cid-wait", steps=40, tokens_used=50000, activity="Implemented Atlas & Yagorath")
            db.upsert_member("flt_ag", "pod-dead", node_alias="desktop", state="killed", steps=5, tokens_used=2000, activity="killed by operator")

            with FleetBoardServer(board_db=db, broker_file=root / "broker.json", token_file=root / "tokens.json", ui_token="ui_secret") as srv:
                tok = srv.register_token("flt_ag")

                # GET /api/board/activity requires Bearer auth and exposes claimed_cids (excluding self)
                self.assertEqual(_http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-1")[0], 401)
                self.assertEqual(_http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-1", headers={"X-Sidecar-Token": "ui_secret"})[0], 401)

                st_get, data_get = _http_req(srv.port, "GET", "/api/board/activity?fleet_id=flt_ag&member=pod-2", headers={"Authorization": f"Bearer {tok}"})
                self.assertEqual(st_get, 200)
                self.assertEqual(data_get["conversation_id"], "")
                self.assertEqual(set(data_get["claimed_cids"]), {"cid-coord-0", "cid-pod-1", "cid-wait"})

                # Watcher claiming another member's or coordinator's CID -> 409 Conflict with ZERO token/cid leak!
                st_409, _ = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-2", "conversation_id": "cid-pod-1", "tokens_used": 90000, "steps": 25, "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_409, 409)
                m2_clean = db.get_member("flt_ag", "pod-2")
                assert m2_clean is not None
                self.assertEqual(m2_clean["tokens_used"], 0)
                self.assertEqual(m2_clean["conversation_id"], "")

                # Monotonic + overflow clamping + negative seq clamping + empty-string preservation + bool/float rejection
                st_ovf, d_ovf = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": 10**30, "steps": 10**30, "last_read_seq": -99, "last_post_seq": -5, "conversation_id": "", "model": "", "activity": "tool: read_file", "source": "watcher"},
                )
                self.assertEqual(st_ovf, 200)
                self.assertEqual(d_ovf["member"]["tokens_used"], MAX_INT64_SAFE)
                self.assertEqual(d_ovf["member"]["steps"], MAX_INT64_SAFE)
                self.assertEqual(d_ovf["member"]["last_read_seq"], 0)
                self.assertEqual(d_ovf["member"]["last_post_seq"], 0)
                self.assertEqual(d_ovf["member"]["conversation_id"], "cid-pod-1")
                self.assertEqual(d_ovf["member"]["model"], "gemini-4-neon")
                self.assertEqual(d_ovf["member"]["activity"], "tool: read_file")

                # Reject raw HTTP JSON Infinity, bool, fractional float, and path-traversal conversation_id cleanly with 400
                conn_inf = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
                try:
                    raw_inf = b'{"fleet_id":"flt_ag","member":"pod-1","tokens_used":Infinity}'
                    conn_inf.request("POST", "/api/board/activity", body=raw_inf, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json", "Content-Length": str(len(raw_inf))})
                    self.assertEqual(conn_inf.getresponse().status, 400)
                finally:
                    conn_inf.close()
                for bad_body in (
                    {"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": True},
                    {"fleet_id": "flt_ag", "member": "pod-1", "steps": False},
                    {"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": 12.5},
                    {"fleet_id": "flt_ag", "member": "pod-1", "conversation_id": "../escape"},
                ):
                    st_bad, _ = _http_req(srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"}, body=bad_body)
                    self.assertEqual(st_bad, 400)
                _, err_inf = prepare_activity_update({"tokens_used": float("inf")}, {"tokens_used": 0, "state": "working"})
                self.assertIsNotNone(err_inf)
                assert err_inf is not None
                self.assertEqual(err_inf[0], 400)
                # Length caps on conversation_id (<=128) and model (<=120)
                st_cap, d_cap = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-2", "conversation_id": "c" * 300, "model": "m" * 300},
                )
                self.assertEqual(st_cap, 200)
                self.assertEqual(len(d_cap["member"]["conversation_id"]), 128)
                self.assertEqual(len(d_cap["member"]["model"]), 120)

                # Generic "working" from watcher does NOT clobber richer "tool: read_file"
                st_m2, d_m2 = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-1", "tokens_used": 25000, "steps": 18, "activity": "working", "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_m2, 200)
                self.assertEqual(d_m2["member"]["activity"], "tool: read_file")

                # Terminal/idle protection on waiting & killed members
                st_w, d_w = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-wait", "state": "working", "activity": "tool: run_command", "tokens_used": 62000, "steps": 45, "source": "watcher", "preserve_terminal": True},
                )
                self.assertEqual(st_w, 200)
                self.assertEqual(d_w["member"]["state"], "waiting")
                self.assertEqual(d_w["member"]["activity"], "Implemented Atlas & Yagorath")
                self.assertEqual(d_w["member"]["tokens_used"], 62000)

                st_k, d_k = _http_req(
                    srv.port, "POST", "/api/board/activity", headers={"Authorization": f"Bearer {tok}"},
                    body={"fleet_id": "flt_ag", "member": "pod-dead", "state": "working", "activity": "zombie", "tokens_used": 100},
                )
                self.assertEqual(st_k, 200)
                self.assertEqual(d_k["member"]["state"], "killed")
                self.assertEqual(d_k["member"]["activity"], "killed by operator")
                self.assertEqual(d_k["member"]["tokens_used"], 2000)

    def test_end_to_end_live_watcher_subprocess_two_concurrent_pods(self) -> None:
        # Windows detached watcher subprocess (_wp in harness/fleet/board_stream.py:528)
        # is not joined on parent exit and may transiently hold tmp/home until its poll tick exits.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=(os.name == "nt")) as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            cli_root = fake_home / ".gemini" / "antigravity-cli"
            conv_dir = cli_root / "conversations"
            wt_a, wt_b = root / "wt-a", root / "wt-b"
            fake_bin = root / "bin"
            for d in (wt_a, wt_b, fake_bin):
                d.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                fake_agy = fake_bin / "agy.cmd"
                fake_agy.write_text("@echo off\r\nset /p _eof=\r\nexit /b 0\r\n", encoding="utf-8")
                child_env = {
                    "HOME": str(fake_home),
                    "USERPROFILE": str(fake_home),
                    "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                    "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
                    "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
                }
            else:
                fake_agy = fake_bin / "agy"
                fake_agy.write_text("#!/bin/sh\nIFS= read -r _eof || true\n", encoding="utf-8")
                fake_agy.chmod(fake_agy.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                child_env = {"HOME": str(fake_home), "PATH": f"{fake_bin}{os.pathsep}/usr/bin{os.pathsep}/bin"}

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
            db.create_fleet("E2E Live Tokens", fleet_id="flt_e2e", coordinator_cid="cid-other-coord", repo_root=str(root))
            db.upsert_member("flt_e2e", "pod-a", node_alias="desktop", state="working", conversation_id="cid-e2e-a", workspace_path=str(wt_a))
            db.upsert_member("flt_e2e", "pod-b", node_alias="desktop", state="working", conversation_id="", workspace_path=str(wt_b))

            watcher_src = load_subswarm_watcher_script()
            procs: list[subprocess.Popen[str]] = []
            try:
                phase1_done = threading.Event()
                phase2_done = threading.Event()
                orig_update = db.update_member_activity

                def _signaling_update(*args, **kwargs):
                    res = orig_update(*args, **kwargs)
                    ma_chk = db.get_member("flt_e2e", "pod-a")
                    mb_chk = db.get_member("flt_e2e", "pod-b")
                    if ma_chk and mb_chk and ma_chk["tokens_used"] == 41500 and mb_chk["tokens_used"] == 12300:
                        phase1_done.set()
                    if ma_chk and ma_chk["tokens_used"] == 50000 and ma_chk["activity"] == "tool: write_file":
                        phase2_done.set()
                    return res

                db.update_member_activity = _signaling_update  # type: ignore[method-assign]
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
                            env=child_env,
                        )
                        assert p.stdin is not None
                        p.stdin.write(boot)
                        p.stdin.flush()
                        procs.append(p)

                    self.assertTrue(phase1_done.wait(timeout=5.0), "Timed out waiting for phase 1 live token updates")
                    ma = db.get_member("flt_e2e", "pod-a")
                    mb = db.get_member("flt_e2e", "pod-b")
                    assert ma is not None and mb is not None
                    self.assertEqual(ma["tokens_used"], 41500)
                    self.assertEqual(ma["activity"], "tool: run_command")
                    self.assertEqual(ma["model"], "gemini-4-neon")
                    self.assertNotIn("sub_swarm", ma["metadata"])

                    # Tier-2 heuristic streams live tokens WITHOUT self-pinning conversation_id in board_db
                    self.assertEqual(mb["tokens_used"], 12300)
                    self.assertEqual(mb["activity"], "tool: edit_file")
                    self.assertEqual(mb["model"], "gemini-4-carbon")
                    self.assertEqual(mb["conversation_id"], "")
                    self.assertNotIn("sub_swarm", mb["metadata"])

                    with conn_a:
                        conn_a.execute("INSERT INTO gen_metadata VALUES (1, ?, 0)", (_make_gen_metadata_blob(8000, 500, 40000, "gemini-4-neon"),))
                        conn_a.execute("INSERT INTO steps VALUES (2, 132, 2, ?)", (_make_tool_step_meta("write_file"),))
                    self.assertTrue(phase2_done.wait(timeout=5.0), "Timed out waiting for phase 2 live token updates")
                    ma = db.get_member("flt_e2e", "pod-a")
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

    def test_db_sig_detects_wal_fstat_and_shm_commits_under_stale_lstat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "cid-ntfs-stale.db"
            wal_path = Path(f"{db_path}-wal")
            shm_path = Path(f"{db_path}-shm")
            conn = _create_conv_db(
                db_path, cid="cid-ntfs-stale", workspace=root,
                generations=[(40000, 1500, 0, "gemini-4-neon")],
                steps=[(14, 3, b"")], wal_keep_open=True,
            )
            assert conn is not None
            try:
                real_lstat = os.lstat
                frozen = {str(p): real_lstat(p) for p in (db_path, wal_path, shm_path)}
                # Simulate Windows NTFS stale directory-entry caching: os.lstat returns frozen metadata forever.
                with mock.patch("harness.fleet.assets.subswarm_watcher.os.lstat", side_effect=lambda p: frozen.get(str(p)) or real_lstat(p)):
                    sig1 = sw_mod._ConvWatcher.db_sig(db_path)
                    assert sig1 is not None
                    watcher = sw_mod._ConvWatcher([root], "", 0)
                    tel1 = watcher.poll(db_path, "cid-ntfs-stale", sig1)
                    self.assertEqual(tel1, (41500, 1, "processing prompt", "gemini-4-neon"))
                    watcher.mark_sent("cid-ntfs-stale", sig1, *tel1)

                    # Commit a new WAL frame while conn stays open: -wal salt1/salt2 stay identical & lstat stays frozen!
                    with conn:
                        conn.execute("INSERT INTO gen_metadata VALUES (1, ?, 0)", (_make_gen_metadata_blob(8000, 500, 40000, "gemini-4-neon"),))
                        conn.execute("INSERT INTO steps VALUES (1, 132, 2, ?)", (_make_tool_step_meta("write_file"),))

                    sig2 = sw_mod._ConvWatcher.db_sig(db_path)
                    assert sig2 is not None
                    self.assertNotEqual(sig2, sig1)
                    # Live os.fstat(fd) sees grown -wal size AND folded -shm (iChange, mxFrame) changes w_salt.
                    self.assertGreater(sig2[3], sig1[3])
                    self.assertNotEqual(sig2[5], sig1[5])
                    tel2 = watcher.poll(db_path, "cid-ntfs-stale", sig2)
                    self.assertEqual(tel2, (50000, 2, "tool: write_file", "gemini-4-neon"))

                    watcher.mark_sent("cid-ntfs-stale", sig2, *tel2)

                    # Even if os.fstat(fd) on -wal is ALSO frozen and only SQLite's memory-mapped -shm advances, db_sig() MUST change!
                    # Use a real SQLite commit (never write_bytes on mapped -shm, which fails with WinError 1224 on Windows NTFS).
                    real_fstat = os.fstat
                    wal_fst_snap = os.stat(wal_path)
                    wal_key = (wal_fst_snap.st_dev, wal_fst_snap.st_ino)
                    with mock.patch(
                        "harness.fleet.assets.subswarm_watcher.os.fstat",
                        side_effect=lambda fd: wal_fst_snap if ((rf := real_fstat(fd)).st_dev, rf.st_ino) == wal_key else rf,
                    ):
                        sig_a = sw_mod._ConvWatcher.db_sig(db_path)
                        assert sig_a is not None
                        with conn:
                            conn.execute("INSERT INTO steps VALUES (2, 132, 2, ?)", (_make_tool_step_meta("edit_file"),))
                        sig_b = sw_mod._ConvWatcher.db_sig(db_path)
                        assert sig_b is not None
                        self.assertNotEqual(sig_b, sig_a)
                        self.assertEqual(sig_b[:5], sig_a[:5])
                        self.assertNotEqual(sig_b[5], sig_a[5])
                        tel3 = watcher.poll(db_path, "cid-ntfs-stale", sig_b)
                        self.assertEqual(tel3, (50000, 3, "tool: edit_file", "gemini-4-neon"))
            finally:
                conn.close()

            # Synthetic -wal + missing -shm: live os.fstat(fd) size change alone changes db_sig() under stale os.lstat.
            synth_db = root / "cid-fstat-only.db"
            synth_wal = Path(f"{synth_db}-wal")
            synth_db.write_bytes(b"SQLite format 3\x00" + (b"\x00" * 16))
            synth_wal.write_bytes(b"\x00" * 32)
            real_lstat2 = os.lstat
            frozen2 = {str(synth_db): real_lstat2(synth_db), str(synth_wal): real_lstat2(synth_wal)}
            with mock.patch("harness.fleet.assets.subswarm_watcher.os.lstat", side_effect=lambda p: frozen2.get(str(p)) or real_lstat2(p)):
                s1 = sw_mod._ConvWatcher.db_sig(synth_db)
                synth_wal.write_bytes(b"\x00" * 4128)
                s2 = sw_mod._ConvWatcher.db_sig(synth_db)
                assert s1 is not None and s2 is not None
                self.assertEqual(s1[3], 32)
                self.assertEqual(s2[3], 4128)
                self.assertNotEqual(s2, s1)

            # Symlinked -wal and -shm files must be rejected cleanly without following them.
            sym_db = root / "cid-sym-sidecars.db"
            sym_db.write_bytes(b"SQLite format 3\x00" + (b"\x00" * 16))
            ext_wal = root / "ext-wal"
            ext_shm = root / "ext-shm"
            ext_wal.write_bytes(b"\x00" * 16 + b"\x11\x22\x33\x44\x55\x66\x77\x88")
            ext_shm.write_bytes(b"\x00" * 8 + (7).to_bytes(4, sys.byteorder) + b"\x00" * 4 + (9).to_bytes(4, sys.byteorder))
            symlinks_created = True
            try:
                Path(f"{sym_db}-wal").symlink_to(ext_wal)
                Path(f"{sym_db}-shm").symlink_to(ext_shm)
            except OSError:
                if sys.platform != "win32":
                    raise
                symlinks_created = False
            if symlinks_created:
                sym_sig = sw_mod._ConvWatcher.db_sig(sym_db)
                assert sym_sig is not None
                self.assertEqual(sym_sig[2:4], (0, 0))
                self.assertEqual(sym_sig[5], 0)


if __name__ == "__main__":
    unittest.main()
