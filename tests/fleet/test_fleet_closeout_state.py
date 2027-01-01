# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for P1-3 fleet closeout member state transitions in FleetBoardDB."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness.fleet.board_db import FleetBoardDB
import pytest

pytestmark = pytest.mark.unit


class TestFleetCloseoutState(unittest.TestCase):
    def test_coord_done_stops_live_members_preserves_terminal_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = FleetBoardDB(Path(tmp) / "board.db")
            fleet_id = "fleet_closeout_test"
            db.create_fleet("Closeout State Test", fleet_id=fleet_id, repo_root=tmp)

            # Coordinator + diverse member states mirroring fleet_b15b358696
            db.upsert_member(fleet_id, "coordinator", role="coordinator", state="working")
            db.upsert_member(
                fleet_id,
                "worker-share-1",
                role="worker",
                state="waiting",
                workspace_mode="share",
                workspace_path=f"{tmp}/wt-share-1",
                branch_name="fleet/closeout/worker-share-1",
                activity="awaiting harvest review",
            )
            db.upsert_member(
                fleet_id,
                "worker-share-2",
                role="worker",
                state="waiting",
                workspace_mode="share",
                workspace_path=f"{tmp}/wt-share-2",
                branch_name="fleet/closeout/worker-share-2",
                activity="unlanded share edits",
            )
            db.upsert_member(
                fleet_id,
                "monitor",
                role="monitor",
                state="working",
                activity="watching fleet health",
            )
            db.upsert_member(
                fleet_id,
                "worker-killed",
                role="worker",
                state="killed",
                activity="landed and cleaned",
            )
            db.upsert_member(
                fleet_id,
                "worker-failed",
                role="worker",
                state="failed",
                activity="exited with code 1",
            )

            before = {m["name"]: m for m in db.list_members(fleet_id)}

            # Non-terminal [done] with mention must NOT close out the fleet
            db.post_message(fleet_id, "coordinator", "@worker-share-1 [done] checking slice")
            mid_fleet = db.get_fleet(fleet_id)
            mid_members = {m["name"]: m for m in db.list_members(fleet_id)}
            self.assertNotEqual(mid_fleet["status"], "done")
            self.assertEqual(mid_members["worker-share-1"]["state"], "waiting")
            self.assertEqual(mid_members["monitor"]["state"], "working")

            # Terminal coordinator [done] with no mentions/broadcast closes out the fleet
            msg = db.post_message(fleet_id, "coordinator", "[done] all work verified and landed")
            after_fleet = db.get_fleet(fleet_id)
            after = {m["name"]: m for m in db.list_members(fleet_id)}

            self.assertEqual(after_fleet["status"], "done")

            # Coordinator is stopped with updated last_post_seq
            self.assertEqual(after["coordinator"]["state"], "stopped")
            self.assertEqual(after["coordinator"]["last_post_seq"], msg["seq"])

            # Previously waiting/working pods transition to 'stopped' (not 'done')
            for name in ("worker-share-1", "worker-share-2", "monitor"):
                self.assertEqual(after[name]["state"], "stopped", f"{name} must be stopped")
                self.assertEqual(after[name]["activity"], before[name]["activity"])
                self.assertEqual(after[name]["branch_name"], before[name]["branch_name"])
                self.assertEqual(after[name]["workspace_path"], before[name]["workspace_path"])

            # Already terminal members retain their state and last_seen untouched
            self.assertEqual(after["worker-killed"]["state"], "killed")
            self.assertEqual(after["worker-killed"]["activity"], before["worker-killed"]["activity"])
            self.assertEqual(after["worker-killed"]["last_seen"], before["worker-killed"]["last_seen"])

            self.assertEqual(after["worker-failed"]["state"], "failed")
            self.assertEqual(after["worker-failed"]["activity"], before["worker-failed"]["activity"])
            self.assertEqual(after["worker-failed"]["last_seen"], before["worker-failed"]["last_seen"])


if __name__ == "__main__":
    unittest.main()
