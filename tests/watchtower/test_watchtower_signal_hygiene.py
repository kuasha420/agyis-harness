# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for Watchtower v2 signal-noise hygiene (3 P1 fixes)."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pytest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.subswarm_reader import (
    clear_subswarm_caches,
    list_local_subswarms,
    read_subswarm_for_cid,
)
from harness.watchtower.fleet_cloud import (
    build_cache_ttl_summary,
    collect_watchtower_fleet_cloud,
    load_fleet_board_summary,
    load_local_subswarms_summary,
)

pytestmark = pytest.mark.unit


def _iso_utc(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_swarm(
    app_root: Path,
    cid: str,
    *,
    title: str,
    members: dict,
    messages: list[dict],
    mtime: float,
    swarm_meta: dict | None = None,
) -> Path:
    swarm_dir = app_root / "brain" / cid / ".system_generated" / "swarm"
    swarm_dir.mkdir(parents=True, exist_ok=True)
    meta = {"version": 1, "backend": "local", "swarm_id": cid, "created_at": _iso_utc(mtime)}
    if swarm_meta:
        meta.update(swarm_meta)
    files = [
        (swarm_dir / "swarm.json", json.dumps(meta)),
        (swarm_dir / "members.json", json.dumps({"title": title, "members": members})),
        (swarm_dir / "board.jsonl", "\n".join(json.dumps(m) for m in messages) + ("\n" if messages else "")),
    ]
    for path, content in files:
        path.write_text(content, encoding="utf-8")
        os.utime(path, (mtime, mtime))
    return swarm_dir


def _set_fleet_updated_at(db_path: Path, fleet_id: str, iso_ts: str) -> None:
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        with conn:
            conn.execute("UPDATE fleets SET updated_at = ?, created_at = ? WHERE fleet_id = ?", (iso_ts, iso_ts, fleet_id))


class TestWatchtowerSignalHygiene(unittest.TestCase):
    """Fast, hermetic regression tests for subswarm closeout, 3P TTL decay, and stale empty fleets."""

    def setUp(self) -> None:
        clear_subswarm_caches()
        self._now = 1_800_000_000.0

    def tearDown(self) -> None:
        clear_subswarm_caches()

    # ------------------------------------------------------------------
    # Fix 1: Inflated active_subswarms / active_subworkers on completed/idle swarms
    # ------------------------------------------------------------------

    def test_completed_native_swarm_with_coordinator_done_reports_zero_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            _write_swarm(
                root,
                "a8b8ef4c-c0c",
                title="Completed Soak Swarm",
                mtime=self._now - 120.0,
                members={
                    "coordinator": {"role": "coordinator", "phase": "RUNNING", "wake_mode": "mentions", "killed": False},
                    "monitor": {"role": "worker", "phase": "RUNNING", "wake_mode": "mentions", "killed": False},
                    "worker-1": {"role": "worker", "phase": "KILLED", "killed": True},
                },
                messages=[
                    {"seq": 1, "agent": "coordinator", "text": "@worker-1 ship fix; reply `@coordinator [done]`", "kind": "brief"},
                    {"seq": 74, "agent": "worker-1", "text": "@coordinator [done] verified", "kind": "done"},
                    {"seq": 75, "agent": "coordinator", "text": "[done] All wave tasks verified and landed.", "kind": "post"},
                    {"seq": 76, "agent": "monitor", "text": "heartbeat ok", "kind": "post"},
                ],
            )

            rollup = read_subswarm_for_cid("a8b8ef4c-c0c", app_data_roots=(root,), now_ts=self._now)
            self.assertIsNotNone(rollup)
            assert rollup is not None
            self.assertEqual(rollup["status"], "done")
            self.assertEqual(rollup["active_count"], 0)
            self.assertEqual(rollup["total_count"], 3)

            self.assertEqual(list_local_subswarms(app_data_roots=(root,), active_only=True, now_ts=self._now), [])
            summary = load_local_subswarms_summary(app_data_roots=(root,), now_ts=self._now)
            self.assertTrue(summary["available"])
            self.assertEqual(summary["total_subswarms"], 1)
            self.assertEqual(summary["active_subswarms"], 0)
            self.assertEqual(summary["active_subworkers"], 0)
            self.assertEqual(summary["swarms"][0]["status"], "done")
            self.assertEqual(summary["swarms"][0]["active_count"], 0)

    def test_non_closeout_done_mentions_and_reopen_keep_swarm_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            # Worker [done] + coordinator brief mentioning `[done]` in backticks + coordinator @worker [done] must NOT close swarm
            _write_swarm(
                root,
                "cid-still-live",
                title="Active Swarm With Mentions",
                mtime=self._now - 60.0,
                members={
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "w-1": {"role": "worker", "state": "working"},
                },
                messages=[
                    {"seq": 1, "agent": "coordinator", "text": "Post `[done]` when complete", "kind": "brief"},
                    {"seq": 2, "agent": "w-1", "text": "@coordinator [done] step 1", "kind": "done"},
                    {"seq": 3, "agent": "coordinator", "text": "@w-1 [done] with step 1, start step 2", "kind": "post"},
                ],
            )
            live = read_subswarm_for_cid("cid-still-live", app_data_roots=(root,), now_ts=self._now)
            assert live is not None
            self.assertEqual(live["status"], "active")
            self.assertEqual(live["active_count"], 2)

            # Reopened swarm after an earlier coordinator [done]
            swarm_dir = _write_swarm(
                root,
                "cid-reopened",
                title="Reopened Swarm",
                mtime=self._now - 60.0,
                members={
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "w-2": {"role": "worker", "state": "working"},
                },
                messages=[
                    {"seq": 10, "agent": "coordinator", "text": "[done] Wave 1 complete", "kind": "post"},
                ],
            )
            closed = read_subswarm_for_cid("cid-reopened", app_data_roots=(root,), now_ts=self._now)
            assert closed is not None
            self.assertEqual(closed["status"], "done")
            self.assertEqual(closed["active_count"], 0)

            with open(swarm_dir / "board.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"seq": 11, "agent": "coordinator", "text": "@w-2 start Wave 2", "kind": "post"}) + "\n")
            reopened = read_subswarm_for_cid("cid-reopened", app_data_roots=(root,), now_ts=self._now)
            assert reopened is not None
            self.assertEqual(reopened["status"], "active")
            self.assertEqual(reopened["active_count"], 2)

            # Closeout message with omitted seq (seq == 0) still marks swarm done
            _write_swarm(
                root,
                "cid-seq0-done",
                title="Seq Zero Closeout",
                mtime=self._now - 30.0,
                members={"coordinator": {"role": "coordinator", "state": "waiting"}},
                messages=[{"agent": "coordinator", "text": "[done] closed without seq", "kind": "post"}],
            )
            seq0 = read_subswarm_for_cid("cid-seq0-done", app_data_roots=(root,), now_ts=self._now)
            assert seq0 is not None
            self.assertEqual(seq0["status"], "done")
            self.assertEqual(seq0["active_count"], 0)

    def test_idle_coordinator_monitor_only_swarm_excluded_past_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            base_mtime = self._now - 600.0  # 10 min old initially
            _write_swarm(
                root,
                "cid-infra-only",
                title="Dormant Infra Only",
                mtime=base_mtime,
                members={
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "monitor": {"role": "worker", "state": "waiting"},
                    "watchdog-1": {"role": "monitor", "state": "waiting"},
                    "worker-a": {"role": "worker", "state": "killed", "killed": True},
                },
                messages=[{"seq": 1, "agent": "coordinator", "text": "waiting for next wave", "kind": "post"}],
            )
            _write_swarm(
                root,
                "cid-real-worker",
                title="Long Running Worker",
                mtime=self._now - 3600.0,  # 60 min old, but real worker still live
                members={
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "worker-b": {"role": "worker", "state": "working"},
                },
                messages=[{"seq": 1, "agent": "worker-b", "text": "running build", "kind": "post"}],
            )

            # At 10 min idle (< 30 min threshold), infra-only swarm still counts as active
            fresh_infra = read_subswarm_for_cid("cid-infra-only", app_data_roots=(root,), now_ts=self._now)
            assert fresh_infra is not None
            self.assertEqual(fresh_infra["status"], "active")
            self.assertEqual(fresh_infra["active_count"], 3)

            # Advance clock past 30 min without modifying files (verifies cache doesn't return stale active_count!)
            later_now = base_mtime + 2400.0  # 40 min idle > 1800s
            stale_infra = read_subswarm_for_cid("cid-infra-only", app_data_roots=(root,), now_ts=later_now)
            assert stale_infra is not None
            self.assertEqual(stale_infra["status"], "idle")
            self.assertEqual(stale_infra["active_count"], 0)

            summary = load_local_subswarms_summary(app_data_roots=(root,), now_ts=later_now)
            self.assertEqual(summary["total_subswarms"], 2)
            self.assertEqual(summary["active_subswarms"], 1)  # only cid-real-worker
            self.assertEqual(summary["active_subworkers"], 2)  # coordinator + worker-b
            by_id = {sw["swarm_id"]: sw for sw in summary["swarms"]}
            self.assertEqual(by_id["cid-infra-only"]["status"], "idle")
            self.assertEqual(by_id["cid-real-worker"]["status"], "active")

            # Default home_dir_is_explicit=False honors ANTIGRAVITY_APP_DATA_DIR when app_data_roots is omitted
            saved_app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
            saved_cfg_dir = os.environ.get("AGYIS_CONFIG_DIR")
            try:
                os.environ["ANTIGRAVITY_APP_DATA_DIR"] = str(root)
                os.environ.pop("AGYIS_CONFIG_DIR", None)
                env_summary = load_local_subswarms_summary(now_ts=later_now)
            finally:
                if saved_app_dir is None:
                    os.environ.pop("ANTIGRAVITY_APP_DATA_DIR", None)
                else:
                    os.environ["ANTIGRAVITY_APP_DATA_DIR"] = saved_app_dir
                if saved_cfg_dir is not None:
                    os.environ["AGYIS_CONFIG_DIR"] = saved_cfg_dir
            self.assertTrue(env_summary["available"])
            self.assertEqual(env_summary["active_subswarms"], 1)

    # ------------------------------------------------------------------
    # Fix 2: Stale 3P Cache TTL: COLD & Fork Warning persisting for 24h
    # ------------------------------------------------------------------

    def test_3p_cache_ttl_decays_after_30_minutes_without_stale_banner(self) -> None:
        now = self._now
        # 1) 4-hour-old Claude session alone -> no stale COLD TTL and no stale 3P fork warning
        stale_only = {
            "cid-claude-4h": {
                "model": "claude-sonnet-5-5",
                "latest_context_tokens": 707_616,
                "last_model_ts": now - 14400.0,
                "first_title": "Old Claude Audit",
            },
        }
        res_stale = build_cache_ttl_summary(stale_only, now_ts=now)
        self.assertIsNone(res_stale["third_party_ttl"])
        self.assertEqual(res_stale["third_party_sessions"], [])
        self.assertIsNone(res_stale["fork_cold_prefill"])

        # 2) 4-hour-old Claude session + fresh Gemini session -> third_party_ttl is None, fork falls back to Gemini
        mixed = {
            **stale_only,
            "cid-gemini-live": {
                "model": "gemini-4-neon",
                "latest_context_tokens": 95_000,
                "last_model_ts": now - 90.0,
                "first_title": "Active Gemini Session",
            },
        }
        res_mixed = build_cache_ttl_summary(mixed, now_ts=now)
        self.assertIsNone(res_mixed["third_party_ttl"])
        self.assertEqual(res_mixed["third_party_sessions"], [])
        self.assertIsNotNone(res_mixed["fork_cold_prefill"])
        assert res_mixed["fork_cold_prefill"] is not None
        self.assertEqual(res_mixed["fork_cold_prefill"]["cid"], "cid-gemini-live")
        self.assertEqual(res_mixed["fork_cold_prefill"]["pool"], "gemini")

        # 3) Recently active (< 30m) cold 3P session (7 min idle) still reports COLD TTL + primary_tp fork warning
        recent_cold = {
            "cid-claude-7m": {
                "model": "claude-sonnet-5-5",
                "latest_context_tokens": 200_000,
                "last_model_ts": now - 420.0,
                "first_title": "Recent Cold Claude",
            },
        }
        res_recent = build_cache_ttl_summary(recent_cold, now_ts=now)
        self.assertIsNotNone(res_recent["third_party_ttl"])
        assert res_recent["third_party_ttl"] is not None
        self.assertTrue(res_recent["third_party_ttl"]["is_cold"])
        self.assertEqual(res_recent["third_party_ttl"]["cid"], "cid-claude-7m")
        self.assertEqual(res_recent["fork_cold_prefill"]["cid"], "cid-claude-7m")

        # 4) Boundary check with configurable max_3p_idle_seconds
        boundary = {
            "cid-claude-edge": {
                "model": "claude-opus-5-5",
                "latest_context_tokens": 100_000,
                "last_model_ts": now - 1800.0,
                "first_title": "Boundary Claude",
            },
        }
        self.assertIsNotNone(build_cache_ttl_summary(boundary, now_ts=now, max_3p_idle_seconds=1800.0)["third_party_ttl"])
        self.assertIsNone(build_cache_ttl_summary(boundary, now_ts=now, max_3p_idle_seconds=1799.0)["third_party_ttl"])

    # ------------------------------------------------------------------
    # Fix 3: Stale abandoned empty fleets in load_fleet_board_summary
    # ------------------------------------------------------------------

    def test_stale_abandoned_empty_fleet_excluded_from_active_counts_and_latest_sort(self) -> None:
        now = self._now
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "board.db"
            bdb = FleetBoardDB(db_path=db_path)

            # Stale abandoned empty fleet: 10h old, status='active', 0 messages, 0 non-coord workers (only working coordinator)
            bdb.create_fleet("Flight 052 Abandoned", fleet_id="fleet_3119926530", status="active")
            bdb.upsert_member("fleet_3119926530", "coordinator", role="coordinator", state="working")
            _set_fleet_updated_at(db_path, "fleet_3119926530", _iso_utc(now - 36000.0))

            # Completed fleet updated 1h ago
            bdb.create_fleet("Shipped Release Wave", fleet_id="fleet_done_recent", status="done")
            _set_fleet_updated_at(db_path, "fleet_done_recent", _iso_utc(now - 3600.0))

            summary = load_fleet_board_summary(db_path, now_ts=now)
            self.assertTrue(summary["available"])
            self.assertEqual(summary["active_fleets"], 0)
            self.assertEqual(summary["total_fleets"], 2)
            self.assertEqual(summary["stale_empty_fleets"], 1)
            self.assertEqual(summary["working_members"], 0)
            self.assertEqual(summary["total_members"], 0)
            self.assertEqual(summary["latest_fleet_id"], "fleet_done_recent")
            self.assertEqual(summary["latest_fleet_title"], "Shipped Release Wave")

    def test_fresh_empty_and_real_active_fleets_still_count(self) -> None:
        now = self._now
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "board.db"
            bdb = FleetBoardDB(db_path=db_path)

            # 1) Stale abandoned empty fleet (3h old) -> excluded
            bdb.create_fleet("Stale Empty", fleet_id="flt_stale", status="active")
            bdb.upsert_member("flt_stale", "coordinator", role="coordinator", state="working")
            _set_fleet_updated_at(db_path, "flt_stale", _iso_utc(now - 10800.0))

            # 2) Fresh empty fleet (15m old <= 2h) -> still active while spinning up
            bdb.create_fleet("Fresh Bootstrapping", fleet_id="flt_fresh_empty", status="active")
            bdb.upsert_member("flt_fresh_empty", "coordinator", role="coordinator", state="working")
            _set_fleet_updated_at(db_path, "flt_fresh_empty", _iso_utc(now - 900.0))

            # 3) Real active fleet (5h old, has non-coordinator worker) -> still active
            bdb.create_fleet("Real Active Worker Fleet", fleet_id="flt_real_worker", status="active")
            bdb.upsert_member("flt_real_worker", "worker-1", role="worker", state="working")
            _set_fleet_updated_at(db_path, "flt_real_worker", _iso_utc(now - 18000.0))

            # 4) Old active fleet with messages (5h old, 1 message, 0 workers) -> still active
            bdb.create_fleet("Real Active Msg Fleet", fleet_id="flt_real_msg", status="active")
            bdb.post_message("flt_real_msg", "coordinator", "Initializing wave")
            _set_fleet_updated_at(db_path, "flt_real_msg", _iso_utc(now - 18000.0))

            summary = load_fleet_board_summary(db_path, now_ts=now)
            self.assertEqual(summary["total_fleets"], 4)
            self.assertEqual(summary["stale_empty_fleets"], 1)
            self.assertEqual(summary["active_fleets"], 3)
            self.assertEqual(summary["working_members"], 2)  # flt_fresh_empty coordinator + flt_real_worker worker-1
            self.assertEqual(summary["total_members"], 2)
            self.assertEqual(summary["latest_fleet_id"], "flt_fresh_empty")

            # Exact 7200s boundary: age == 7200s is NOT stale; age == 7201s IS stale
            boundary_db = Path(tmp) / "boundary.db"
            b_bdb = FleetBoardDB(db_path=boundary_db)
            b_bdb.create_fleet("Boundary Empty", fleet_id="flt_edge", status="active")
            _set_fleet_updated_at(boundary_db, "flt_edge", _iso_utc(now - 7200.0))
            at_edge = load_fleet_board_summary(boundary_db, now_ts=now, stale_empty_seconds=7200.0)
            self.assertEqual(at_edge["active_fleets"], 1)
            self.assertEqual(at_edge["stale_empty_fleets"], 0)
            past_edge = load_fleet_board_summary(boundary_db, now_ts=now + 1.0, stale_empty_seconds=7200.0)
            self.assertEqual(past_edge["active_fleets"], 0)
            self.assertEqual(past_edge["stale_empty_fleets"], 1)

    def test_collect_watchtower_fleet_cloud_end_to_end_signal_hygiene(self) -> None:
        now = self._now
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            app_root = root / "antigravity"
            board_db = root / "board.db"

            # Stale empty fleet
            bdb = FleetBoardDB(db_path=board_db)
            bdb.create_fleet("Abandoned Empty", fleet_id="flt_empty_old", status="active")
            bdb.upsert_member("flt_empty_old", "coordinator", role="coordinator", state="working")
            _set_fleet_updated_at(board_db, "flt_empty_old", _iso_utc(now - 14400.0))

            # Completed native swarm
            _write_swarm(
                app_root,
                "cid-closed-e2e",
                title="Closed E2E Swarm",
                mtime=now - 300.0,
                members={
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "monitor": {"role": "monitor", "state": "waiting"},
                },
                messages=[{"seq": 5, "agent": "coordinator", "text": "[done] shipped", "kind": "post"}],
            )

            parsed_by_cid = {
                "cid-old-3p": {
                    "model": "claude-sonnet-5-5",
                    "latest_context_tokens": 500_000,
                    "last_model_ts": now - 7200.0,
                    "first_title": "Old 3P",
                },
            }

            fc = collect_watchtower_fleet_cloud(
                watchtower_state_dir=state_dir,
                now_ts=now,
                parsed_by_cid=parsed_by_cid,
                explicit_board_db_path=board_db,
                explicit_jobs_db_path=root / "missing_jobs.db",
                explicit_fleet_nodes_path=root / "missing_nodes.json",
                app_data_roots=(app_root,),
                home_dir=root,
                state_dir_is_explicit=True,
                home_dir_is_explicit=True,
            )
            self.assertEqual(fc["summary"]["active_fleets"], 0)
            self.assertEqual(fc["board_summary"]["stale_empty_fleets"], 1)
            self.assertEqual(fc["summary"]["active_subswarms"], 0)
            self.assertEqual(fc["summary"]["active_subworkers"], 0)
            self.assertIsNone(fc["cache_ttl"]["third_party_ttl"])
            self.assertIsNone(fc["cache_ttl"]["fork_cold_prefill"])
            self.assertEqual(fc["quota"]["decision"], "unknown")
            self.assertFalse(fc["quota"]["available"])


if __name__ == "__main__":
    unittest.main()
