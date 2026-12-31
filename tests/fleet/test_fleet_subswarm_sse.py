#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for subswarm_reader, BoardEventHub SSE, /api/crosstalk/{swarms,create}, UI steer, and synthetic snapshot guard."""

from __future__ import annotations

import ast
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.parse import quote

from harness.fleet.board_client import (
    register_fleet_token,
    remote_crosstalk_create,
    remote_crosstalk_swarms,
)
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_server import STATIC_ROUTES, FleetBoardServer
from harness.fleet.board_sse import (
    BoardEventHub,
    DEFAULT_MAX_CLIENTS,
    DEFAULT_MAX_CLIENT_TTL_SECONDS,
    DEFAULT_SSE_RETRY_MS,
)
from harness.fleet.manifest import init_manifest, load_manifest
from harness.fleet.status import collect_fleet_status, write_fleet_nodes_snapshot
from harness.fleet.subswarm_reader import (
    MAX_BOARD_TAIL_BYTES,
    MAX_JSON_BYTES,
    _BOARD_TAIL_CACHE,
    _file_sig,
    _read_board_tail,
    _read_json_cached,
    clear_subswarm_caches,
    list_local_subswarms,
    read_subswarm_for_cid,
)
from tests._ci_timing import ci_budget

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PNG_MAGIC = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        hdrs = dict(headers or {})
        payload: bytes | None = None
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
            hdrs["Content-Length"] = str(len(payload))
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _read_sse_event(fp) -> tuple[str, dict]:
    """Read lines from an SSE response stream until a blank line terminates an event."""
    ev_name = "message"
    data_lines: list[str] = []
    while True:
        raw = fp.readline()
        if not raw:
            return "eof", {}
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data_lines:
                return ev_name, json.loads("\n".join(data_lines))
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            ev_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())


def _write_synthetic_swarm(
    app_root: Path,
    cid: str,
    *,
    title: str,
    members: dict,
    messages: list[dict],
    plan: dict | None = None,
) -> Path:
    swarm_dir = app_root / "brain" / cid / ".system_generated" / "swarm"
    swarm_dir.mkdir(parents=True, exist_ok=True)
    (swarm_dir / "swarm.json").write_text(
        json.dumps({"version": 1, "backend": "local", "swarm_id": cid, "created_at": "2026-12-26T00:00:00Z"}),
        encoding="utf-8",
    )
    (swarm_dir / "members.json").write_text(
        json.dumps({"title": title, "members": members}),
        encoding="utf-8",
    )
    if plan is not None:
        (swarm_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    board_text = "\n".join(json.dumps(m) for m in messages) + ("\n" if messages else "")
    (swarm_dir / "board.jsonl").write_text(board_text, encoding="utf-8")
    return swarm_dir


def _collect_imports(rel_path: str) -> list[str]:
    tree = ast.parse((REPO_ROOT / rel_path).read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found


class TestSubswarmSSEAndRoutes(unittest.TestCase):
    """End-to-end hermetic tests for Wave 9 sub-swarm backend, SSE, and snapshot safety."""

    def setUp(self) -> None:
        self._saved_env = {
            k: os.environ.pop(k, None)
            for k in (
                "ANTIGRAVITY_AGENTAPI_EXE",
                "ANTIGRAVITY_LS_ADDRESS",
                "ANTIGRAVITY_CSRF_TOKEN",
                "AGYIS_FLEET_MANIFEST",
                "AGYIS_FLEET_NODES_FILE",
            )
        }
        clear_subswarm_caches()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.desktop_root = self.base / "antigravity"
        self.cli_root = self.base / "antigravity-cli"
        self.brain_root = self.desktop_root / "brain"
        self.brain_root.mkdir(parents=True, exist_ok=True)
        (self.cli_root / "brain").mkdir(parents=True, exist_ok=True)
        self.db = FleetBoardDB(self.base / "board.db")
        self.broker_file = self.base / "fleet" / "broker.json"
        self.token_file = self.base / "fleet" / "broker_tokens.json"
        self.nodes_file = self.base / "fleet" / "fleet_nodes.json"
        self.ui_token = "ui_tok_wave9_secret"

    def tearDown(self) -> None:
        clear_subswarm_caches()
        self._tmp.cleanup()
        for k, v in self._saved_env.items():
            if v is not None:
                os.environ[k] = v

    def _start_server(self, **overrides) -> FleetBoardServer:
        cfg = {
            "port": 0,
            "mode": "sidecar",
            "board_db": self.db,
            "brain_root": self.brain_root,
            "broker_file": self.broker_file,
            "token_file": self.token_file,
            "nodes_file": self.nodes_file,
            "ui_token": self.ui_token,
            "fleet_token": "",
            "app_data_roots": (self.desktop_root, self.cli_root),
        }
        cfg.update(overrides)
        return FleetBoardServer(**cfg).start()

    def test_import_layering_and_static_routes(self) -> None:
        # 1) board_sse.py MUST be pure stdlib (zero harness imports)
        sse_imports = _collect_imports("harness/fleet/board_sse.py")
        self.assertFalse(any(m.startswith("harness") for m in sse_imports), sse_imports)

        # 2) subswarm_reader.py MUST import ONLY crosstalk_db + board_mentions from harness
        sub_imports = [m for m in _collect_imports("harness/fleet/subswarm_reader.py") if m.startswith("harness")]
        self.assertEqual(set(sub_imports), {"harness.crosstalk.crosstalk_db", "harness.fleet.board_mentions"})

        # 3) board_client.py MUST stay pure leaf (zero harness.fleet.* / harness.crosstalk.*)
        client_imports = _collect_imports("harness/fleet/board_client.py")
        self.assertFalse(
            any(m.startswith(("harness.fleet", "harness.crosstalk")) for m in client_imports),
            client_imports,
        )

        # 4) board_server_routes.py MUST NOT import board_server (strictly acyclic)
        routes_imports = _collect_imports("harness/fleet/board_server_routes.py")
        self.assertNotIn("harness.fleet.board_server", routes_imports)

        # 5) STATIC_ROUTES exposes /dom.js and /hive.js
        self.assertEqual(STATIC_ROUTES.get("/dom.js"), ("dom.js", "application/javascript; charset=utf-8"))
        self.assertEqual(STATIC_ROUTES.get("/hive.js"), ("hive.js", "application/javascript; charset=utf-8"))

    def test_subswarm_reader_desktop_cli_incremental_tail_cache_and_perf(self) -> None:
        shot1 = self.desktop_root / "brain" / "cid-desk-1" / "frame1.png"
        shot2 = self.desktop_root / "brain" / "cid-desk-1" / "frame2.png"
        shot1.parent.mkdir(parents=True, exist_ok=True)
        shot1.write_bytes(PNG_MAGIC)
        shot2.write_bytes(PNG_MAGIC)

        desk_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-desk-1",
            title="Desktop Hive Swarm",
            plan={"goal": {"title": "Ship Wave 9", "line": "Nested swarms"}, "tasks": {"w-api": "Build SSE"}},
            members={
                "coordinator": {
                    "conversation_id": "cid-desk-1",
                    "role": "coordinator",
                    "phase": "RUNNING",
                    "wake_mode": "mentions",
                    "model": "gemini-4-neon",
                    "workspace_mode": "inherit",
                    "last_read_seq": 2,
                    "killed": False,
                },
                "w-api": {
                    "conversation_id": "cid-sub-w1",
                    "role": "worker",
                    "phase": "RUNNING",
                    "wake_mode": "working",
                    "applied_model": "gemini-4-neon-xhigh",
                    "workspace_mode": "share",
                    "steps": 14,
                    "last_read_seq": 2,
                    "killed": False,
                },
                "old-worker": {
                    "conversation_id": "cid-sub-old",
                    "role": "worker",
                    "phase": "KILLED",
                    "killed": True,
                },
            },
            messages=[
                {
                    "seq": 1,
                    "agent": "coordinator",
                    "text": "@w-api implement SSE; ignore `@ghost` in code",
                    "time": "2026-12-26 10:00:00",
                    "kind": "brief",
                },
                {
                    "seq": 2,
                    "agent": "w-api",
                    "text": f"Working on SSE\nScreenshot: {shot1} | Initial layout",
                    "time": "2026-12-26 10:01:00",
                    "kind": "post",
                },
            ],
        )
        _write_synthetic_swarm(
            self.cli_root,
            "cid-cli-2",
            title="CLI Worker Sub-Swarm",
            members={
                "coordinator": {"conversation_id": "cid-cli-2", "role": "coordinator", "phase": "RUNNING", "wake_mode": "working", "killed": False},
                "cli-echo": {"conversation_id": "cid-cli-sub", "role": "worker", "phase": "RUNNING", "wake_mode": "mentions", "killed": False},
            },
            messages=[{"seq": 1, "agent": "coordinator", "text": "@cli-echo run check", "time": "2026-12-26 10:02:00", "kind": "brief"}],
        )
        _write_synthetic_swarm(
            self.cli_root,
            "cid-cli-dead",
            title="Completed Dead Swarm",
            members={"old": {"conversation_id": "cid-dead-1", "role": "worker", "phase": "KILLED", "killed": True}},
            messages=[{"seq": 1, "agent": "old", "text": "[done] finished", "time": "2026-12-26 09:00:00"}],
        )

        roots = (self.desktop_root, self.cli_root)
        # Path traversal cid rejected cleanly
        self.assertIsNone(read_subswarm_for_cid("../escape", app_data_roots=roots))

        # Desktop rollup check
        desk = read_subswarm_for_cid("cid-desk-1", app_data_roots=roots)
        self.assertIsNotNone(desk)
        assert desk is not None
        self.assertEqual(desk["swarm_id"], "cid-desk-1")
        self.assertEqual(desk["surface"], "desktop")
        self.assertEqual(desk["title"], "Desktop Hive Swarm")
        self.assertEqual(desk["head"], 2)
        self.assertEqual(desk["active_count"], 2)
        self.assertEqual(desk["total_count"], 3)
        self.assertEqual(desk["plan"]["goal"]["title"], "Ship Wave 9")
        w_api = next(w for w in desk["workers"] if w["name"] == "w-api")
        self.assertEqual(w_api["state"], "working")
        self.assertEqual(w_api["steps"], 14)
        self.assertEqual(w_api["last_post_seq"], 2)
        self.assertEqual(w_api["conversation_id"], "cid-sub-w1")
        self.assertEqual(w_api["workspace_mode"], "share")
        self.assertEqual([e["to"] for e in desk["recent_edges"]], ["w-api"])
        self.assertEqual(len(desk["screenshots"]), 1)
        self.assertEqual(desk["screenshots"][0]["path"], str(shot1))
        self.assertEqual(desk["screenshots"][0]["caption"], "Initial layout")

        # Steady-state cached read latency strictly < 1.0ms
        t0 = time.perf_counter()
        for _ in range(10):
            cached = read_subswarm_for_cid("cid-desk-1", app_data_roots=roots)
            self.assertIsNotNone(cached)
        avg_ms = ((time.perf_counter() - t0) / 10.0) * 1000.0
        budget_ms = ci_budget(1.0, win_multiplier=5.0)
        self.assertLess(avg_ms, budget_ms, f"Steady-state subswarm read too slow: {avg_ms:.3f}ms")

        # Incremental byte-offset tailing on board.jsonl append
        board_path = desk_dir / "board.jsonl"
        prev_offset = _BOARD_TAIL_CACHE[str(board_path)]["offset"]
        with open(board_path, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "seq": 3,
                        "agent": "w-api",
                        "text": f"@coordinator [done] ready\nScreenshot: {shot2} | Final layout",
                        "time": "2026-12-26 10:03:00",
                        "kind": "done",
                    }
                )
                + "\n"
            )
        desk2 = read_subswarm_for_cid("cid-desk-1", app_data_roots=roots)
        assert desk2 is not None
        self.assertEqual(desk2["head"], 3)
        self.assertEqual(len(desk2["recent_messages"]), 3)
        self.assertEqual(len(desk2["screenshots"]), 2)
        self.assertEqual(desk2["recent_edges"][-1]["to"], "coordinator")
        self.assertGreater(_BOARD_TAIL_CACHE[str(board_path)]["offset"], prev_offset)

        # Prefix mismatch (rewritten board.jsonl) triggers full rebuild cleanly
        board_path.write_text(
            json.dumps({"seq": 10, "agent": "coordinator", "text": "@w-api reset board", "time": "2026-12-26 10:05:00"}) + "\n",
            encoding="utf-8",
        )
        desk_reset = read_subswarm_for_cid("cid-desk-1", app_data_roots=roots)
        assert desk_reset is not None
        self.assertEqual(desk_reset["head"], 10)
        self.assertEqual(len(desk_reset["recent_messages"]), 1)
        self.assertEqual(desk_reset["screenshots"], [])

        # CLI rollup + list_local_subswarms active_only filtering
        cli_s = read_subswarm_for_cid("cid-cli-2", app_data_roots=roots)
        self.assertIsNotNone(cli_s)
        assert cli_s is not None
        self.assertEqual(cli_s["surface"], "cli")

        all_swarms = list_local_subswarms(app_data_roots=roots, limit=16, active_only=False)
        self.assertEqual({s["swarm_id"] for s in all_swarms}, {"cid-desk-1", "cid-cli-2", "cid-cli-dead"})
        active_swarms = list_local_subswarms(app_data_roots=roots, limit=16, active_only=True)
        self.assertEqual({s["swarm_id"] for s in active_swarms}, {"cid-desk-1", "cid-cli-2"})

    def test_subswarm_reader_rejects_symlinks_nonregular_and_oversized_json(self) -> None:
        self.assertEqual(MAX_JSON_BYTES, 256 * 1024)
        self.assertGreater(MAX_BOARD_TAIL_BYTES, 0)
        roots = (self.desktop_root, self.cli_root)

        outside = self.base / "outside_secrets"
        outside.mkdir(parents=True, exist_ok=True)
        outside_members = outside / "secret_members.json"
        outside_members.write_text(
            json.dumps({
                "title": "LEAKED_OUTSIDE_TITLE",
                "members": {"leaked-worker": {"conversation_id": "cid-leak", "role": "worker", "phase": "RUNNING", "killed": False}},
            }),
            encoding="utf-8",
        )
        outside_board = outside / "secret_board.jsonl"
        outside_board.write_text(
            json.dumps({"seq": 99, "agent": "leaked-agent", "text": "LEAKED_BOARD_SECRET", "time": "2026-12-26 12:00:00"}) + "\n",
            encoding="utf-8",
        )

        # Outside full swarm directory target for symlinked swarm/ / .system_generated/ / brain/<cid>
        outside_swarm_root = outside / "outside_cid" / ".system_generated" / "swarm"
        outside_swarm_root.mkdir(parents=True, exist_ok=True)
        (outside_swarm_root / "swarm.json").write_text(json.dumps({"swarm_id": "cid-outside"}), encoding="utf-8")
        (outside_swarm_root / "members.json").write_text(outside_members.read_text(encoding="utf-8"), encoding="utf-8")
        (outside_swarm_root / "board.jsonl").write_text(outside_board.read_text(encoding="utf-8"), encoding="utf-8")

        # 1) Standalone symlinked members.json -> ignored completely (None + omitted from list_local_subswarms)
        sym_only_dir = self.desktop_root / "brain" / "cid-sym-only" / ".system_generated" / "swarm"
        sym_only_dir.mkdir(parents=True, exist_ok=True)
        (sym_only_dir / "members.json").symlink_to(outside_members)
        self.assertEqual(_file_sig(sym_only_dir / "members.json"), (0, 0, 0))
        self.assertEqual(_read_json_cached(sym_only_dir / "members.json"), (None, 0.0))
        self.assertIsNone(read_subswarm_for_cid("cid-sym-only", app_data_roots=roots))

        # 2) Symlinked members.json alongside valid swarm.json + board.jsonl -> never reads outside target
        sym_mem_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-sym-mem",
            title="Real Title",
            members={"real-w": {"role": "worker", "phase": "RUNNING", "killed": False}},
            messages=[{"seq": 1, "agent": "coordinator", "text": "real msg", "time": "2026-12-26 10:00:00"}],
        )
        (sym_mem_dir / "members.json").unlink()
        (sym_mem_dir / "members.json").symlink_to(outside_members)
        res_sym_mem = read_subswarm_for_cid("cid-sym-mem", app_data_roots=roots)
        self.assertIsNotNone(res_sym_mem)
        assert res_sym_mem is not None
        self.assertEqual(res_sym_mem["workers"], [])
        self.assertEqual(res_sym_mem["total_count"], 0)
        self.assertNotEqual(res_sym_mem["title"], "LEAKED_OUTSIDE_TITLE")
        self.assertEqual(res_sym_mem["head"], 1)

        # 3) Symlinked board.jsonl alongside valid swarm.json + members.json -> never reads outside target
        sym_board_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-sym-board",
            title="Board Sym Test",
            members={"w1": {"role": "worker", "phase": "RUNNING", "killed": False}},
            messages=[{"seq": 1, "agent": "w1", "text": "initial", "time": "2026-12-26 10:00:00"}],
        )
        (sym_board_dir / "board.jsonl").unlink()
        (sym_board_dir / "board.jsonl").symlink_to(outside_board)
        self.assertEqual(_file_sig(sym_board_dir / "board.jsonl"), (0, 0, 0))
        board_snap, board_mt = _read_board_tail(sym_board_dir / "board.jsonl")
        self.assertEqual(board_mt, 0.0)
        self.assertEqual(board_snap["recent_messages"], [])
        res_sym_board = read_subswarm_for_cid("cid-sym-board", app_data_roots=roots)
        self.assertIsNotNone(res_sym_board)
        assert res_sym_board is not None
        self.assertEqual(res_sym_board["head"], 0)
        self.assertEqual(res_sym_board["recent_messages"], [])
        self.assertEqual(res_sym_board["recent_edges"], [])
        self.assertEqual(res_sym_board["screenshots"], [])
        self.assertNotIn("LEAKED_BOARD_SECRET", json.dumps(res_sym_board))

        # 4) Symlinked swarm/ dir, .system_generated/ dir, and brain/<cid> dir -> all rejected
        sym_swarm_parent = self.desktop_root / "brain" / "cid-sym-swarm" / ".system_generated"
        sym_swarm_parent.mkdir(parents=True, exist_ok=True)
        (sym_swarm_parent / "swarm").symlink_to(outside_swarm_root, target_is_directory=True)
        self.assertIsNone(read_subswarm_for_cid("cid-sym-swarm", app_data_roots=roots))

        sym_sysgen_parent = self.desktop_root / "brain" / "cid-sym-sysgen"
        sym_sysgen_parent.mkdir(parents=True, exist_ok=True)
        (sym_sysgen_parent / ".system_generated").symlink_to(outside_swarm_root.parent, target_is_directory=True)
        self.assertIsNone(read_subswarm_for_cid("cid-sym-sysgen", app_data_roots=roots))

        (self.desktop_root / "brain" / "cid-sym-cid").symlink_to(outside / "outside_cid", target_is_directory=True)
        self.assertIsNone(read_subswarm_for_cid("cid-sym-cid", app_data_roots=roots))

        # 5) FIFO / non-regular files are rejected immediately without blocking
        if hasattr(os, "mkfifo"):
            fifo_dir = self.desktop_root / "brain" / "cid-fifo" / ".system_generated" / "swarm"
            fifo_dir.mkdir(parents=True, exist_ok=True)
            os.mkfifo(fifo_dir / "members.json")
            os.mkfifo(fifo_dir / "board.jsonl")
            self.assertEqual(_file_sig(fifo_dir / "members.json"), (0, 0, 0))
            self.assertEqual(_read_json_cached(fifo_dir / "members.json"), (None, 0.0))
            self.assertEqual(_read_board_tail(fifo_dir / "board.jsonl")[1], 0.0)
            self.assertIsNone(read_subswarm_for_cid("cid-fifo", app_data_roots=roots))

        # 6) Oversized members.json (> 256 KiB) safely ignored without crashing or reading unbounded memory
        oversized_payload = json.dumps({
            "title": "OVERSIZED_TITLE",
            "members": {"huge-w": {"role": "worker", "phase": "RUNNING", "killed": False, "activity": "x" * (MAX_JSON_BYTES + 2048)}},
        })
        self.assertGreater(len(oversized_payload.encode("utf-8")), MAX_JSON_BYTES)

        # 6a) Standalone oversized members.json -> ignored completely
        big_only_dir = self.desktop_root / "brain" / "cid-big-only" / ".system_generated" / "swarm"
        big_only_dir.mkdir(parents=True, exist_ok=True)
        (big_only_dir / "members.json").write_text(oversized_payload, encoding="utf-8")
        self.assertEqual(_read_json_cached(big_only_dir / "members.json"), (None, 0.0))
        self.assertIsNone(read_subswarm_for_cid("cid-big-only", app_data_roots=roots))

        # 6b) Oversized members.json alongside valid swarm.json + board.jsonl -> workers ignored cleanly
        big_mem_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-big-mem",
            title="Initial",
            members={},
            messages=[{"seq": 2, "agent": "coordinator", "text": "still alive", "time": "2026-12-26 10:05:00"}],
        )
        (big_mem_dir / "members.json").write_text(oversized_payload, encoding="utf-8")
        res_big = read_subswarm_for_cid("cid-big-mem", app_data_roots=roots)
        self.assertIsNotNone(res_big)
        assert res_big is not None
        self.assertEqual(res_big["workers"], [])
        self.assertEqual(res_big["total_count"], 0)
        self.assertNotEqual(res_big["title"], "OVERSIZED_TITLE")
        self.assertEqual(res_big["head"], 2)

        # 7) list_local_subswarms must never include any symlink-dir, symlink-only, fifo, or oversized-only swarm
        listed_ids = {s["swarm_id"] for s in list_local_subswarms(app_data_roots=roots, limit=32)}
        for forbidden in ("cid-sym-only", "cid-sym-swarm", "cid-sym-sysgen", "cid-sym-cid", "cid-outside", "cid-fifo", "cid-big-only"):
            self.assertNotIn(forbidden, listed_ids)
        self.assertTrue({"cid-sym-mem", "cid-sym-board", "cid-big-mem"}.issubset(listed_ids))

        # 8) Bounded board.jsonl tail scan (> MAX_BOARD_TAIL_BYTES) skips head cleanly and parses tail
        tail_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-big-board",
            title="Large Board",
            members={"coordinator": {"role": "coordinator", "phase": "RUNNING", "killed": False}},
            messages=[],
        )
        big_board = tail_dir / "board.jsonl"
        first_line = json.dumps({"seq": 1, "agent": "coordinator", "text": "TOO_OLD_HEAD", "time": "2026-12-26 00:00:00"}) + "\n"
        filler_line = (" " * 4095) + "\n"
        last_line = json.dumps({"seq": 777, "agent": "coordinator", "text": "TAIL_MARKER", "time": "2026-12-26 12:00:00"}) + "\n"
        repeat_count = (MAX_BOARD_TAIL_BYTES // len(filler_line)) + 2
        with open(big_board, "wb") as fh:
            fh.write(first_line.encode("utf-8"))
            fh.write((filler_line * repeat_count).encode("utf-8"))
            fh.write(last_line.encode("utf-8"))
        res_tail = read_subswarm_for_cid("cid-big-board", app_data_roots=roots)
        self.assertIsNotNone(res_tail)
        assert res_tail is not None
        self.assertEqual(res_tail["head"], 777)
        self.assertEqual([m["text"] for m in res_tail["recent_messages"]], ["TAIL_MARKER"])

    def test_sse_board_event_hub_and_live_events_stream_clean_stop(self) -> None:
        # Direct BoardEventHub contract
        hub = BoardEventHub(max_clients=2)
        self.assertTrue(hub.client_enter())
        self.assertTrue(hub.client_enter())
        self.assertFalse(hub.client_enter())
        hub.client_exit()
        self.assertEqual(hub.active_clients, 1)
        ver_to, ev_to, closed_to = hub.wait_next(0, timeout=0.01)
        self.assertEqual((ver_to, ev_to, closed_to), (0, None, False))
        v1 = hub.publish("flt_1", etag="abc123", head_seq=7, kind="post")
        self.assertEqual(v1, 1)
        v_got, ev_got, closed_got = hub.wait_next(0, timeout=0.1)
        self.assertEqual(v_got, 1)
        self.assertFalse(closed_got)
        assert ev_got is not None
        self.assertEqual(ev_got["head_seq"], 7)
        hub.close()
        _, ev_c, closed_c = hub.wait_next(1, timeout=1.0)
        self.assertTrue(closed_c)
        self.assertIsNone(ev_c)

        # Live /api/events SSE stream + instant tick delivery + non-hanging server.stop()
        fleet = self.db.create_fleet("SSE Fleet", fleet_id="flt_sse_1")
        self.db.upsert_member(fleet["fleet_id"], "worker-1", node_alias="laptop", role="worker", state="working")
        tok = register_fleet_token(fleet["fleet_id"], "sse_bearer_tok", token_file=self.token_file)

        srv = self._start_server(max_sse_clients=1, sse_keepalive_seconds=0.2, sse_evict_oldest=False)
        conn: http.client.HTTPConnection | None = None
        try:
            # Unauthorized SSE rejected with 401
            st_401, _, _ = _http_req(srv.port, "GET", "/api/events")
            self.assertEqual(st_401, 401)
            st_bad, _, _ = _http_req(srv.port, "GET", "/api/events?token=wrong")
            self.assertEqual(st_bad, 401)

            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=2.0)
            conn.request("GET", f"/api/events?token={quote(self.ui_token, safe='')}")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            self.assertIn("text/event-stream", hdrs.get("content-type", ""))
            self.assertEqual(hdrs.get("cache-control"), "no-store")
            self.assertEqual(hdrs.get("x-accel-buffering"), "no")

            ev0, data0 = _read_sse_event(resp.fp)
            self.assertEqual(ev0, "hello")
            self.assertTrue(data0["ok"])

            # Exceeding max_sse_clients=1 returns 503 immediately
            st_503, _, _ = _http_req(srv.port, "GET", f"/api/events?token={quote(self.ui_token, safe='')}")
            self.assertEqual(st_503, 503)

            # 1) POST /api/board/post pushes immediate tick
            t_post = time.perf_counter()
            st_p, _, _ = _http_req(
                srv.port,
                "POST",
                "/api/board/post",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={"fleet_id": "flt_sse_1", "agent": "worker-1", "text": "hello sse"},
            )
            self.assertEqual(st_p, 201)
            ev1, data1 = _read_sse_event(resp.fp)
            self.assertLess(time.perf_counter() - t_post, ci_budget(0.5))
            self.assertEqual(ev1, "tick")
            self.assertEqual(data1["kind"], "post")
            self.assertEqual(data1["fleet_id"], "flt_sse_1")
            self.assertEqual(data1["head_seq"], 1)

            # 2) POST /api/board/activity with metadata_patch["sub_swarm"] pushes sub_swarm tick
            st_a, _, _ = _http_req(
                srv.port,
                "POST",
                "/api/board/activity",
                headers={"Authorization": f"Bearer {tok}"},
                json_body={
                    "fleet_id": "flt_sse_1",
                    "member": "worker-1",
                    "metadata_patch": {"sub_swarm": {"swarm_id": "sub-1", "head": 4, "active_count": 2}},
                },
            )
            self.assertEqual(st_a, 200)
            ev2, data2 = _read_sse_event(resp.fp)
            self.assertEqual(ev2, "tick")
            self.assertEqual(data2["kind"], "sub_swarm")

            # 3) Server stop() MUST exit immediately while SSE client stays connected!
            t_stop = time.perf_counter()
            srv.stop()
            self.assertLess(time.perf_counter() - t_stop, ci_budget(0.5), "FleetBoardServer.stop() hung on open SSE client")
            ev_eof, _ = _read_sse_event(resp.fp)
            self.assertEqual(ev_eof, "eof")
        finally:
            if conn is not None:
                conn.close()
            srv.stop()

    def test_crosstalk_swarms_and_create_operator_auth_d6_and_transports(self) -> None:
        _write_synthetic_swarm(
            self.desktop_root,
            "cid-desk-sw",
            title="Desk Sw",
            members={"coordinator": {"conversation_id": "cid-desk-sw", "role": "coordinator", "phase": "RUNNING", "killed": False}},
            messages=[{"seq": 1, "agent": "coordinator", "text": "active", "time": "2026-12-26 10:00:00"}],
        )
        _write_synthetic_swarm(
            self.cli_root,
            "cid-cli-sw",
            title="CLI Sw",
            members={"old": {"conversation_id": "cid-cli-sw", "role": "worker", "phase": "KILLED", "killed": True}},
            messages=[],
        )
        fleet = self.db.create_fleet("Auth CT", fleet_id="flt_ct9")
        fleet_tok = register_fleet_token(fleet["fleet_id"], "per_fleet_tok_9", token_file=self.token_file)
        create_calls: list[dict] = []

        def fake_create(**kwargs) -> dict:
            create_calls.append(kwargs)
            return {"ok": True, "conversation_id": "cid-created-custom", "transport_used": "ls_connect"}

        with self._start_server(fleet_token="global_tok_9", create_handler=fake_create) as srv:
            op_tok = srv.operator_token

            # Non-operator tokens MUST get 401 on BOTH /api/crosstalk/swarms and /api/crosstalk/create
            for hdrs in (
                {},
                {"Authorization": f"Bearer {fleet_tok}"},
                {"Authorization": "Bearer global_tok_9"},
                {"X-Sidecar-Token": self.ui_token},
                {"Authorization": f"Bearer {self.ui_token}"},
            ):
                st_sw, _, _ = _http_req(srv.port, "GET", "/api/crosstalk/swarms", headers=hdrs)
                self.assertEqual(st_sw, 401, f"Expected 401 on /api/crosstalk/swarms for {hdrs}")
                st_cr, _, _ = _http_req(
                    srv.port, "POST", "/api/crosstalk/create", headers=hdrs, json_body={"prompt": "hello"},
                )
                self.assertEqual(st_cr, 401, f"Expected 401 on /api/crosstalk/create for {hdrs}")

            # Non-loopback Origin rejected with 403 on POST /api/crosstalk/create
            st_cors, _, _ = _http_req(
                srv.port,
                "POST",
                "/api/crosstalk/create",
                headers={"Authorization": f"Bearer {op_tok}", "Origin": "https://evil.example"},
                json_body={"prompt": "csrf"},
            )
            self.assertEqual(st_cors, 403)

            # Valid operator_token queries Desktop + CLI swarms via board_client.remote_crosstalk_swarms
            sw_all = remote_crosstalk_swarms(srv.url, op_tok, limit=16)
            self.assertTrue(sw_all["ok"])
            self.assertEqual(sw_all["count"], 2)
            sw_act = remote_crosstalk_swarms(srv.url, op_tok, active_only=True)
            self.assertEqual([s["swarm_id"] for s in sw_act["swarms"]], ["cid-desk-sw"])
            sw_cid = remote_crosstalk_swarms(srv.url, op_tok, cid="cid-cli-sw")
            self.assertEqual([s["swarm_id"] for s in sw_cid["swarms"]], ["cid-cli-sw"])

            # Valid operator_token creates conversation with secret redaction
            secret_tok = "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz123456"
            cr_ok = remote_crosstalk_create(
                srv.url,
                op_tok,
                prompt=f"Start visible worker with {secret_tok}",
                title="Visible Lead",
                project_id="proj-123",
                model="gemini-4-neon",
                tags=["fleet", "wave9"],
            )
            self.assertTrue(cr_ok["ok"])
            self.assertEqual(cr_ok["conversation_id"], "cid-created-custom")
            self.assertEqual(cr_ok["transport_used"], "ls_connect")
            self.assertEqual(len(create_calls), 1)
            self.assertNotIn(secret_tok, create_calls[0]["prompt"])
            self.assertEqual(create_calls[0]["project_id"], "proj-123")
            self.assertEqual(create_calls[0]["tags"], ["fleet", "wave9"])

            # .dirtyroom/ blocked with 422; empty prompt returns 400
            dirty = remote_crosstalk_create(srv.url, op_tok, prompt="Inspect .dirtyroom/dump.bin")
            self.assertFalse(dirty["ok"])
            self.assertEqual(dirty.get("http_status"), 422)
            self.assertTrue(dirty.get("blocked"))
            empty = remote_crosstalk_create(srv.url, op_tok, prompt="   ")
            self.assertEqual(empty.get("http_status"), 400)

            # Loopback validation on board_client helpers
            with self.assertRaises(ValueError):
                remote_crosstalk_swarms("http://evil.example:8080", op_tok)
            with self.assertRaises(ValueError):
                remote_crosstalk_create("https://127.0.0.1:8080", op_tok, prompt="x")

            # Default LS ConversationService/CreateConversation path + agentapi fallback + 503
            srv._create_handler = None
            received_rpc: list[dict] = []

            class _FakeLSHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_POST(self) -> None:
                    length = int(self.headers.get("Content-Length") or "0")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    received_rpc.append({"path": self.path, "csrf": self.headers.get("x-antigravity-csrf-token"), "body": body})
                    raw = json.dumps({"conversation": {"id": "cid-ls-real-1"}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            ls_srv = HTTPServer(("127.0.0.1", 0), _FakeLSHandler)
            ls_thread = threading.Thread(target=ls_srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            ls_thread.start()
            try:
                os.environ["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{ls_srv.server_address[1]}"
                os.environ["ANTIGRAVITY_CSRF_TOKEN"] = "csrf_test_99"
                ls_res = remote_crosstalk_create(
                    srv.url, op_tok, prompt="Run visible task", title="LS Lead", project_id="proj-ls", model="neon", tags=["t1"],
                )
                self.assertTrue(ls_res["ok"])
                self.assertEqual(ls_res["conversation_id"], "cid-ls-real-1")
                self.assertEqual(ls_res["transport_used"], "ls_connect")
                self.assertEqual(received_rpc[0]["path"], "/product.v1.ConversationService/CreateConversation")
                self.assertEqual(received_rpc[0]["csrf"], "csrf_test_99")
                self.assertEqual(received_rpc[0]["body"]["projectId"], "proj-ls")
            finally:
                os.environ.pop("ANTIGRAVITY_LS_ADDRESS", None)
                os.environ.pop("ANTIGRAVITY_CSRF_TOKEN", None)
                ls_srv.shutdown()
                ls_thread.join(timeout=2.0)
                ls_srv.server_close()

            # agentapi fallback when LS env is absent
            if os.name == "nt":
                fake_agentapi = self.base / "fake_agentapi.cmd"
                fake_agentapi.write_text('@echo {"conversation_id":"cid-agentapi-fb"}\r\n', encoding="utf-8")
            else:
                fake_agentapi = self.base / "fake_agentapi.sh"
                fake_agentapi.write_text('#!/bin/sh\necho \'{"conversation_id":"cid-agentapi-fb"}\'\n', encoding="utf-8")
                fake_agentapi.chmod(0o755)
            os.environ["ANTIGRAVITY_AGENTAPI_EXE"] = str(fake_agentapi)
            try:
                ag_res = remote_crosstalk_create(srv.url, op_tok, prompt="Fallback via agentapi")
                self.assertTrue(ag_res["ok"])
                self.assertEqual(ag_res["conversation_id"], "cid-agentapi-fb")
                self.assertEqual(ag_res["transport_used"], "agentapi")
            finally:
                os.environ.pop("ANTIGRAVITY_AGENTAPI_EXE", None)

            # 503 when neither LS env nor agentapi is available (isolate PATH)
            saved_path = os.environ.get("PATH")
            os.environ["PATH"] = ""
            try:
                no_ls = remote_crosstalk_create(srv.url, op_tok, prompt="No backend")
                self.assertFalse(no_ls["ok"])
                self.assertEqual(no_ls.get("http_status"), 503)
            finally:
                if saved_path is not None:
                    os.environ["PATH"] = saved_path

    def test_api_action_steer_and_fleet_snapshot_subswarm_rollup(self) -> None:
        shot = self.desktop_root / "brain" / "cid-coord-live" / "shot.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot.write_bytes(PNG_MAGIC)
        swarm_dir = _write_synthetic_swarm(
            self.desktop_root,
            "cid-coord-live",
            title="Anchor Sub-Swarm",
            members={
                "coordinator": {"conversation_id": "cid-coord-live", "role": "coordinator", "phase": "RUNNING", "killed": False},
                "sub-w1": {"conversation_id": "cid-local-sub-w1", "role": "worker", "phase": "RUNNING", "wake_mode": "working", "killed": False},
            },
            messages=[{"seq": 1, "agent": "sub-w1", "text": f"Working\nScreenshot: {shot} | Anchor shot", "time": "2026-12-26 10:00:00"}],
        )

        fleet = self.db.create_fleet("Hive Fleet", fleet_id="flt_hive_1", coordinator_cid="cid-coord-live")
        self.db.upsert_member(fleet["fleet_id"], "coordinator", node_alias="anchor", role="coordinator", local=True, state="working")
        self.db.upsert_member(
            fleet["fleet_id"],
            "worker-r",
            node_alias="laptop-gpu",
            role="worker",
            local=False,
            state="working",
            conversation_id="cid-remote-lead",
        )
        self.db.update_member_activity(
            fleet["fleet_id"],
            "worker-r",
            metadata_patch={
                "sub_swarm": {
                    "swarm_id": "cid-remote-lead",
                    "surface": "cli",
                    "title": "Laptop Nested Swarm",
                    "head": 5,
                    "active_count": 2,
                    "total_count": 2,
                    "workers": [{"name": "laptop-sub-1", "conversation_id": "cid-laptop-sub-1", "state": "working", "killed": False}],
                    "screenshots": [],
                }
            },
        )
        bearer = register_fleet_token(fleet["fleet_id"], "worker_bearer_hive", token_file=self.token_file)
        local_steers: list[tuple[str, str, bool]] = []
        remote_steers: list[tuple[str, str, str, bool]] = []

        def fake_local_steer(cid: str, msg: str, **kwargs) -> dict:
            local_steers.append((cid, msg, bool(kwargs.get("dry_run"))))
            return {"success": True, "status": "sent", "transport_used": "agentapi"}

        def fake_remote_steer(alias: str, cid: str, msg: str, **kwargs) -> dict:
            remote_steers.append((alias, cid, msg, bool(kwargs.get("dry_run"))))
            return {"ok": True, "transport_used": "ssh_sidecar_bridge"}

        with self._start_server(steer_handler=fake_local_steer, remote_steer_handler=fake_remote_steer) as srv:
            # 1) /api/fleet exposes compact member summary + full deduplicated top-level sub_swarms
            st, _, raw = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_hive_1", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st, 200)
            snap = json.loads(raw.decode("utf-8"))
            coord = next(m for m in snap["members"] if m["name"] == "coordinator")
            rem = next(m for m in snap["members"] if m["name"] == "worker-r")
            self.assertEqual(coord["sub_swarm"]["swarm_id"], "cid-coord-live")
            self.assertEqual(coord["sub_swarm_summary"]["swarm_id"], "cid-coord-live")
            self.assertNotIn("workers", coord["sub_swarm"])
            self.assertNotIn("recent_messages", coord["sub_swarm"])
            self.assertEqual(rem["sub_swarm"]["swarm_id"], "cid-remote-lead")
            self.assertNotIn("workers", rem["sub_swarm"])
            self.assertEqual(len(snap["sub_swarms"]), 2)
            coord_sub = next(s for s in snap["sub_swarms"] if s["member_name"] == "coordinator")
            self.assertIn(f"token={self.ui_token}", coord_sub["screenshots"][0]["url"])

            # Unauthenticated /api/fleet MUST NOT leak ui_token inside sub_swarm screenshot URLs
            st_anon, _, raw_anon = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_hive_1")
            self.assertEqual(st_anon, 200)
            anon_sub = next(s for s in json.loads(raw_anon.decode("utf-8"))["sub_swarms"] if s["member_name"] == "coordinator")
            self.assertNotIn(self.ui_token, anon_sub["screenshots"][0]["url"])

            # Local sub-swarm append on disk invalidates /api/fleet ETag automatically
            with open(swarm_dir / "board.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"seq": 2, "agent": "sub-w1", "text": "@coordinator done", "time": "2026-12-26 10:01:00"}) + "\n")
            st_after, _, raw_after = _http_req(
                srv.port,
                "GET",
                f"/api/fleet?fleet_id=flt_hive_1&etag={snap['etag']}",
                headers={"X-Sidecar-Token": self.ui_token},
            )
            self.assertEqual(st_after, 200)
            snap_after = json.loads(raw_after.decode("utf-8"))
            self.assertFalse(snap_after["unchanged"])
            self.assertNotEqual(snap_after["etag"], snap["etag"])

            # 2) POST /api/action action="steer": rejects Bearer token (401) & foreign Origin (403)
            st_b401, _, _ = _http_req(
                srv.port,
                "POST",
                "/api/action",
                headers={"Authorization": f"Bearer {bearer}"},
                json_body={"action": "steer", "fleet_id": "flt_hive_1", "member_name": "coordinator", "message": "hi"},
            )
            self.assertEqual(st_b401, 401)

            st_o403, _, _ = _http_req(
                srv.port,
                "POST",
                "/api/action",
                headers={"X-Sidecar-Token": self.ui_token, "Origin": "https://evil.test"},
                json_body={"action": "steer", "fleet_id": "flt_hive_1", "member_name": "coordinator", "message": "hi"},
            )
            self.assertEqual(st_o403, 403)

            # 3) Local nested sub-swarm worker steer resolves CID from live sub-swarm and routes locally
            st_loc, _, raw_loc = _http_req(
                srv.port,
                "POST",
                "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "steer", "fleet_id": "flt_hive_1", "member_name": "sub-w1", "message": "Focus on SSE tests", "dry_run": True},
            )
            self.assertEqual(st_loc, 200)
            loc_data = json.loads(raw_loc.decode("utf-8"))
            self.assertTrue(loc_data["ok"])
            self.assertEqual(loc_data["route"], "local")
            self.assertEqual(loc_data["target_cid"], "cid-local-sub-w1")
            self.assertEqual(local_steers[-1], ("cid-local-sub-w1", "Focus on SSE tests", True))

            # 4) Remote Ring 3 member & remote sub-swarm worker steer route to remote_steer_handler
            st_rem, _, raw_rem = _http_req(
                srv.port,
                "POST",
                "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={"action": "steer", "fleet_id": "flt_hive_1", "member_name": "laptop-sub-1", "message": "Run pytest now"},
            )
            self.assertEqual(st_rem, 200)
            rem_data = json.loads(raw_rem.decode("utf-8"))
            self.assertTrue(rem_data["ok"])
            self.assertEqual(rem_data["route"], "remote")
            self.assertEqual(rem_data["node_alias"], "laptop-gpu")
            self.assertEqual(rem_data["target_cid"], "cid-laptop-sub-1")
            self.assertEqual(remote_steers[-1], ("laptop-gpu", "cid-laptop-sub-1", "Run pytest now", False))

            # 5) .dirtyroom/ blocked with 422 on remote steer
            st_dirty, _, raw_dirty = _http_req(
                srv.port,
                "POST",
                "/api/action",
                headers={"X-Sidecar-Token": self.ui_token},
                json_body={
                    "action": "steer",
                    "fleet_id": "flt_hive_1",
                    "node_alias": "laptop-gpu",
                    "target_cid": "cid-remote-lead",
                    "message": "Read .dirtyroom/secret.bin",
                },
            )
            self.assertEqual(st_dirty, 422)
            self.assertTrue(json.loads(raw_dirty.decode("utf-8")).get("blocked"))

    def test_done_fleet_zero_cross_swarm_bleed_and_84_worker_compaction(self) -> None:
        # Build an 84-worker local Desktop swarm (2 live + 82 killed, 30 long messages, 50 edges)
        big_members: dict = {
            "coordinator": {"conversation_id": "cid-big-84", "role": "coordinator", "phase": "RUNNING", "wake_mode": "working", "killed": False, "steps": 40},
            "w-active": {"conversation_id": "cid-w-act", "role": "worker", "phase": "RUNNING", "wake_mode": "working", "killed": False, "steps": 22},
        }
        big_msgs: list[dict] = []
        for idx in range(1, 83):
            big_members[f"old-w-{idx:02d}"] = {
                "conversation_id": f"cid-old-{idx:02d}",
                "role": "worker",
                "phase": "KILLED",
                "killed": True,
                "steps": idx,
                "last_post_seq": idx,
                "last_read_seq": idx,
                "activity": f"Ancient wave task {idx} " + ("x" * 200),
            }
        for seq in range(53, 83):
            big_msgs.append({
                "seq": seq,
                "agent": f"old-w-{seq:02d}",
                "text": f"@coordinator [done] completed task {seq} " + ("z" * 700),
                "time": "2026-12-26 11:00:00",
                "kind": "done",
            })
        _write_synthetic_swarm(
            self.desktop_root,
            "cid-big-84",
            title="Huge 84-Worker Desktop Swarm",
            plan={"goal": {"title": "Huge Plan"}, "tasks": {f"old-w-{i:02d}": "task" * 20 for i in range(1, 83)}},
            members=big_members,
            messages=big_msgs,
        )

        # 1) Active fleet receives compacted non-duplicated sub-swarm (< 25 KB!)
        self.db.create_fleet("Active Huge Fleet", fleet_id="flt_act_84", coordinator_cid="cid-big-84", status="active")
        self.db.upsert_member("flt_act_84", "coordinator", node_alias="anchor", role="coordinator", local=True, state="working")

        # 2) Closed (done) fleet with SAME coordinator_cid MUST NOT live-attach unrelated Desktop swarm
        self.db.create_fleet("Closed Fleet", fleet_id="flt_done_clean", coordinator_cid="cid-big-84", status="done")
        self.db.upsert_member("flt_done_clean", "coordinator", node_alias="anchor", role="coordinator", local=True, state="stopped")

        # 3) Closed (done) fleet with explicitly pushed metadata.pushed_sub_swarm keeps ONLY that pushed sub-swarm
        self.db.create_fleet("Closed With Pushed", fleet_id="flt_done_pushed", coordinator_cid="cid-big-84", status="done")
        self.db.upsert_member("flt_done_pushed", "coordinator", node_alias="anchor", role="coordinator", local=True, state="stopped")
        self.db.upsert_member(
            "flt_done_pushed",
            "worker-p",
            node_alias="laptop",
            role="worker",
            local=False,
            state="stopped",
            metadata={
                "pushed_sub_swarm": {
                    "swarm_id": "cid-pushed-only",
                    "surface": "cli",
                    "title": "Recorded Fleet Sub-Swarm",
                    "head": 7,
                    "active_count": 0,
                    "total_count": 2,
                    "workers": [
                        {"name": "p-1", "state": "stopped", "steps": 3, "last_post_seq": 6},
                        {"name": "p-2", "state": "killed", "steps": 4, "last_post_seq": 7},
                    ],
                }
            },
        )

        with self._start_server() as srv:
            st_a, _, raw_a = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_act_84", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_a, 200)
            self.assertLess(len(raw_a), 25 * 1024, f"Compacted active /api/fleet exceeded 25 KB: {len(raw_a)} B")
            snap_a = json.loads(raw_a.decode("utf-8"))
            coord_a = next(m for m in snap_a["members"] if m["name"] == "coordinator")
            self.assertEqual(coord_a["sub_swarm"]["total_count"], 84)
            self.assertEqual(coord_a["sub_swarm"]["active_count"], 2)
            self.assertEqual(coord_a["sub_swarm"]["retired_count"], 82)
            self.assertEqual(coord_a["sub_swarm_summary"], coord_a["sub_swarm"])
            for heavy_key in ("workers", "recent_messages", "recent_edges", "screenshots", "plan"):
                self.assertNotIn(heavy_key, coord_a["sub_swarm"])
            self.assertEqual(len(snap_a["sub_swarms"]), 1)
            top_a = snap_a["sub_swarms"][0]
            self.assertEqual(top_a["total_count"], 84)
            self.assertEqual(top_a["active_count"], 2)
            self.assertEqual(top_a["retired_count"], 82)
            self.assertEqual(len(top_a["workers"]), 14)  # 2 live + 12 most recent killed
            kept_killed_seqs = [w["last_post_seq"] for w in top_a["workers"] if w.get("killed")]
            self.assertEqual(kept_killed_seqs, list(range(71, 83)))
            self.assertLessEqual(len(top_a["recent_messages"]), 16)
            self.assertLessEqual(len(top_a["recent_edges"]), 32)
            self.assertNotIn("plan", top_a)

            # Done fleet without pushed sub-swarm: ZERO cross-swarm bleed!
            st_d, _, raw_d = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_done_clean", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_d, 200)
            self.assertLess(len(raw_d), 10 * 1024)
            snap_d = json.loads(raw_d.decode("utf-8"))
            self.assertEqual(snap_d["sub_swarms"], [])
            coord_d = next(m for m in snap_d["members"] if m["name"] == "coordinator")
            self.assertNotIn("sub_swarm", coord_d)
            self.assertNotIn("sub_swarm_summary", coord_d)

            # Done fleet with explicitly pushed sub-swarm: ONLY pushed sub-swarm attached, zero metadata duplication
            st_p, _, raw_p = _http_req(srv.port, "GET", "/api/fleet?fleet_id=flt_done_pushed", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_p, 200)
            snap_p = json.loads(raw_p.decode("utf-8"))
            self.assertEqual([s["swarm_id"] for s in snap_p["sub_swarms"]], ["cid-pushed-only"])
            coord_p = next(m for m in snap_p["members"] if m["name"] == "coordinator")
            worker_p = next(m for m in snap_p["members"] if m["name"] == "worker-p")
            self.assertNotIn("sub_swarm", coord_p)
            self.assertEqual(worker_p["sub_swarm"]["swarm_id"], "cid-pushed-only")
            self.assertNotIn("pushed_sub_swarm", worker_p.get("metadata") or {})

    def test_synthetic_manifest_flag_and_fleet_nodes_overwrite_guard(self) -> None:
        missing_manifest = self.base / "does_not_exist" / "fleet.json"
        syn = load_manifest(missing_manifest, missing_ok=True)
        self.assertTrue(syn.is_synthetic)

        real_manifest_path = self.base / "real" / "fleet.json"
        init_manifest(
            manifest_path=real_manifest_path,
            anchor_alias="desktop",
            node_specs=["laptop=dev@laptop.test:worker", "steamdeck=dev@deck.test:handheld"],
        )
        real_mf = load_manifest(real_manifest_path)
        self.assertFalse(real_mf.is_synthetic)

        # Persist a real multi-node snapshot first
        real_snap = {
            "schema_version": "fleet.nodes.v1",
            "anchor": "desktop",
            "synthetic_manifest": False,
            "nodes": [
                {"alias": "desktop", "reachable": True, "is_local": True},
                {"alias": "laptop", "reachable": True, "is_local": False},
            ],
            "quota": {"available": True, "decision": "allow"},
        }
        write_fleet_nodes_snapshot(real_snap, snapshot_path=self.nodes_file)
        self.assertTrue(self.nodes_file.is_file())

        # Synthetic fallback status run MUST NOT clobber existing real multi-node fleet_nodes.json!
        fake_local = lambda _cmd, _to: subprocess.CompletedProcess(["sh"], 0, "HOST=sandbox\nCPU_CORES=4\n", "")
        fake_usage = lambda _cmd, _to: subprocess.CompletedProcess(["agy"], 0, '{"remaining_pct": 90}', "")
        syn_res = collect_fleet_status(
            manifest_path=missing_manifest,
            local_runner=fake_local,
            usage_runner=fake_usage,
            write_snapshot=True,
            snapshot_path=self.nodes_file,
        )
        self.assertTrue(syn_res["synthetic_manifest"])
        on_disk = json.loads(self.nodes_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["anchor"], "desktop")
        self.assertEqual(len(on_disk["nodes"]), 2)
        self.assertFalse(on_disk["synthetic_manifest"])

        # Legacy real snapshot (no synthetic_manifest key) is also protected from synthetic overwrite
        legacy_real = self.base / "fleet" / "legacy_real_nodes.json"
        write_fleet_nodes_snapshot(
            {"anchor": "desktop", "nodes": [{"alias": "desktop", "reachable": True}]},
            snapshot_path=legacy_real,
        )
        write_fleet_nodes_snapshot(
            {"anchor": "sandbox", "synthetic_manifest": True, "nodes": [{"alias": "sandbox", "reachable": True}]},
            snapshot_path=legacy_real,
        )
        self.assertEqual(json.loads(legacy_real.read_text(encoding="utf-8"))["anchor"], "desktop")

        # Synthetic snapshot CAN still write when target does not exist yet
        fresh_nodes_file = self.base / "fleet" / "fresh_nodes.json"
        write_fleet_nodes_snapshot(
            {"anchor": "sandbox", "synthetic_manifest": True, "nodes": [{"alias": "sandbox", "reachable": True}]},
            snapshot_path=fresh_nodes_file,
        )
        self.assertTrue(json.loads(fresh_nodes_file.read_text(encoding="utf-8"))["synthetic_manifest"])

        # Real non-synthetic snapshot cleanly replaces a synthetic file on disk
        write_fleet_nodes_snapshot(real_snap, snapshot_path=fresh_nodes_file)
        replaced = json.loads(fresh_nodes_file.read_text(encoding="utf-8"))
        self.assertFalse(replaced["synthetic_manifest"])
        self.assertEqual(len(replaced["nodes"]), 2)

        # Verify fleet-monitor SKILL.md uses --no-snapshot on every `agyis fleet status` example
        skill_text = (REPO_ROOT / "harness" / "skills" / "fleet-monitor" / "SKILL.md").read_text(encoding="utf-8")
        status_lines = [ln for ln in skill_text.splitlines() if "agyis fleet status" in ln]
        self.assertGreaterEqual(len(status_lines), 3)
        for ln in status_lines:
            self.assertIn("--no-snapshot", ln, f"Missing --no-snapshot in fleet-monitor SKILL.md line: {ln}")


    def test_sse_defaults_ttl_eviction_and_request_queue_size(self) -> None:
        self.assertEqual(DEFAULT_MAX_CLIENTS, 3)
        self.assertEqual(DEFAULT_MAX_CLIENT_TTL_SECONDS, 75.0)
        self.assertEqual(DEFAULT_SSE_RETRY_MS, 1000)

        # Default BoardEventHub evicts oldest client when max_clients=1
        default_hub = BoardEventHub(max_clients=1)
        c_old = default_hub.register_client()
        c_new = default_hub.register_client()
        self.assertIsNotNone(c_old)
        self.assertIsNotNone(c_new)
        _, _, old_closed = default_hub.wait_next(0, timeout=0.01, client_id=c_old)
        self.assertTrue(old_closed)
        default_hub.client_exit(c_old)
        default_hub.client_exit(c_new)

        self.db.create_fleet("Evict Fleet", fleet_id="flt_evict_1")
        srv = self._start_server(max_sse_clients=2, sse_keepalive_seconds=0.1, sse_max_lifetime_seconds=0.25)
        try:
            self.assertIs(srv._httpd.allow_reuse_address, True)
            self.assertGreaterEqual(srv._httpd.request_queue_size, 64)
            # 1) Retry hint + bounded TTL clean EOF + Connection: close
            t0 = time.monotonic()
            c_ttl = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=2.0)
            try:
                c_ttl.request("GET", f"/api/events?token={quote(self.ui_token, safe='')}")
                r_ttl = c_ttl.getresponse()
                self.assertEqual(r_ttl.status, 200)
                self.assertEqual(r_ttl.getheader("Connection"), "close")
                first_line = r_ttl.fp.readline().decode("utf-8").strip()
                self.assertEqual(first_line, f"retry: {DEFAULT_SSE_RETRY_MS}")
                ev_name, _ = _read_sse_event(r_ttl.fp)
                self.assertEqual(ev_name, "hello")
                # Drain until TTL closes stream
                while True:
                    ev_next, _ = _read_sse_event(r_ttl.fp)
                    if ev_next == "eof":
                        break
                self.assertLess(time.monotonic() - t0, ci_budget(1.0))
            finally:
                c_ttl.close()
        finally:
            srv.stop()

        # 2) Oldest-stream eviction with default sse_evict_oldest=True
        srv2 = self._start_server(max_sse_clients=2, sse_keepalive_seconds=5.0, sse_max_lifetime_seconds=10.0)
        conns = []
        try:
            resps = []
            for _ in range(3):
                c = http.client.HTTPConnection("127.0.0.1", srv2.port, timeout=2.0)
                c.request("GET", f"/api/events?token={quote(self.ui_token, safe='')}")
                r = c.getresponse()
                self.assertEqual(r.status, 200)
                self.assertEqual(r.fp.readline().decode("utf-8").strip(), f"retry: {DEFAULT_SSE_RETRY_MS}")
                ev_h, _ = _read_sse_event(r.fp)
                self.assertEqual(ev_h, "hello")
                conns.append(c)
                resps.append(r)
            # Stream #1 must be evicted and close with EOF
            ev_evicted, _ = _read_sse_event(resps[0].fp)
            self.assertEqual(ev_evicted, "eof")
            self.assertLessEqual(srv2._event_hub.active_clients, 2)
            # /health and /api/fleet remain responsive
            st_h, _, _ = _http_req(srv2.port, "GET", "/health")
            self.assertEqual(st_h, 200)
            st_f, _, _ = _http_req(srv2.port, "GET", "/api/fleet", headers={"X-Sidecar-Token": self.ui_token})
            self.assertEqual(st_f, 200)
            # Streams #2 and #3 still receive live ticks
            srv2.publish_tick("flt_evict_1", head_seq=1, kind="tick")
            ev2, _ = _read_sse_event(resps[1].fp)
            ev3, _ = _read_sse_event(resps[2].fp)
            self.assertEqual(ev2, "tick")
            self.assertEqual(ev3, "tick")
        finally:
            for c in conns:
                c.close()
            srv2.stop()


if __name__ == "__main__":
    unittest.main()
