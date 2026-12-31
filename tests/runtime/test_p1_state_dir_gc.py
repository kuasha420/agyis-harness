# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for P1-7 state/ directory GC, allowlist safety, and compaction retention."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.commands.clean import cmd_clean
from harness.hooks.output_compactor_hook import MAX_COMPACTED_FILES_PER_CONV, process_payload
from harness.hooks.session_start_hook import _maybe_gc_state_dir
from harness.utils.state import prune_state_dir


def _touch_with_age(path: Path, age_seconds: float, content: str = "x") -> None:
    path.write_text(content, encoding="utf-8")
    ts = time.time() - age_seconds
    os.utime(path, (ts, ts))


class TestP1StateDirGC(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_never_delete_allowlist_entries_are_preserved(self) -> None:
        very_old = 60.0 * 86400.0
        protected = [
            (".wakeup_abc.json", very_old),
            (".wakeup_abc.lock", very_old),
            ("pending_advisories_abc.json", very_old),
            ("cockpit_state.json", very_old),
            ("aff_cache.json", very_old),
            ("rea_state.json", very_old),
            ("mcp_pruner_totals.json", very_old),
            ("last_compaction.json", very_old),
            ("last_compacted_output.txt", very_old),
            ("test_verification_receipts.json", very_old),
            (".last_state_gc", very_old),
            ("history_abc.json.tmp_fresh", 60.0),  # < 1h tmp file must survive
        ]
        for name, age in protected:
            _touch_with_age(self.state_dir / name, age)

        # Also create old transient files & stale tmp that SHOULD be deleted
        expired = [
            ("compacted_thread_123_1.txt", 4.0 * 86400.0),  # "thread" contains "rea", must NOT falsely protect!
            ("history_old_1.json", 10.0 * 86400.0),
            ("compactor_old_1.json", 10.0 * 86400.0),
            (".token_old", 10.0 * 86400.0),
            ("verification_old.json", 10.0 * 86400.0),
            ("mutation_old.json", 10.0 * 86400.0),
            (".post_old", 10.0 * 86400.0),
            ("send_old.json", 10.0 * 86400.0),
            ("telemetry_old.json", 10.0 * 86400.0),
            ("history_stale.json.tmp_dead", 2.0 * 3600.0),  # > 1h tmp file
        ]
        for name, age in expired:
            _touch_with_age(self.state_dir / name, age)

        # Fresh transient files (< 24h) must survive even if max_age_days=0.1
        _touch_with_age(self.state_dir / "history_fresh.json", 3600.0)

        report = prune_state_dir(self.state_dir, max_age_days=0.1, compacted_max_age_days=3.0)
        self.assertEqual(report["errors"], 0)
        for name, _ in protected:
            self.assertTrue((self.state_dir / name).exists(), f"Protected file deleted: {name}")
        self.assertTrue((self.state_dir / "history_fresh.json").exists(), "Fresh <24h transient file deleted")
        for name, _ in expired:
            self.assertFalse((self.state_dir / name).exists(), f"Expired file survived: {name}")

    def test_compacted_cap_keeps_newest_n(self) -> None:
        base_ts = time.time() - 3600.0  # all younger than 3d
        for i in range(12):
            p = self.state_dir / f"compacted_conv_{i:02d}.txt"
            p.write_text(f"step {i}", encoding="utf-8")
            os.utime(p, (base_ts + i, base_ts + i))

        report = prune_state_dir(self.state_dir, compacted_max_age_days=3.0, max_compacted=5)
        self.assertEqual(report["compacted_pruned"], 7)
        remaining = sorted(p.name for p in self.state_dir.glob("compacted_conv_*.txt"))
        self.assertEqual(remaining, [f"compacted_conv_{i:02d}.txt" for i in range(7, 12)])

    def test_output_compactor_write_side_bound_keeps_newest_5(self) -> None:
        big_out = "\n".join(f"line {i}: {'a' * 80}" for i in range(100))
        conv_id = "conv-bound"
        for step in range(1, 9):
            process_payload(
                {
                    "conversationId": conv_id,
                    "stepIdx": step,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "echo test"}},
                    "output": big_out,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
        retained = sorted(p.name for p in self.state_dir.glob(f"compacted_{conv_id}_*.txt"))
        self.assertEqual(len(retained), MAX_COMPACTED_FILES_PER_CONV)
        self.assertEqual(retained, [f"compacted_{conv_id}_{s}.txt" for s in range(4, 9)])
        self.assertTrue((self.state_dir / "last_compacted_output.txt").is_file())
        self.assertTrue((self.state_dir / f"compactor_{conv_id}.json").is_file())

    def test_session_start_gc_is_24h_throttled(self) -> None:
        expired = self.state_dir / "compacted_old_1.txt"
        _touch_with_age(expired, 5.0 * 86400.0)
        # First call runs GC and writes .last_state_gc
        _maybe_gc_state_dir(self.state_dir)
        self.assertFalse(expired.exists())
        self.assertTrue((self.state_dir / ".last_state_gc").is_file())

        # Second call within 24h is throttled (does NOT unlink newly placed expired file)
        expired2 = self.state_dir / "compacted_old_2.txt"
        _touch_with_age(expired2, 5.0 * 86400.0)
        _maybe_gc_state_dir(self.state_dir)
        self.assertTrue(expired2.exists())

    def test_clean_cli_state_dry_run_and_apply(self) -> None:
        expired = self.state_dir / "compacted_cli_1.txt"
        _touch_with_age(expired, 5.0 * 86400.0)
        wakeup = self.state_dir / ".wakeup_live.json"
        _touch_with_age(wakeup, 30.0 * 86400.0)

        ns_dry = argparse.Namespace(
            workspace=str(self.state_dir),
            checkpoints=False,
            worktrees=False,
            branches=False,
            scratch=False,
            dist=False,
            caches=False,
            state=True,
            all=False,
            retention=5,
            scratch_hours=24.0,
            dry_run=True,
            force=False,
            json=True,
        )
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = cmd_clean(ns_dry)
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["state"]["count"], 1)
            self.assertTrue(expired.exists(), "dry-run must not delete")
            self.assertTrue(wakeup.exists())

            ns_dry.dry_run = False
            buf2 = io.StringIO()
            with patch("sys.stdout", buf2):
                rc2 = cmd_clean(ns_dry)
            self.assertEqual(rc2, 0)
            data2 = json.loads(buf2.getvalue())
            self.assertEqual(data2["state"]["count"], 1)
            self.assertFalse(expired.exists(), "--state must delete expired")
            self.assertTrue(wakeup.exists(), ".wakeup_ must survive")


if __name__ == "__main__":
    unittest.main()
