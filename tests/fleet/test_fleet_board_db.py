# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for WAL FleetBoardDB, board_mentions, wait_for_board_event, and CLI subcommands."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from typing import Any, Dict, List

import pytest

from harness.fleet.board_db import (
    FleetBoardDB,
    MAX_LEDGER_BYTES,
    MAX_LIMIT,
    load_board_schema_sql,
    resolve_board_db_path,
    wait_for_board_event,
)
from harness.fleet.board_driver import WorkerHandle
from harness.fleet.board_mentions import (
    MAX_POSTED_FRAMES,
    collect_board_screenshots,
    extract_screenshots,
    parse_post,
    resolve_wake_targets,
)
from harness.fleet.board_server import FleetBoardServer
from tests.helpers.cli import run_cli as _shared_run_cli

pytestmark = pytest.mark.integration


class TestBoardMentions(unittest.TestCase):
    def test_parse_mentions_groups_channels_tags_and_emails(self) -> None:
        text = (
            "Hello @worker-1, @Worker and @#Backend (cc dev@gpu.example.test, @ALL)! "
            "[done] See #4 and #12; ignore duplicate @worker-1."
        )
        parsed = parse_post(text)
        self.assertEqual(parsed["mentions"], ["worker-1", "worker"])
        self.assertEqual(parsed["channel_mentions"], ["backend"])
        self.assertTrue(parsed["broadcast"])
        self.assertEqual(parsed["tags"], ["done"])
        self.assertTrue(parsed["is_done"])
        self.assertFalse(parsed["is_stall"])
        self.assertEqual(parsed["seq_refs"], [4, 12])

        stall = parse_post("@coordinator [STALL] ssh tunnel lost on node-2")
        self.assertTrue(stall["is_stall"])
        self.assertFalse(stall["is_done"])
        self.assertEqual(stall["tags"], ["stall"])

    def test_resolve_wake_targets_handles_prefix_channels_killed_and_self(self) -> None:
        members: List[Dict[str, Any]] = [
            {"name": "coordinator", "role": "coordinator", "state": "waiting", "channels": ["*"]},
            {"name": "worker-1", "role": "worker", "state": "waiting", "channels": ["main", "backend"]},
            {"name": "worker-2", "role": "worker", "state": "working", "channels": ["main"]},
            {"name": "worker-3", "role": "worker", "state": "killed", "channels": ["main", "backend"]},
            {"name": "worker-alpha", "role": "worker", "state": "waiting", "channels": ["main", "frontend"]},
        ]
        channels = [
            {"name": "main", "archived": False},
            {"name": "backend", "archived": False},
            {"name": "archived-ch", "archived": True},
        ]

        # Numbered group @worker wakes worker-1 & worker-2, never worker-3 (killed) or worker-alpha (non-numeric)
        woke_group = resolve_wake_targets({"agent": "coordinator", "text": "@worker start phase 1"}, members, channels)
        self.assertEqual(woke_group, ["worker-1", "worker-2"])

        # Never wakes self
        woke_self = resolve_wake_targets({"agent": "worker-1", "text": "@worker @worker-1 ping"}, members, channels)
        self.assertEqual(woke_self, ["worker-2"])

        # @#channel wakes subscribed non-killed members + '*' roles (coordinator), ignores archived & @#main
        woke_ch = resolve_wake_targets({"agent": "worker-2", "text": "@#backend check schema"}, members, channels)
        self.assertEqual(woke_ch, ["coordinator", "worker-1"])
        self.assertEqual(
            resolve_wake_targets({"agent": "worker-2", "text": "@#archived-ch @#main ping"}, members, channels),
            [],
        )

        # @all wakes all non-killed non-self members across channels (both #main and custom channels)
        woke_all = resolve_wake_targets({"agent": "coordinator", "text": "@all freeze edits"}, members, channels)
        self.assertEqual(woke_all, ["worker-1", "worker-2", "worker-alpha"])
        woke_all_cross_ch = resolve_wake_targets(
            {"agent": "worker-1", "channel": "backend", "text": "@all stop edits"},
            members,
            channels,
        )
        self.assertEqual(woke_all_cross_ch, ["coordinator", "worker-2", "worker-alpha"])

    def test_screenshots_regex_caption_word_cap_dedup_and_24_limit(self) -> None:
        lines = [
            "Screenshot: `/tmp/brain/shot_0.png` | one two three four five six seven eight nine ten eleven twelve",
            "- screenshot: /tmp/brain/shot_1.webp | clean dark card",
            "* Screenshot: /tmp/brain/shot_2.jpeg",
            "Screenshot: relative/not_abs.png | rejected",
            "Screenshot: /tmp/brain/bad.gif | rejected",
        ]
        shots = extract_screenshots("\n".join(lines))
        self.assertEqual(len(shots), 3)
        self.assertEqual(shots[0]["path"], "/tmp/brain/shot_0.png")
        self.assertEqual(len(shots[0]["caption"].split()), 10)
        self.assertEqual(shots[1], {"path": "/tmp/brain/shot_1.webp", "caption": "clean dark card"})
        self.assertEqual(shots[2], {"path": "/tmp/brain/shot_2.jpeg", "caption": ""})

        # Collect across 30 worker messages + 1 coordinator message: skips coordinator, dedups, caps at 24
        members = [
            {"name": "coordinator", "role": "coordinator"},
            {"name": "ui-worker", "role": "worker"},
        ]
        msgs = [{"seq": 1, "agent": "coordinator", "text": "Screenshot: /tmp/brain/example.png | brief quote"}]
        for i in range(1, 31):
            msgs.append({"seq": i + 1, "agent": "ui-worker", "text": f"Screenshot: /tmp/brain/frame_{i}.png | frame {i}"})
        # Re-post frame_1 at end -> should move to tail
        msgs.append({"seq": 32, "agent": "ui-worker", "text": "Screenshot: /tmp/brain/frame_1.png | updated frame 1"})

        reel = collect_board_screenshots(msgs, members)
        self.assertEqual(len(reel), MAX_POSTED_FRAMES)
        self.assertFalse(any(f["path"] == "/tmp/brain/example.png" for f in reel))
        self.assertEqual(reel[-1]["path"], "/tmp/brain/frame_1.png")
        self.assertEqual(reel[-1]["caption"], "updated frame 1")
        self.assertEqual(reel[-1]["seq"], 32)


class TestFleetBoardDBAndCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self._orig_env = os.environ.get("AGYIS_FLEET_BOARD_DB")
        os.environ.pop("AGYIS_FLEET_BOARD_DB", None)

    def tearDown(self) -> None:
        if self._orig_env is None:
            os.environ.pop("AGYIS_FLEET_BOARD_DB", None)
        else:
            os.environ["AGYIS_FLEET_BOARD_DB"] = self._orig_env
        self.tmp.cleanup()

    def test_schema_wal_and_env_override(self) -> None:
        sql = load_board_schema_sql()
        for tbl in ("fleets", "fleet_channels", "fleet_members", "fleet_messages", "fleet_plans", "fleet_harvests"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {tbl}", sql)

        env_path = self.root / "env_board" / "board.db"
        os.environ["AGYIS_FLEET_BOARD_DB"] = str(env_path)
        self.assertEqual(resolve_board_db_path(), env_path.resolve())

        db = FleetBoardDB()
        with contextlib.closing(sqlite3.connect(db.db_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")

    def test_fleet_channels_members_messages_plan_harvest_etag_and_snapshot(self) -> None:
        db = FleetBoardDB(self.root / "board.db")

        # Empty onboarding snapshot
        empty = db.build_board_snapshot()
        self.assertFalse(empty["unchanged"])
        self.assertIsNone(empty["fleet"])
        self.assertEqual(
            set(empty.keys()),
            {"unchanged", "delta", "etag", "fleets", "fleet", "plan", "channels", "members", "messages", "screenshots", "harvests", "alerts"},
        )

        fleet = db.create_fleet("Wave 6 Board", fleet_id="flt_w6", coordinator_cid="cid-123", repo_root=str(self.root))
        self.assertEqual(fleet["fleet_id"], "flt_w6")
        self.assertEqual(len(db.list_fleets()), 1)

        # Channels: default #main + custom + archive + reject archiving #main
        db.create_channel("flt_w6", "gpu", topic="CUDA worker channel")
        self.assertEqual([c["name"] for c in db.list_channels("flt_w6")], ["main", "gpu"])
        with self.assertRaises(ValueError):
            db.archive_channel("flt_w6", "main")
        arch = db.archive_channel("flt_w6", "gpu")
        assert arch is not None
        self.assertTrue(arch["archived"])
        self.assertEqual([c["name"] for c in db.list_channels("flt_w6", include_archived=False)], ["main"])

        # Members & activity updates
        db.upsert_member("flt_w6", "coordinator", node_alias="anchor", role="coordinator", state="working", local=True, channels=["*"])
        db.upsert_member(
            "flt_w6", "worker-1", node_alias="gpu-node", host_label="dev@gpu-node", role="worker",
            transport="headless_stream", workspace_mode="share", branch_name="fleet/flt_w6/worker-1",
            state="working", channels=["main"],
        )
        etag_before_act = db.compute_etag("flt_w6")
        self.assertEqual(len(etag_before_act), 32)
        self.assertEqual(etag_before_act, db.compute_etag("flt_w6"))

        upd = db.update_member_activity(
            "flt_w6", "worker-1", activity="running tests", steps=5, tokens_used=4200, metadata_patch={"gpu": "RTX"}
        )
        assert upd is not None
        self.assertEqual(upd["steps"], 5)
        self.assertEqual(upd["tokens_used"], 4200)
        self.assertEqual(upd["metadata"]["gpu"], "RTX")
        etag_after_act = db.compute_etag("flt_w6")
        self.assertNotEqual(etag_before_act, etag_after_act)

        # Upserting fleet preserves child members (no INSERT OR REPLACE cascade wipe!)
        db.create_fleet("Wave 6 Board Renamed", fleet_id="flt_w6", coordinator_cid="cid-123", repo_root=str(self.root))
        self.assertIsNotNone(db.get_member("flt_w6", "worker-1"))

        # Messages, wake_targets, bounded read, seqs, and screenshots
        m1 = db.post_message("flt_w6", "coordinator", "@worker-1 build board engine", kind="brief")
        m2 = db.post_message(
            "flt_w6",
            "worker-1",
            "@coordinator [done] finished tests\nScreenshot: /tmp/brain/ok.png | green tests",
        )
        self.assertEqual(m1["wake_targets"], ["worker-1"])
        self.assertEqual(m2["kind"], "done")
        self.assertEqual(m2["wake_targets"], ["coordinator"])
        self.assertEqual(len(db.read_messages("flt_w6", since=m1["seq"])), 1)
        self.assertEqual([m["seq"] for m in db.read_messages("flt_w6", seqs=[m2["seq"], 9999])], [m2["seq"]])
        self.assertEqual(len(db.read_messages("flt_w6", limit=MAX_LIMIT + 500)), 2)

        # Plan exact roundtrip
        plan_obj = {"goal": {"title": "Ship /fleet", "line": "Multi-host WAL board"}, "tasks": {"worker-1": "Core DB"}}
        db.set_plan("flt_w6", plan_obj)
        self.assertEqual(db.get_plan("flt_w6"), plan_obj)

        # Harvests + failed harvest alert
        db.record_harvest("flt_w6", "worker-1", branch_name="fleet/flt_w6/worker-1", status="failed", gate2_verdict="FAIL")
        self.assertEqual(len(db.list_harvests("flt_w6")), 1)

        # Snapshot: full, unchanged ETag, and delta polling
        snap = db.build_board_snapshot("flt_w6")
        self.assertFalse(snap["unchanged"])
        self.assertFalse(snap["delta"])
        self.assertEqual(len(snap["messages"]), 2)
        self.assertEqual(len(snap["screenshots"]), 1)
        self.assertEqual(snap["screenshots"][0]["path"], "/tmp/brain/ok.png")
        self.assertTrue(any(a["kind"] == "harvest_fail" for a in snap["alerts"]))

        unchanged = db.build_board_snapshot("flt_w6", etag=snap["etag"])
        self.assertTrue(unchanged["unchanged"])
        self.assertEqual(unchanged["etag"], snap["etag"])
        self.assertEqual(unchanged["messages"], [])

        m3 = db.post_message("flt_w6", "worker-1", "@coordinator [stall] waiting on review")
        delta = db.build_board_snapshot("flt_w6", etag=snap["etag"], since=m2["seq"])
        self.assertFalse(delta["unchanged"])
        self.assertTrue(delta["delta"])
        self.assertEqual([m["seq"] for m in delta["messages"]], [m3["seq"]])
        self.assertEqual(len(delta["screenshots"]), 1)
        self.assertTrue(any(a["kind"] == "stall_post" for a in delta["alerts"]))

        # Kill member & verify excluded from include_killed=False
        killed = db.mark_member_killed("flt_w6", "worker-1", reason="landed")
        assert killed is not None
        self.assertEqual(killed["state"], "killed")
        self.assertEqual([m["name"] for m in db.list_members("flt_w6", include_killed=False)], ["coordinator"])

        # Status table & Mobile ledger
        table = db.read_status_table("flt_w6")
        self.assertEqual(table["head_seq"], m3["seq"])
        self.assertIn("| `worker-1` |", table["markdown"])

        ledger = db.write_fleet_ledger("flt_w6", self.root)
        self.assertEqual(ledger, (self.root / ".agents" / "artifacts" / "fleet" / "FLEET_LEDGER.md").resolve())
        ledger_txt = ledger.read_text(encoding="utf-8")
        self.assertLessEqual(len(ledger_txt.encode("utf-8")), MAX_LEDGER_BYTES)
        self.assertIn("Ship /fleet", ledger_txt)
        self.assertIn("worker-1", ledger_txt)

        # Regression: read_messages(since=0) pages oldest-first, while since=None returns newest tail
        db.create_fleet("Paging Fleet", fleet_id="flt_page", repo_root=str(self.root))
        page_seqs = [db.post_message("flt_page", "coordinator", f"msg {i}")["seq"] for i in range(1, 11)]
        self.assertEqual([m["seq"] for m in db.read_messages("flt_page", since=0, limit=5)], page_seqs[:5])
        self.assertEqual([m["seq"] for m in db.read_messages("flt_page", since=None, limit=5)], page_seqs[5:])
        self.assertEqual([m["seq"] for m in db.read_messages("flt_page", since=page_seqs[4], limit=5)], page_seqs[5:])

        # Regression: multibyte UTF-8 ledger stays strictly <= MAX_LEDGER_BYTES (16,000 bytes)
        db.create_fleet("Multibyte — テスト — 🚀", fleet_id="flt_utf8", repo_root=str(self.root))
        db.set_plan("flt_utf8", {"goal": {"title": "日本語 — 🚀", "line": "日本語 — 🚀 " * 1500}})
        for idx in range(5):
            db.upsert_member("flt_utf8", f"worker-{idx:03d}", node_alias="ノード", activity="テスト — " * 8)
        utf8_ledger = db.write_fleet_ledger("flt_utf8", self.root)
        utf8_bytes = utf8_ledger.read_bytes()
        self.assertLessEqual(len(utf8_bytes), MAX_LEDGER_BYTES)
        self.assertIn("_(truncated to 16 KiB)_", utf8_bytes.decode("utf-8"))

    def test_wait_for_board_event_pluggable_clock_sleeper_and_timeout(self) -> None:
        db = FleetBoardDB(self.root / "wait.db")
        db.create_fleet("Wait Test", fleet_id="flt_wait")
        db.upsert_member("flt_wait", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        db.upsert_member("flt_wait", "worker-1", role="worker", state="working")
        first = db.post_message("flt_wait", "coordinator", "@worker-1 go")

        # Simulate message arriving on second poll tick using fake clock + sleeper (zero wall-clock delay!)
        now = [0.0]
        sleeps: List[float] = []

        def _fake_clock() -> float:
            return now[0]

        def _fake_sleep(dt: float) -> None:
            sleeps.append(dt)
            now[0] += dt
            if len(sleeps) == 1:
                db.post_message("flt_wait", "worker-1", "interim update without mention")
            elif len(sleeps) == 2:
                db.post_message("flt_wait", "worker-1", "@coordinator [done] ready for land")

        res = wait_for_board_event(
            db, "flt_wait", since=first["seq"], target="coordinator",
            timeout=10.0, poll_interval=0.5, clock=_fake_clock, sleeper=_fake_sleep,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["timed_out"])
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(len(res["events"]), 1)
        self.assertIn("[done]", res["events"][0]["text"])

        # Timeout path returns immediately with fake clock
        t_now = [0.0]
        timeout_res = wait_for_board_event(
            db, "flt_wait", since=res["head_seq"], target="coordinator",
            timeout=1.0, poll_interval=0.5,
            clock=lambda: t_now[0],
            sleeper=lambda dt: t_now.__setitem__(0, t_now[0] + dt),
        )
        self.assertFalse(timeout_res["ok"])
        self.assertTrue(timeout_res["timed_out"])

    def test_cli_board_commands_and_exec_flag_ordering_preserved(self) -> None:
        db_file = self.root / "cli_board.db"

        def _run_cli(argv: List[str]) -> tuple[int, str]:
            res = _shared_run_cli(argv)
            return res.returncode, res.stdout

        rc, out = _run_cli(["fleet", "start", "--title", "CLI Fleet", "--fleet-id", "flt_cli", "--repo", str(self.root), "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        start_data = json.loads(out)
        self.assertEqual(start_data["open_board"], "[Open the Fleet UI](sidecar://agyis-harness/fleet_board/)")

        rc, out = _run_cli([
            "fleet", "add", "w1", "--fleet", "flt_cli", "--node", "laptop", "--workspace", "share",
            "--no-provision", "--no-launch", "--brief", "implement parser", "--db", str(db_file), "--json",
        ])
        self.assertEqual(rc, 0)
        add_data = json.loads(out)
        self.assertEqual(add_data["member"]["branch_name"], "fleet/flt_cli/w1")
        self.assertIn("@w1", add_data["brief_post"]["text"])

        # CLI `agyis fleet add --role lead --nested-swarm --no-launch` records lead role & nested_swarm metadata
        rc, out = _run_cli([
            "fleet", "add", "lead-1", "--fleet", "flt_cli", "--node", "laptop", "--role", "lead",
            "--nested-swarm", "--no-launch", "--brief", "coordinate nested swarm", "--db", str(db_file), "--json",
        ])
        self.assertEqual(rc, 0)
        lead_data = json.loads(out)
        self.assertEqual(lead_data["member"]["role"], "lead")
        self.assertTrue(lead_data["member"]["metadata"]["nested_swarm"])
        self.assertEqual(lead_data["brief_post"]["text"], "@lead-1 coordinate nested swarm")

        rc, out = _run_cli(["fleet", "plan", "--fleet", "flt_cli", "--title", "Goal A", "--line", "Fast ship", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["plan"]["goal"]["title"], "Goal A")

        # Regression: `agyis fleet plan --json '<inline json>'` sets plan and outputs JSON
        rc, out = _run_cli([
            "fleet", "plan", "--fleet", "flt_cli", "--db", str(db_file),
            "--json", '{"goal":{"title":"Inline Goal","line":"Via --json arg"}}',
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["plan"]["goal"]["title"], "Inline Goal")
        rc, out = _run_cli(["fleet", "plan", "--fleet", "flt_cli", "--json", "--db", str(db_file)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["plan"]["goal"]["line"], "Via --json arg")

        rc, out = _run_cli(["fleet", "post", "@coordinator [done] parser landed", "--fleet", "flt_cli", "--agent", "w1", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        post_data = json.loads(out)
        self.assertEqual(post_data["wake_targets"], ["coordinator"])

        # Regression: CLI `read --since 0 --limit 1` returns oldest msg (#1), while no `--since` returns newest tail
        rc, out = _run_cli(["fleet", "read", "--fleet", "flt_cli", "--since", "0", "--limit", "1", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["messages"][0]["seq"], add_data["brief_post"]["seq"])
        rc, out = _run_cli(["fleet", "read", "--fleet", "flt_cli", "--limit", "1", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["messages"][0]["seq"], post_data["message"]["seq"])

        rc, out = _run_cli(["fleet", "read", "--fleet", "flt_cli", "--status", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["members"]), 3)

        rc, out = _run_cli(["fleet", "board-status", "--fleet", "flt_cli", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("sidecar://agyis-harness/fleet_board/", json.loads(out)["open_board"])

        # wait-event returns NDJSON delta immediately when matching message already exists after since=1
        rc, out = _run_cli(["fleet", "wait-event", "--fleet", "flt_cli", "--since", "1", "--target", "coordinator", "--timeout", "0.1", "--db", str(db_file)])
        self.assertEqual(rc, 0)
        nd_lines = [json.loads(ln) for ln in out.strip().splitlines() if ln.strip()]
        self.assertEqual(len(nd_lines), 1)
        self.assertEqual(nd_lines[0]["event"], "message")
        self.assertEqual(nd_lines[0]["agent"], "w1")

        # wait-event timeout emits timeout NDJSON and returns exit 1
        rc, out = _run_cli(["fleet", "wait-event", "--fleet", "flt_cli", "--since", "99", "--target", "coordinator", "--timeout", "0", "--db", str(db_file)])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out.strip())["event"], "timeout")

        rc, out = _run_cli(["fleet", "kill", "w1", "--fleet", "flt_cli", "--reason", "done", "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["member"]["state"], "killed")

        # Regression check: 1379c82 `fleet exec` trailing flag ordering remains intact
        mf = self.root / "mf.json"
        rc_i, _ = _run_cli(["fleet", "init", "--manifest", str(mf), "--anchor", "local-a", "--json"])
        self.assertEqual(rc_i, 0)
        rc_e, out_e = _run_cli(["fleet", "exec", "local-a", "--json", "--manifest", str(mf), "--", "echo", "--json"])
        self.assertEqual(rc_e, 0)
        self.assertEqual(json.loads(out_e)["stdout"].strip(), "--json")

        # CLI `agyis fleet swarms <node> --json` (and table output) against live loopback FleetBoardServer
        cli_app_root = self.root / "antigravity-cli"
        swarm_dir = cli_app_root / "brain" / "cid-cli-sw-1" / ".system_generated" / "swarm"
        swarm_dir.mkdir(parents=True, exist_ok=True)
        (swarm_dir / "swarm.json").write_text(json.dumps({"swarm_id": "cid-cli-sw-1", "created_at": "2026-12-26T00:00:00Z"}), encoding="utf-8")
        (swarm_dir / "members.json").write_text(json.dumps({"title": "CLI Hive", "members": {"w-a": {"role": "worker", "phase": "RUNNING", "wake_mode": "working"}}}), encoding="utf-8")
        (swarm_dir / "board.jsonl").write_text(json.dumps({"seq": 3, "agent": "w-a", "text": "active", "time": "2026-12-26T00:03:00Z"}) + "\n", encoding="utf-8")
        sw_broker = self.root / "sw_broker.json"
        with FleetBoardServer(
            board_db=FleetBoardDB(db_file), broker_file=sw_broker, token_file=self.root / "sw_tokens.json",
            app_data_roots=[cli_app_root],
        ):
            rc_sw, out_sw = _run_cli([
                "fleet", "swarms", "local-a", "--active-only", "--limit", "8",
                "--manifest", str(mf), "--broker-file", str(sw_broker), "--timeout", "5", "--json",
            ])
            self.assertEqual(rc_sw, 0)
            sw_data = json.loads(out_sw)
            self.assertTrue(sw_data["ok"])
            self.assertEqual(sw_data["count"], 1)
            self.assertEqual(sw_data["swarms"][0]["swarm_id"], "cid-cli-sw-1")
            self.assertEqual(sw_data["swarms"][0]["title"], "CLI Hive")

            rc_sw_cid, out_sw_cid = _run_cli([
                "fleet", "swarms", "local-a", "--cid", "cid-cli-sw-1",
                "--manifest", str(mf), "--broker-file", str(sw_broker),
            ])
            self.assertEqual(rc_sw_cid, 0)
            self.assertIn("cid-cli-sw-1", out_sw_cid)
            self.assertIn("CLI Hive", out_sw_cid)

    def test_cli_add_auto_provision_and_launch_plus_remote_http_post_read(self) -> None:
        db_file = self.root / "cli_live.db"

        def _run_cli(argv: List[str]) -> tuple[int, str]:
            res = _shared_run_cli(argv)
            return res.returncode, res.stdout

        rc, _ = _run_cli(["fleet", "start", "--title", "CLI Auto", "--fleet-id", "flt_auto", "--repo", str(self.root), "--db", str(db_file), "--json"])
        self.assertEqual(rc, 0)

        # 1) Default `agyis fleet add --workspace share --wait` auto-provisions, invokes FleetBoardDriver, and calls close()
        prov_calls: List[Dict[str, Any]] = []
        driver_init_calls: List[Dict[str, Any]] = []
        spawn_calls: List[Dict[str, Any]] = []
        closed_count = [0]

        def _fake_provision(node: str, repo: Any, fid: str, worker: str, **kw: Any) -> Dict[str, Any]:
            prov_calls.append({"node": node, "repo": str(repo), "fid": fid, "worker": worker, **kw})
            return {"ok": True, "worktree_path": "/srv/wt/w-auto", "branch_name": f"fleet/{fid}/{worker}"}

        class _MockDriver:
            def __init__(self, db: Any, **kw: Any) -> None:
                driver_init_calls.append({"db": db, **kw})
                self.registry = None

            def spawn_headless_stream_worker(self, fid: str, name: str, node: str, **kw: Any) -> WorkerHandle:
                spawn_calls.append({"fid": fid, "name": name, "node": node, **kw})
                return WorkerHandle(fleet_id=fid, worker_name=name, node_alias=node, state="working", workspace_path=kw.get("workspace_path", ""))

            def close(self) -> None:
                closed_count[0] += 1

        with (
            patch("harness.fleet.capabilities.preflight_node_transport", return_value={"ok": True, "transport": "headless_stream"}),
            patch("harness.fleet.sync_git.provision_remote_worktree", side_effect=_fake_provision),
            patch("harness.fleet.board_driver.FleetBoardDriver", _MockDriver),
        ):
            rc, out = _run_cli([
                "fleet", "add", "w-auto", "--fleet", "flt_auto", "--node", "gpu-node",
                "--workspace", "share", "--effort", "high", "--brief", "build kernel",
                "--wait", "--db", str(db_file), "--json",
            ])
        self.assertEqual(rc, 0)
        res = json.loads(out)
        self.assertEqual(len(prov_calls), 1)
        self.assertEqual(prov_calls[0]["worker"], "w-auto")
        self.assertEqual(len(driver_init_calls), 1)
        self.assertIsNone(driver_init_calls[0]["anchor_port"])
        self.assertTrue(driver_init_calls[0]["auto_start_broker"])
        self.assertEqual(len(spawn_calls), 1)
        self.assertEqual(spawn_calls[0]["workspace_path"], "/srv/wt/w-auto")
        self.assertEqual(spawn_calls[0]["effort"], "high")
        self.assertEqual(closed_count[0], 1)
        self.assertTrue(res["launch"]["ok"])
        self.assertEqual(res["member"]["workspace_path"], "/srv/wt/w-auto")

        # Launch failure returns exit 1 cleanly and marks member state="failed" in board_db
        class _FailDriver(_MockDriver):
            def spawn_headless_stream_worker(self, fid: str, name: str, node: str, **kw: Any) -> WorkerHandle:
                raise RuntimeError("ssh mux dead")

        with (
            patch("harness.fleet.capabilities.preflight_node_transport", return_value={"ok": True, "transport": "headless_stream"}),
            patch("harness.fleet.board_driver.FleetBoardDriver", _FailDriver),
        ):
            rc_fail, out_fail = _run_cli([
                "fleet", "add", "w-fail", "--fleet", "flt_auto", "--node", "gpu-node",
                "--workspace", "share", "--no-provision", "--wait", "--db", str(db_file), "--json",
            ])
        self.assertEqual(rc_fail, 1)
        fail_data = json.loads(out_fail)
        self.assertFalse(fail_data["ok"])
        self.assertFalse(fail_data["launch"]["ok"])
        self.assertEqual(fail_data["member"]["state"], "failed")
        self.assertIn("ssh mux dead", fail_data["launch"]["error"])

        # 1b) Default detached CLI `agyis fleet add` (without --wait) dispatches detached supervisor spec cleanly
        sup_specs: List[Dict[str, Any]] = []

        def _fake_detached_sup(spec: Dict[str, Any]) -> Dict[str, Any]:
            sup_specs.append(dict(spec))
            return {"ok": True, "transport": "headless_stream", "supervisor_pid": 42424, "handle": {"state": "working"}}

        with (
            patch("harness.fleet.capabilities.preflight_node_transport", return_value={"ok": True, "transport": "headless_stream"}),
            patch("harness.commands.fleet._spawn_detached_stream_supervisor", side_effect=_fake_detached_sup),
        ):
            rc_det, out_det = _run_cli([
                "fleet", "add", "w-detached", "--fleet", "flt_auto", "--node", "local",
                "--role", "lead", "--nested-swarm",
                "--brief", "run detached", "--db", str(db_file), "--json",
            ])
        self.assertEqual(rc_det, 0)
        det_data = json.loads(out_det)
        self.assertTrue(det_data["launch"]["ok"])
        self.assertEqual(det_data["launch"]["supervisor_pid"], 42424)
        self.assertEqual(len(sup_specs), 1)
        self.assertEqual(sup_specs[0]["worker_name"], "w-detached")
        self.assertEqual(sup_specs[0]["db_path"], str(db_file))
        self.assertEqual(sup_specs[0]["role"], "lead")
        self.assertTrue(sup_specs[0]["nested_swarm"])

        # 2) CLI `agyis fleet post` & `read` forward over loopback HTTP when AGYIS_FLEET_BOARD_URL+TOKEN are set
        anchor_db = FleetBoardDB(self.root / "anchor_http.db")
        anchor_db.create_fleet("CLI Tunnel", fleet_id="flt_tun", repo_root=str(self.root))
        anchor_db.upsert_member("flt_tun", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        anchor_db.upsert_member("flt_tun", "remote-w2", node_alias="gpu-node", state="working")
        never_local_db = self.root / "never_created_remote.db"

        with FleetBoardServer(
            board_db=anchor_db,
            broker_file=self.root / "tun_broker.json",
            token_file=self.root / "tun_tokens.json",
        ) as srv:
            tok = srv.register_token("flt_tun")
            with patch.dict(
                os.environ,
                {
                    "AGYIS_FLEET_BOARD_DB": str(never_local_db),
                    "AGYIS_FLEET_BOARD_URL": f"{srv.url}/api/board",
                    "AGYIS_FLEET_TOKEN": tok,
                    "AGYIS_FLEET_ID": "flt_tun",
                    "AGYIS_FLEET_WORKER": "remote-w2",
                },
            ):
                rc_p, out_p = _run_cli(["fleet", "post", "@coordinator [done] via cli tunnel", "--json"])
                self.assertEqual(rc_p, 0)
                p_data = json.loads(out_p)
                self.assertTrue(p_data["ok"])
                self.assertEqual(p_data["agent"], "remote-w2")
                self.assertFalse(never_local_db.exists())

                rc_r, out_r = _run_cli(["fleet", "read", "--since", "0", "--json"])
                self.assertEqual(rc_r, 0)
                r_data = json.loads(out_r)
                self.assertEqual(len(r_data["messages"]), 1)
                self.assertEqual(r_data["messages"][0]["agent"], "remote-w2")

                rc_s, out_s = _run_cli(["fleet", "read", "--status", "--json"])
                self.assertEqual(rc_s, 0)
                self.assertEqual(len(json.loads(out_s)["members"]), 2)
                self.assertFalse(never_local_db.exists())

    def test_list_resolve_and_snapshot_scoped_by_conversation_and_repo_root(self) -> None:
        db = FleetBoardDB(self.root / "scoped.db")
        db.create_fleet("Conv A Old", fleet_id="flt_a_old", coordinator_cid="cid-a", repo_root="/srv/repo-a/", status="done")
        db.create_fleet("Conv A Active", fleet_id="flt_a_act", coordinator_cid="cid-a", repo_root="/srv/repo-a", status="active")
        db.create_fleet("Conv B Active", fleet_id="flt_b_act", coordinator_cid="cid-b", repo_root="/srv/repo-b\\", status="active")
        db.create_fleet("Win Repo", fleet_id="flt_win", coordinator_cid="cid-win", repo_root="C:\\dev\\proj\\", status="active")

        # list_fleets filters by coordinator_cid and normalized repo_root (both POSIX and Windows trailing slashes)
        self.assertEqual(
            {f["fleet_id"] for f in db.list_fleets(coordinator_cid="cid-a")},
            {"flt_a_old", "flt_a_act"},
        )
        self.assertEqual(
            [f["fleet_id"] for f in db.list_fleets(status="active", coordinator_cid="cid-a")],
            ["flt_a_act"],
        )
        self.assertEqual(
            {f["fleet_id"] for f in db.list_fleets(repo_root="/srv/repo-a")},
            {"flt_a_old", "flt_a_act"},
        )
        self.assertEqual(
            [f["fleet_id"] for f in db.list_fleets(repo_root="/srv/repo-b")],
            ["flt_b_act"],
        )
        self.assertEqual(
            [f["fleet_id"] for f in db.list_fleets(repo_root="C:\\dev\\proj")],
            ["flt_win"],
        )
        self.assertEqual(db.list_fleets(coordinator_cid="cid-unknown"), [])

        # resolve_active_fleet_id rejects cross-conversation explicit fleet_id and non-existent fleet_id
        self.assertEqual(
            db.resolve_active_fleet_id("flt_b_act", coordinator_cid="cid-a"),
            "flt_a_act",
        )
        self.assertIsNone(db.resolve_active_fleet_id("flt_b_act", coordinator_cid="cid-empty"))
        self.assertIsNone(db.resolve_active_fleet_id("flt_missing", coordinator_cid="cid-empty"))
        self.assertEqual(
            db.resolve_active_fleet_id("flt_a_old", coordinator_cid="cid-a"),
            "flt_a_old",
        )
        # Unscoped explicit fleet_id preserves existing behavior
        self.assertEqual(db.resolve_active_fleet_id("flt_b_act"), "flt_b_act")
        self.assertEqual(db.resolve_active_fleet_id("flt_missing"), "flt_missing")

        # build_board_snapshot scopes both fleets list and active fleet
        snap_a = db.build_board_snapshot("flt_b_act", coordinator_cid="cid-a")
        self.assertEqual(snap_a["fleet"]["fleet_id"], "flt_a_act")
        self.assertEqual({f["fleet_id"] for f in snap_a["fleets"]}, {"flt_a_old", "flt_a_act"})

        snap_empty = db.build_board_snapshot("flt_b_act", coordinator_cid="cid-empty")
        self.assertIsNone(snap_empty["fleet"])
        self.assertEqual(snap_empty["fleets"], [])
        self.assertEqual(snap_empty["members"], [])
        self.assertEqual(snap_empty["messages"], [])

        snap_ws = db.build_board_snapshot(repo_root="/srv/repo-b/")
        self.assertEqual(snap_ws["fleet"]["fleet_id"], "flt_b_act")
        self.assertEqual([f["fleet_id"] for f in snap_ws["fleets"]], ["flt_b_act"])


if __name__ == "__main__":
    unittest.main()
