# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for FleetJobsDB harvest verdict/ledger persistence."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness.fleet.jobs_db import VALID_HARVEST_VERDICTS, FleetJobsDB


class TestFleetJobsDBHarvestPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobs.db"
        self.db = FleetJobsDB(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_record_harvest_verdict_pass_and_fail_persists_cleanly(self) -> None:
        self.assertEqual(VALID_HARVEST_VERDICTS, frozenset({"PASS", "FAIL"}))
        job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/fix-1",
            result={"remote_job_id": "rem_123", "extra": 42},
        )

        updated_pass = self.db.record_harvest_verdict(
            job["job_id"],
            gate2_verdict="pass",
            ledger_path=self.root / "ledger_pass.md",
            harvested_at="2026-12-26T19:00:00Z",
        )
        assert updated_pass is not None
        self.assertEqual(updated_pass["status"], "completed")
        self.assertEqual(updated_pass["result"]["remote_job_id"], "rem_123")
        self.assertEqual(updated_pass["result"]["extra"], 42)
        h_pass = updated_pass["result"]["harvest"]
        self.assertEqual(h_pass["gate2_verdict"], "PASS")
        self.assertTrue(h_pass["gate2_passed"])
        self.assertEqual(h_pass["ledger_path"], str(self.root / "ledger_pass.md"))
        self.assertEqual(h_pass["harvested_at"], "2026-12-26T19:00:00Z")
        self.assertNotIn("error", h_pass)

        # Re-open from disk to prove WAL persistence
        reopened = FleetJobsDB(self.db_path)
        fetched = reopened.get_job(job["job_id"])
        assert fetched is not None
        self.assertEqual(fetched["result"]["harvest"]["gate2_verdict"], "PASS")

        # Record FAIL with error message
        updated_fail = reopened.record_harvest_verdict(
            job["job_id"],
            gate2_verdict="FAIL",
            ledger_path=self.root / "ledger_fail.md",
            error="Cleanroom blocked: TRACKED_ENV_SECRET:.env",
        )
        assert updated_fail is not None
        self.assertEqual(updated_fail["status"], "failed")
        h_fail = updated_fail["result"]["harvest"]
        self.assertEqual(h_fail["gate2_verdict"], "FAIL")
        self.assertFalse(h_fail["gate2_passed"])
        self.assertEqual(h_fail["ledger_path"], str(self.root / "ledger_fail.md"))
        self.assertTrue(bool(h_fail["harvested_at"]))
        self.assertIn("TRACKED_ENV_SECRET", h_fail["error"])

    def test_record_harvest_verdict_validation_and_unknown_job(self) -> None:
        self.assertIsNone(self.db.record_harvest_verdict("flt_missing", gate2_verdict="PASS"))
        with self.assertRaises(ValueError):
            self.db.record_harvest_verdict("flt_missing", gate2_verdict="MAYBE")


if __name__ == "__main__":
    unittest.main()
