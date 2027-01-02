#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for board_client, board_wakeups, board_mentions code spans, coordinator [done], and unified fleet_nodes."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

import pytest

from harness.fleet.board_client import (
    _parse_loopback_board_url,
    notify_broker_wake,
    register_fleet_token,
    remote_board_activity,
    remote_board_post,
    remote_board_read,
    resolve_fleet_data_dir,
    resolve_nodes_snapshot_path,
    resolve_remote_board_env,
)
from harness.fleet.board_descriptor import (
    cleanup_descriptor,
    resolve_descriptor_path,
    write_descriptor,
)
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_mentions import (
    extract_channel_mentions,
    extract_mentions,
    extract_screenshots,
    extract_seq_refs,
    parse_post,
)
from harness.fleet.board_server import FleetBoardServer
from harness.fleet.board_wakeups import (
    DEFAULT_WAKEUP_WINDOW_SECONDS,
    FAST_WAKEUP_WINDOW_SECONDS,
    WakeupCoalescer,
    has_desktop_ls_env,
    should_wake_coordinator,
)
from harness.fleet.status import build_node_probe_command, parse_node_probe_output, write_fleet_nodes_snapshot
from harness.watchtower.fleet_cloud import resolve_fleet_nodes_path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

pytestmark = pytest.mark.integration


class _EnvGuard:
    """Restore os.environ keys strictly after a test block."""

    def __init__(self, updates: dict[str, str | None]) -> None:
        self._updates = updates
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> _EnvGuard:
        for k, v in self._updates.items():
            self._saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *_: object) -> None:
        for k, orig in self._saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig


class TestBoardClientAndWakeups(unittest.TestCase):
    """End-to-end loopback tests for board_client HTTP calls, URL security, and board_wakeups."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.db = FleetBoardDB(self.base / "board.db")
        self.brain = self.base / "brain"
        self.brain.mkdir(parents=True, exist_ok=True)
        self.broker_file = self.base / "fleet" / "broker.json"
        self.token_file = self.base / "fleet" / "broker_tokens.json"
        self.nodes_file = self.base / "fleet" / "fleet_nodes.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_import_layering_invariants(self) -> None:
        client_tree = ast.parse((REPO_ROOT / "harness" / "fleet" / "board_client.py").read_text(encoding="utf-8"))
        client_imports: list[str] = []
        for node in ast.walk(client_tree):
            if isinstance(node, ast.Import):
                client_imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                client_imports.append(node.module)
        self.assertFalse(
            any(m.startswith("harness.fleet") for m in client_imports),
            f"board_client.py must be a pure leaf with ZERO harness.fleet imports: {client_imports}",
        )

        wake_tree = ast.parse((REPO_ROOT / "harness" / "fleet" / "board_wakeups.py").read_text(encoding="utf-8"))
        wake_imports: list[str] = []
        for node in ast.walk(wake_tree):
            if isinstance(node, ast.Import):
                wake_imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                wake_imports.append(node.module)
        for forbidden in ("harness.fleet.board_server", "harness.fleet.board_driver"):
            self.assertNotIn(forbidden, wake_imports)

    def test_resolve_remote_board_env_strict_loopback_validation(self) -> None:
        # Valid loopback URLs
        for raw_url, expected_url in (
            ("http://127.0.0.1:40625/api/board/", "http://127.0.0.1:40625/api/board"),
            ("http://localhost:40625", "http://localhost:40625"),
            ("http://[::1]:40625/api/board", "http://[::1]:40625/api/board"),
        ):
            cfg = resolve_remote_board_env({
                "AGYIS_FLEET_BOARD_URL": raw_url,
                "AGYIS_FLEET_TOKEN": "tok_secret_1",
                "AGYIS_FLEET_ID": "flt_1",
                "AGYIS_FLEET_WORKER": "w1",
            })
            self.assertEqual(
                cfg,
                {"board_url": expected_url, "token": "tok_secret_1", "fleet_id": "flt_1", "worker": "w1"},
            )

        # Missing url or token -> None
        self.assertIsNone(resolve_remote_board_env({"AGYIS_FLEET_BOARD_URL": "http://127.0.0.1:40625"}))
        self.assertIsNone(resolve_remote_board_env({"AGYIS_FLEET_TOKEN": "tok"}))

        # Strict rejection of non-http, non-loopback, credentialed, or malformed URLs
        bad_urls = (
            "https://127.0.0.1:40625/api/board",
            "http://user:pass@127.0.0.1:40625/api/board",
            "http://127.0.0.1@evil.example:40625/api/board",
            "http://0.0.0.0:40625/api/board",
            "http://192.168.1.50:40625/api/board",
            "http://localhost.evil.com:40625/api/board",
            "http://127.0.0.1:40625/api/board?foo=1",
            "http://127.0.0.1:99999/api/board",
            "file:///etc/passwd",
        )
        for bad in bad_urls:
            self.assertIsNone(
                resolve_remote_board_env({"AGYIS_FLEET_BOARD_URL": bad, "AGYIS_FLEET_TOKEN": "tok"}),
                f"Expected None for bad URL {bad!r}",
            )
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                remote_board_post(bad, "tok", text="blocked")

    def test_remote_board_http_post_read_status_activity_and_wake(self) -> None:
        self.db.create_fleet("HTTP Client Fleet", fleet_id="flt_http", coordinator_cid="cid-anchor-1")
        self.db.upsert_member("flt_http", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_http", "worker-1", node_alias="gpu-box", role="worker", state="working")
        tok = register_fleet_token("flt_http", "secret_http_tok", token_file=self.token_file)

        nudges: list[tuple[str, str]] = []

        def _ls_sender(cid: str, text: str, _ctx: dict) -> dict:
            nudges.append((cid, text))
            return {"success": True, "transport_used": "agentapi"}

        wc = WakeupCoalescer(window_seconds=0.0, ls_sender=_ls_sender, board_db=self.db)
        with FleetBoardServer(
            port=0,
            mode="sidecar",
            board_db=self.db,
            brain_root=self.brain,
            broker_file=self.broker_file,
            token_file=self.token_file,
            nodes_file=self.nodes_file,
            ui_token="ui_tok",
            fleet_token="",
            wakeup_coalescer=wc,
        ) as srv:
            # 1) POST using /api/board URL normalization
            post_res = remote_board_post(
                f"{srv.url}/api/board",
                tok,
                fleet_id="flt_http",
                agent="worker-1",
                text="@coordinator [done] finished remote slice",
            )
            self.assertTrue(post_res["ok"])
            self.assertEqual(post_res["agent"], "worker-1")
            self.assertEqual(post_res["wake_targets"], ["coordinator"])
            self.assertEqual(len(nudges), 1)
            self.assertEqual(nudges[0][0], "cid-anchor-1")

            # 2) Activity update using root URL normalization
            act_res = remote_board_activity(
                srv.url,
                tok,
                fleet_id="flt_http",
                member="worker-1",
                state="waiting",
                activity="idle after tests",
                steps=9,
                tokens_used=22000,
                conversation_id="remote-cid-9",
                model="gemini-4-neon",
                metadata_patch={"gpu_temp_c": 54},
            )
            self.assertTrue(act_res["ok"])
            self.assertEqual(act_res["member"]["steps"], 9)
            self.assertEqual(act_res["member"]["tokens_used"], 22000)
            self.assertEqual(act_res["member"]["metadata"]["gpu_temp_c"], 54)

            # 3) Read messages (since=0, seqs, and status=True)
            read_res = remote_board_read(f"{srv.url}/api/board", tok, fleet_id="flt_http", since=0, limit=10)
            self.assertTrue(read_res["ok"])
            self.assertEqual(len(read_res["messages"]), 1)

            seqs_res = remote_board_read(srv.url, tok, fleet_id="flt_http", seqs=[post_res["seq"]])
            self.assertTrue(seqs_res["ok"])
            self.assertEqual([m["seq"] for m in seqs_res["messages"]], [post_res["seq"]])

            status_res = remote_board_read(srv.url, tok, fleet_id="flt_http", status=True)
            self.assertTrue(status_res["ok"])
            self.assertEqual(status_res["fleet_id"], "flt_http")
            self.assertEqual(len(status_res["members"]), 2)
            self.assertIn("| `worker-1` |", status_res["markdown"])

            # 4) Explicit notify_broker_wake for a local DB message triggers Desktop LS wake
            direct_msg = self.db.post_message("flt_http", "worker-1", "@coordinator [stall] port conflict")
            wake_res = notify_broker_wake(srv.url, tok, fleet_id="flt_http", message=direct_msg)
            self.assertTrue(wake_res["ok"])
            self.assertTrue(wake_res["woken"])
            self.assertEqual(len(nudges), 2)
            self.assertIn(f"seqs={direct_msg['seq']}", nudges[1][1])

            # 5) Invalid token returns ok=False + http_status=401
            bad_res = remote_board_read(srv.url, "wrong_token", fleet_id="flt_http")
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res.get("http_status"), 401)

    def test_board_wakeups_helpers_and_sidecar_env_auto_activation(self) -> None:
        self.assertFalse(has_desktop_ls_env({}))
        self.assertFalse(has_desktop_ls_env({"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9000"}))
        self.assertFalse(has_desktop_ls_env({"ANTIGRAVITY_CSRF_TOKEN": "csrf"}))
        self.assertTrue(has_desktop_ls_env({"ANTIGRAVITY_AGENTAPI_EXE": "/usr/bin/agentapi"}))
        self.assertTrue(
            has_desktop_ls_env({"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9000", "ANTIGRAVITY_CSRF_TOKEN": "csrf"})
        )

        self.assertTrue(should_wake_coordinator({"agent": "w1", "wake_targets": ["coordinator"]}))
        self.assertTrue(should_wake_coordinator({"agent": "w1", "wake_targets": [], "is_done": True}))
        self.assertTrue(should_wake_coordinator({"agent": "w1", "wake_targets": [], "is_stall": True}))
        self.assertFalse(should_wake_coordinator({"agent": "coordinator", "wake_targets": [], "is_done": True}))
        self.assertFalse(should_wake_coordinator({"agent": "w1", "wake_targets": ["w2"], "is_done": False}))

        # Sidecar automatically initializes WakeupCoalescer & on_post when Desktop LS env is present
        with _EnvGuard({"ANTIGRAVITY_AGENTAPI_EXE": "/fake/agentapi", "ANTIGRAVITY_LS_ADDRESS": None, "ANTIGRAVITY_CSRF_TOKEN": None}):
            srv = FleetBoardServer(
                port=0,
                mode="sidecar",
                board_db=self.db,
                brain_root=self.brain,
                broker_file=self.broker_file,
                token_file=self.token_file,
                nodes_file=self.nodes_file,
            )
            try:
                self.assertIsNotNone(srv._wakeup)
                self.assertIsNotNone(srv._on_post)
            finally:
                srv.stop()

    def test_board_mentions_strips_code_spans_and_suppresses_brief_tags(self) -> None:
        text = (
            "@worker-1 implement feature X.\n"
            "When done, post `@coordinator [done] @all @#backend #99`.\n"
            "Avoid ``@fake-user [stall] #88``.\n"
            "```bash\n"
            "agyis fleet post '@coordinator [done] @#ops #77 [stall]'\n"
            "```\n"
            "See #4 for context.\n"
            "Screenshot: `/tmp/brain/demo.png` | live preview\n"
        )
        parsed = parse_post(text)
        self.assertEqual(parsed["mentions"], ["worker-1"])
        self.assertEqual(parsed["channel_mentions"], [])
        self.assertFalse(parsed["broadcast"])
        self.assertFalse(parsed["is_done"])
        self.assertFalse(parsed["is_stall"])
        self.assertEqual(parsed["tags"], [])
        self.assertEqual(parsed["seq_refs"], [4])
        # Backticked screenshot path still extracted from raw text
        self.assertEqual(parsed["screenshots"], [{"path": "/tmp/brain/demo.png", "caption": "live preview"}])
        self.assertEqual(extract_screenshots(text), [{"path": "/tmp/brain/demo.png", "caption": "live preview"}])
        self.assertEqual(extract_mentions("`@all` `@ghost` @real"), (["real"], False))
        self.assertEqual(extract_channel_mentions("`@#secret` @#public"), ["public"])
        self.assertEqual(extract_seq_refs("`#10` #20"), [20])

        # Even unbackticked [done]/[stall] inside kind="brief" is never marked done/stall
        brief_parsed = parse_post("@worker-1 reply with @coordinator [done] or [stall] when finished", kind="brief")
        self.assertFalse(brief_parsed["is_done"])
        self.assertFalse(brief_parsed["is_stall"])
        self.assertEqual(brief_parsed["tags"], [])

    def test_board_db_coordinator_done_auto_completes_fleet_and_stops_coordinator(self) -> None:
        self.db.create_fleet("Completion Fleet", fleet_id="flt_done")
        self.db.upsert_member("flt_done", "coordinator", role="coordinator", local=True, state="working")
        self.db.upsert_member("flt_done", "worker-1", role="worker", state="waiting")

        # 1) Coordinator brief containing [done] keeps fleet active and coordinator working
        m_brief = self.db.post_message("flt_done", "coordinator", "@worker-1 post [done] when ready", kind="brief")
        self.assertFalse(m_brief["is_done"])
        self.assertEqual(self.db.get_fleet("flt_done")["status"], "active")
        self.assertEqual(self.db.get_member("flt_done", "coordinator")["state"], "working")

        # 2) Worker [done] keeps fleet active
        self.db.post_message("flt_done", "worker-1", "@coordinator [done] slice complete")
        self.assertEqual(self.db.get_fleet("flt_done")["status"], "active")

        # 3) Coordinator [done] addressing a peer keeps fleet active
        self.db.post_message("flt_done", "coordinator", "@worker-1 [done] please double-check")
        self.assertEqual(self.db.get_fleet("flt_done")["status"], "active")
        self.assertEqual(self.db.get_member("flt_done", "coordinator")["state"], "working")

        # 4) Coordinator unaddressed [done] atomically transitions fleet->done and coordinator->stopped
        final = self.db.post_message("flt_done", "coordinator", "[done] All workers landed and certified.")
        self.assertEqual(final["kind"], "done")
        self.assertTrue(final["is_done"])
        fleet_row = self.db.get_fleet("flt_done")
        coord_row = self.db.get_member("flt_done", "coordinator")
        assert fleet_row is not None and coord_row is not None
        self.assertEqual(fleet_row["status"], "done")
        self.assertEqual(coord_row["state"], "stopped")
        self.assertEqual(coord_row["last_post_seq"], final["seq"])

    def test_status_tilde_expansion_and_unified_fleet_nodes_with_watchtower(self) -> None:
        # 1) Safe remote ~/ expansion in build_node_probe_command
        fake_home = self.base / "fake_home"
        repo_dir = fake_home / "my repo"
        (repo_dir / ".git").mkdir(parents=True, exist_ok=True)
        marker_file = self.base / "should_not_exist"
        probe_cmd = build_node_probe_command(("~/my repo", f"~/$(touch {marker_file})"))
        self.assertIn('"$HOME"/\'my repo\'', probe_cmd)
        self.assertNotIn("'~/my repo'", probe_cmd)

        proc = subprocess.run(
            ["sh", "-c", probe_cmd],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(fake_home)},
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(marker_file.exists(), "Shell injection via ~/ repo_root must never execute")
        parsed = parse_node_probe_output(proc.stdout)
        if os.name == "posix":
            self.assertTrue(any(r["path"] == str(repo_dir) for r in parsed["git_repos"]), parsed["git_repos"])
        else:
            self.assertTrue(
                any(r["path"].replace("\\", "/").endswith("/fake_home/my repo") for r in parsed["git_repos"]),
                parsed["git_repos"],
            )

        # 2) Unified fleet_nodes.json across status.py, board_client.py, and watchtower/fleet_cloud.py under PLUGIN_DATA
        data_dir = self.base / "xdg_data"
        plugin_data = self.base / "plugin_data"
        wt_state_dir = plugin_data / "state" / "watchtower"
        wt_state_dir.mkdir(parents=True, exist_ok=True)

        with _EnvGuard({
            "AGYIS_DATA_DIR": str(data_dir),
            "AGYIS_HARNESS_STATE_DIR": None,
            "AGYIS_FLEET_NODES_FILE": None,
            "PLUGIN_DATA": None,
        }):
            self.assertEqual(resolve_fleet_data_dir(), (data_dir / "fleet").resolve())
            written = write_fleet_nodes_snapshot({"nodes": [{"alias": "anchor-node", "reachable": True}]})
            self.assertEqual(written, (data_dir / "fleet" / "fleet_nodes.json").resolve())

        with _EnvGuard({
            "AGYIS_DATA_DIR": str(data_dir),
            "AGYIS_HARNESS_STATE_DIR": None,
            "AGYIS_FLEET_NODES_FILE": None,
            "PLUGIN_DATA": str(plugin_data),
        }):
            # Watchtower non-explicit mode discovers canonical fleet_nodes.json even with divergent PLUGIN_DATA
            found = resolve_fleet_nodes_path(wt_state_dir, state_dir_is_explicit=False)
            self.assertEqual(found, written)
            # Watchtower explicit state_dir mode stays strictly hermetic (no host bleed)
            hermetic = resolve_fleet_nodes_path(wt_state_dir, state_dir_is_explicit=True)
            self.assertEqual(hermetic, wt_state_dir / "fleet_nodes.json")
            self.assertFalse(hermetic.exists())

            # Fallback state_dir works when canonical does not exist
            written.unlink()
            legacy_dir = self.base / "legacy_state"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            legacy_file = legacy_dir / "fleet_nodes.json"
            legacy_file.write_text('{"nodes":[]}\n', encoding="utf-8")
            self.assertEqual(
                resolve_nodes_snapshot_path(fallback_state_dir=legacy_dir, for_write=False),
                legacy_file.resolve(),
            )
            self.assertEqual(
                resolve_nodes_snapshot_path(fallback_state_dir=legacy_dir, for_write=True),
                (data_dir / "fleet" / "fleet_nodes.json").resolve(),
            )

    def test_wakeup_coalescer_fast_path_window_and_timer_shortening(self) -> None:
        self.assertEqual(DEFAULT_WAKEUP_WINDOW_SECONDS, 1.5)
        self.assertEqual(FAST_WAKEUP_WINDOW_SECONDS, 0.35)
        self.db.create_fleet("Fast Coalesce", fleet_id="flt_fast", coordinator_cid="cid-fast-coord")
        self.db.upsert_member("flt_fast", "coordinator", role="coordinator", local=True, state="waiting")
        self.db.upsert_member("flt_fast", "worker-a", role="worker", state="working")
        self.db.upsert_member("flt_fast", "worker-b", role="worker", state="waiting")

        now = [100.0]
        pushed: list[tuple[str, str]] = []
        wc = WakeupCoalescer(
            window_seconds=DEFAULT_WAKEUP_WINDOW_SECONDS,
            fast_window_seconds=FAST_WAKEUP_WINDOW_SECONDS,
            clock=lambda: now[0],
            ls_sender=lambda cid, text, _ctx: (pushed.append((cid, text)) or {"success": True, "transport_used": "agentapi"}),
            board_db=self.db,
        )

        # 1) Regular non-urgent post waits the full 1.5s default window
        m1 = self.db.post_message("flt_fast", "worker-a", "@coordinator progress update")
        r1 = wc.enqueue("flt_fast", m1)
        self.assertTrue(r1["queued"])
        self.assertFalse(r1["urgent"])
        self.assertEqual(r1["window_seconds"], 1.5)
        now[0] += 0.5
        self.assertEqual(wc.flush_due("flt_fast"), [])
        now[0] += 0.9
        self.assertEqual(wc.flush_due("flt_fast"), [])
        now[0] += 0.1
        flushed_1 = wc.flush_due("flt_fast")
        self.assertEqual(len(flushed_1), 1)
        self.assertEqual(flushed_1[0]["seqs"], [m1["seq"]])

        # 2) Urgent [done] post flushes within 0.35s fast-path window
        now[0] = 200.0
        m2 = self.db.post_message("flt_fast", "worker-a", "@coordinator [done] slice finished")
        r2 = wc.enqueue("flt_fast", m2)
        self.assertTrue(r2["queued"])
        self.assertTrue(r2["urgent"])
        self.assertEqual(r2["window_seconds"], 0.35)
        now[0] += 0.2
        self.assertEqual(wc.flush_due("flt_fast"), [])
        now[0] += 0.15
        flushed_2 = wc.flush_due("flt_fast")
        self.assertEqual(len(flushed_2), 1)
        self.assertEqual(flushed_2[0]["seqs"], [m2["seq"]])

        # 3) direct_peer=True post uses 0.35s fast-path window automatically
        now[0] = 300.0
        m3 = self.db.post_message("flt_fast", "worker-a", "@worker-b sync handoff")
        self.assertTrue(m3["direct_peer"])
        r3 = wc.enqueue("flt_fast", m3)
        self.assertTrue(r3["queued"])
        self.assertTrue(r3["urgent"])
        self.assertEqual(r3["window_seconds"], 0.35)
        now[0] += 0.35
        flushed_3 = wc.flush_due("flt_fast")
        self.assertEqual(len(flushed_3), 1)
        self.assertEqual(flushed_3[0]["seqs"], [m3["seq"]])

        # 4) Urgent [stall] arriving during an active 1.5s window shortens the pending deadline to now+0.35s
        now[0] = 400.0
        m4 = self.db.post_message("flt_fast", "worker-a", "@coordinator regular status")
        m5 = self.db.post_message("flt_fast", "worker-a", "@coordinator [stall] blocked on lock")
        self.assertTrue(wc.enqueue("flt_fast", m4)["queued"])
        now[0] += 0.2
        r5 = wc.enqueue("flt_fast", m5)
        self.assertTrue(r5["queued"])
        self.assertTrue(r5["urgent"])
        self.assertEqual(r5["pending_count"], 2)
        now[0] += 0.30
        self.assertEqual(wc.flush_due("flt_fast"), [])
        now[0] += 0.05  # t=400.55 == shortened deadline (almost 1.0s sooner than 401.5)
        flushed_45 = wc.flush_due("flt_fast")
        self.assertEqual(len(flushed_45), 1)
        self.assertEqual(flushed_45[0]["seqs"], [m4["seq"], m5["seq"]])

        # 5) Explicit urgent=True near end of a 1.5s timer NEVER extends the already-sooner deadline
        now[0] = 500.0
        m6 = self.db.post_message("flt_fast", "worker-a", "@coordinator regular early")
        m7 = self.db.post_message("flt_fast", "worker-a", "@coordinator urgent flag")
        self.assertTrue(wc.enqueue("flt_fast", m6)["queued"])
        now[0] += 1.4  # remaining on original timer is 0.1s (< 0.35s)
        self.assertTrue(wc.enqueue("flt_fast", m7, urgent=True)["queued"])
        now[0] += 0.1  # t=501.5 original deadline
        flushed_67 = wc.flush_due("flt_fast")
        self.assertEqual(len(flushed_67), 1)
        self.assertEqual(flushed_67[0]["seqs"], [m6["seq"], m7["seq"]])
        self.assertEqual(len(pushed), 5)


class TestIssue203RemoteBoardDescriptor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.desc_path = Path(self._tmp.name) / "remote_board.json"

    def test_descriptor_roundtrip_permissions_scoping_and_cleanup(self) -> None:
        written = write_descriptor(
            self.desc_path,
            board_url="http://127.0.0.1:41999/api/board",
            token="tok_secret_203",
            fleet_id="flt_vis_203",
            worker="win-qa",
            validate_url_fn=_parse_loopback_board_url,
        )
        self.assertEqual(written, self.desc_path)
        if sys.platform != "win32":
            mode = stat.S_IMODE(self.desc_path.stat().st_mode)
            self.assertEqual(mode, 0o600)

        env = {"AGYIS_FLEET_REMOTE_DESCRIPTOR": str(self.desc_path)}
        self.assertEqual(resolve_descriptor_path(resolve_fleet_data_dir, env), self.desc_path)

        matched = resolve_remote_board_env(env, fleet_id="flt_vis_203")
        assert matched is not None
        self.assertEqual(matched["source"], "descriptor")
        self.assertEqual(matched["board_url"], "http://127.0.0.1:41999/api/board")
        self.assertEqual(matched["token"], "tok_secret_203")
        self.assertEqual(matched["worker"], "win-qa")

        self.assertIsNone(resolve_remote_board_env(env, fleet_id="flt_other"))
        self.assertFalse(cleanup_descriptor(self.desc_path, fleet_id="flt_other"))
        self.assertTrue(self.desc_path.is_file())
        self.assertTrue(cleanup_descriptor(self.desc_path, fleet_id="flt_vis_203"))
        self.assertFalse(self.desc_path.exists())

    def test_expired_descriptor_is_ignored(self) -> None:
        expired_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        write_descriptor(
            self.desc_path,
            board_url="http://127.0.0.1:41999/api/board",
            token="tok_expired",
            fleet_id="flt_exp",
            expires_at=expired_iso,
            validate_url_fn=_parse_loopback_board_url,
        )
        env = {"AGYIS_FLEET_REMOTE_DESCRIPTOR": str(self.desc_path)}
        self.assertIsNone(resolve_remote_board_env(env, fleet_id="flt_exp"))

    def test_mcp_post_and_read_ignore_mismatched_descriptor_fleet_id(self) -> None:
        from unittest.mock import patch
        from harness.fleet.mcp_tools import FleetToolsContext, _handle_post, _handle_read

        write_descriptor(
            self.desc_path,
            board_url="http://127.0.0.1:41999/api/board",
            token="tok_stale_other",
            fleet_id="flt_other_remote",
            worker="win-qa",
            validate_url_fn=_parse_loopback_board_url,
        )
        db = FleetBoardDB(Path(self._tmp.name) / "local_board.db")
        db.create_fleet("Local Anchor Fleet", fleet_id="flt_local_anchor")
        db.upsert_member("flt_local_anchor", "coordinator", role="coordinator", state="waiting", local=True)

        class _LocalSrv:
            _allow_remote_board_http = True

            def __init__(self, ctx: FleetToolsContext) -> None:
                self._fleet_context = ctx

            def _build_result(self, text: str, payload: dict) -> dict:
                return {"text": text, "structuredContent": payload, "isError": False}

        srv = _LocalSrv(FleetToolsContext(board_db=db, allow_remote_http=True))
        with patch.dict(os.environ, {"AGYIS_FLEET_REMOTE_DESCRIPTOR": str(self.desc_path)}, clear=False):
            os.environ.pop("AGYIS_FLEET_BOARD_URL", None)
            os.environ.pop("AGYIS_FLEET_TOKEN", None)
            os.environ.pop("AGYIS_FLEET_ID", None)
            posted = _handle_post(
                srv,
                {"fleet_id": "flt_local_anchor", "agent": "coordinator", "text": "local only post"},
                lambda msg: {"isError": True, "text": msg},
            )
            self.assertFalse(posted.get("isError"))
            self.assertFalse(posted["structuredContent"].get("remote", False))
            self.assertEqual(posted["structuredContent"]["fleet_id"], "flt_local_anchor")

            read = _handle_read(
                srv,
                {"fleet_id": "flt_local_anchor", "since": 0},
                lambda msg: {"isError": True, "text": msg},
            )
            self.assertFalse(read.get("isError"))
            self.assertFalse(read["structuredContent"].get("remote", False))
            self.assertEqual(read["structuredContent"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
