#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness/hooks/read_ledger.py (v2.2 D2 Layers 1 & 2)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from harness.hooks.read_ledger import (
    detect_compaction_epoch,
    evaluate_read,
    extract_read_request,
)
from harness.policy.models import ReadCompactorPolicy
from tests._ci_timing import ci_budget


def _create_conv_db(db_path: Path, step_rows: list[tuple[int, int]], *, col_name: str = "idx") -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(f"CREATE TABLE steps ({col_name} INTEGER PRIMARY KEY, step_type INTEGER NOT NULL)")
        conn.execute("CREATE INDEX idx_steps_step_type ON steps (step_type)")
        conn.executemany(f"INSERT INTO steps ({col_name}, step_type) VALUES (?, ?)", step_rows)
        conn.commit()
    finally:
        conn.close()


def _make_read_payload(
    path: Path | str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    cid: str = "cid-ledger-test",
    step: int = 1,
) -> dict:
    args: dict = {"Path": str(path)}
    if start_line is not None:
        args["StartLine"] = start_line
    if end_line is not None:
        args["EndLine"] = end_line
    return {
        "conversationId": cid,
        "stepIdx": step,
        "toolCall": {"name": "read_file", "args": args},
    }


def _incompressible_text(seed: int, size: int) -> str:
    """Deterministic high-entropy ASCII text that does not trivially compress to ~20 bytes."""
    chunks: list[str] = []
    counter = 0
    while sum(len(c) for c in chunks) < size:
        digest = hashlib.sha256(f"{seed}:{counter}".encode("utf-8")).hexdigest()
        chunks.append(digest + "\n")
        counter += 1
    return "".join(chunks)[:size]


class TestReadLedger(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.db_dir = self.root / "conversations"
        self.ws_dir = self.root / "workspace"
        self.state_dir.mkdir()
        self.db_dir.mkdir()
        self.ws_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_compaction_epoch_detection_db_pb_fallback_and_locked(self) -> None:
        # Missing DB -> fail-open (0, -1)
        self.assertEqual(detect_compaction_epoch("nonexistent-cid", db_dir=self.db_dir), (0, -1))

        # Standard .db schema with idx column and step_type=23 rows
        db_file = self.db_dir / "conv-alpha.db"
        _create_conv_db(db_file, [(0, 14), (1, 15), (2, 132)])
        self.assertEqual(detect_compaction_epoch("conv-alpha", db_dir=self.db_dir), (0, -1))

        conn = sqlite3.connect(str(db_file))
        try:
            conn.execute("INSERT INTO steps (idx, step_type) VALUES (42, 23)")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(detect_compaction_epoch("conv-alpha", db_dir=self.db_dir), (1, 42))

        # Also supports .pb extension and step_index fallback column
        pb_file = self.db_dir / "conv-pb.pb"
        _create_conv_db(pb_file, [(0, 23), (50, 23)], col_name="step_index")
        self.assertEqual(detect_compaction_epoch("conv-pb", db_dir=self.db_dir), (2, 50))

        # Locked DB -> fails open cleanly to (0, -1) without raising
        lock_conn = sqlite3.connect(str(db_file), isolation_level=None)
        try:
            lock_conn.execute("BEGIN EXCLUSIVE")
            self.assertEqual(detect_compaction_epoch("conv-alpha", db_dir=self.db_dir), (0, -1))
            lock_conn.execute("ROLLBACK")
        finally:
            lock_conn.close()

    def test_layer1_unchanged_dedup_and_consecutive_force_hydrate(self) -> None:
        target = self.ws_dir / "module.py"
        content = "\n".join(f"def func_{i}(x: int) -> int:\n    return x + {i}" for i in range(60)) + "\n"
        target.write_text(content, encoding="utf-8")

        # 1st read -> pass raw & store snapshot
        ev1 = evaluate_read(
            _make_read_payload(target, cid="c-dedup", step=5),
            raw_output=content,
            conv_id="c-dedup",
            step_idx=5,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev1.action, "pass")
        self.assertEqual(ev1.output, content)

        # 2nd read (unchanged) -> Layer 1 dedup stub (~110B)
        t0 = time.perf_counter()
        ev2 = evaluate_read(
            _make_read_payload(target, cid="c-dedup", step=8),
            raw_output=content,
            conv_id="c-dedup",
            step_idx=8,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(ev2.action, "dedup")
        self.assertLess(len(ev2.output), 200)
        self.assertIn("[AGYIS:READ_DEDUP", ev2.output)
        self.assertIn("path=module.py", ev2.output)
        self.assertIn("lines=all", ev2.output)
        self.assertIn("unchanged_since_step=5", ev2.output)
        self.assertIn('tip="re-read again to force full content"', ev2.output)
        self.assertGreater(ev2.saved_bytes, len(content) - 200)
        self.assertLess(elapsed_ms, ci_budget(50.0))

        # 3rd read immediately after dedup stub -> consecutive-read force-hydrate escape hatch!
        ev3 = evaluate_read(
            _make_read_payload(target, cid="c-dedup", step=9),
            raw_output=content,
            conv_id="c-dedup",
            step_idx=9,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev3.action, "force_hydrate")
        self.assertEqual(ev3.output, content)

        # 4th read (unchanged after fresh hydration at step 9) -> dedups again referencing step 9
        ev4 = evaluate_read(
            _make_read_payload(target, cid="c-dedup", step=12),
            raw_output=content,
            conv_id="c-dedup",
            step_idx=12,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev4.action, "dedup")
        self.assertIn("unchanged_since_step=9", ev4.output)

        # 5th read: file modified right after dedup stub -> emits Layer 2 diff instead of raw dump
        modified = content.replace("return x + 5", "return x + 500", 1)
        target.write_text(modified, encoding="utf-8")
        ev5 = evaluate_read(
            _make_read_payload(target, cid="c-dedup", step=14),
            raw_output=modified,
            conv_id="c-dedup",
            step_idx=14,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev5.action, "diff")
        self.assertIn("+    return x + 500", ev5.output)

        # Explicit slice of same file uses distinct range key -> does NOT falsely dedup
        slice_content = "\n".join(content.splitlines()[:10]) + "\n"
        ev_slice = evaluate_read(
            _make_read_payload(target, start_line=1, end_line=10, cid="c-dedup", step=13),
            raw_output=slice_content,
            conv_id="c-dedup",
            step_idx=13,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev_slice.action, "pass")
        self.assertEqual(ev_slice.output, slice_content)

    def test_layer2_unified_diff_ratio_threshold_and_force_hydrate(self) -> None:
        target = self.ws_dir / "service.py"
        lines_v1 = [f"LINE_{i:03d} = 'payload_value_{i}_abcdefghijklmnopqrstuvwxyz'\n" for i in range(120)]
        v1 = "".join(lines_v1)
        target.write_text(v1, encoding="utf-8")

        ev1 = evaluate_read(
            _make_read_payload(target, cid="c-diff", step=1),
            raw_output=v1,
            conv_id="c-diff",
            step_idx=1,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev1.action, "pass")

        # Small 2-line edit -> diff ratio well under 0.40 -> Layer 2 diff stub
        lines_v2 = list(lines_v1)
        lines_v2[50] = "LINE_050 = 'UPDATED_VALUE_FIFTY'\n"
        lines_v2[51] = "LINE_051 = 'UPDATED_VALUE_FIFTY_ONE'\n"
        v2 = "".join(lines_v2)
        target.write_text(v2, encoding="utf-8")

        ev2 = evaluate_read(
            _make_read_payload(target, cid="c-diff", step=4),
            raw_output=v2,
            conv_id="c-diff",
            step_idx=4,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev2.action, "diff")
        self.assertIn("[AGYIS:READ_DIFF path=service.py saved_bytes=", ev2.output)
        self.assertIn("-LINE_050 = 'payload_value_50_abcdefghijklmnopqrstuvwxyz'", ev2.output)
        self.assertIn("+LINE_050 = 'UPDATED_VALUE_FIFTY'", ev2.output)
        self.assertLess(len(ev2.output), int(len(v2) * 0.40))

        # Immediate re-read right after diff stub -> force-hydrate escape hatch returns raw v2!
        ev3 = evaluate_read(
            _make_read_payload(target, cid="c-diff", step=5),
            raw_output=v2,
            conv_id="c-diff",
            step_idx=5,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev3.action, "force_hydrate")
        self.assertEqual(ev3.output, v2)

        # Massive rewrite (>40% diff ratio) -> falls through to pass (not diff stub)
        v3 = "".join(f"REWRITTEN_{i:03d} = 'completely_new_line_{i}_0123456789'\n" for i in range(120))
        target.write_text(v3, encoding="utf-8")
        ev4 = evaluate_read(
            _make_read_payload(target, cid="c-diff", step=6),
            raw_output=v3,
            conv_id="c-diff",
            step_idx=6,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev4.action, "pass")
        self.assertEqual(ev4.output, v3)

    def test_compaction_epoch_invalidation_wipes_ledger_and_rehydrates(self) -> None:
        cid = "cid-compact-epoch"
        db_file = self.db_dir / f"{cid}.db"
        _create_conv_db(db_file, [(1, 14), (2, 15), (3, 132)])

        target = self.ws_dir / "stateful.py"
        content = "value = 42\n" * 100
        target.write_text(content, encoding="utf-8")

        ev1 = evaluate_read(
            _make_read_payload(target, cid=cid, step=3),
            raw_output=content,
            conv_id=cid,
            step_idx=3,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev1.action, "pass")
        self.assertEqual(ev1.epoch, (0, -1))

        ev2 = evaluate_read(
            _make_read_payload(target, cid=cid, step=4),
            raw_output=content,
            conv_id=cid,
            step_idx=4,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev2.action, "dedup")
        snaps_dir = self.state_dir / "read_ledger" / cid / "snaps"
        self.assertEqual(len(list(snaps_dir.glob("*.zlib"))), 1)

        # Simulate manual or auto /compact inserting step_type = 23 at idx = 100
        conn = sqlite3.connect(str(db_file))
        try:
            conn.execute("INSERT INTO steps (idx, step_type) VALUES (100, 23)")
            conn.commit()
        finally:
            conn.close()

        # First read post-compact MUST invalidate ledger and return full content!
        ev3 = evaluate_read(
            _make_read_payload(target, cid=cid, step=101),
            raw_output=content,
            conv_id=cid,
            step_idx=101,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertTrue(ev3.invalidated)
        self.assertEqual(ev3.epoch, (1, 100))
        self.assertEqual(ev3.action, "pass")
        self.assertEqual(ev3.output, content)

        # Next read in new epoch dedups referencing post-compact step 101
        ev4 = evaluate_read(
            _make_read_payload(target, cid=cid, step=105),
            raw_output=content,
            conv_id=cid,
            step_idx=105,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev4.action, "dedup")
        self.assertIn("unchanged_since_step=101", ev4.output)

    def test_lru_ring_buffer_file_count_and_byte_caps(self) -> None:
        cid_files = "cid-lru-files"
        pol_files = ReadCompactorPolicy(max_snapshot_files=3, max_snapshot_bytes=1024 * 1024)
        paths = {}
        for name in ("a.py", "b.py", "c.py", "d.py"):
            p = self.ws_dir / name
            txt = f"# {name}\n" + ("x = 1\n" * 60)
            p.write_text(txt, encoding="utf-8")
            paths[name] = (p, txt)

        for step, name in enumerate(("a.py", "b.py", "c.py"), start=1):
            p, txt = paths[name]
            evaluate_read(
                _make_read_payload(p, cid=cid_files, step=step),
                raw_output=txt, conv_id=cid_files, step_idx=step,
                policy=pol_files, state_dir=self.state_dir, workspace_dir=self.ws_dir, db_dir=self.db_dir,
            )

        # Touch a.py (dedup hit moves a.py to MRU; b.py becomes LRU victim!)
        pa, ta = paths["a.py"]
        ev_touch = evaluate_read(
            _make_read_payload(pa, cid=cid_files, step=4),
            raw_output=ta, conv_id=cid_files, step_idx=4,
            policy=pol_files, state_dir=self.state_dir, workspace_dir=self.ws_dir, db_dir=self.db_dir,
        )
        self.assertEqual(ev_touch.action, "dedup")

        # Insert d.py -> must evict b.py (and unlink its .zlib file), retaining a, c, d
        pd, td = paths["d.py"]
        evaluate_read(
            _make_read_payload(pd, cid=cid_files, step=5),
            raw_output=td, conv_id=cid_files, step_idx=5,
            policy=pol_files, state_dir=self.state_dir, workspace_dir=self.ws_dir, db_dir=self.db_dir,
        )
        ledger_dir = self.state_dir / "read_ledger" / cid_files
        idx_data = json.loads((ledger_dir / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(idx_data["entries"]), 3)
        self.assertEqual(len(list((ledger_dir / "snaps").glob("*.zlib"))), 3)
        remaining_names = {Path(e["path"]).name for e in idx_data["entries"].values()}
        self.assertEqual(remaining_names, {"a.py", "c.py", "d.py"})

        # Byte cap eviction: 5 incompressible files of ~6KB each under a 65536? Test exact 5000B cap
        cid_bytes = "cid-lru-bytes"
        pol_bytes = ReadCompactorPolicy(max_snapshot_files=32, max_snapshot_bytes=4500)
        for i in range(5):
            pf = self.ws_dir / f"blob_{i}.txt"
            blob = _incompressible_text(seed=i + 10, size=3000)
            pf.write_text(blob, encoding="utf-8")
            evaluate_read(
                _make_read_payload(pf, cid=cid_bytes, step=i + 1),
                raw_output=blob, conv_id=cid_bytes, step_idx=i + 1,
                policy=pol_bytes, state_dir=self.state_dir, workspace_dir=self.ws_dir, db_dir=self.db_dir,
            )
            b_dir = self.state_dir / "read_ledger" / cid_bytes
            b_idx = json.loads((b_dir / "index.json").read_text(encoding="utf-8"))
            disk_bytes = sum(f.stat().st_size for f in (b_dir / "snaps").glob("*.zlib"))
            self.assertLessEqual(b_idx["total_snapshot_bytes"], 4500)
            self.assertEqual(disk_bytes, b_idx["total_snapshot_bytes"])

        # Oversized single snapshot (> max_snapshot_bytes) is never written to disk
        big_file = self.ws_dir / "huge_incompressible.txt"
        huge_blob = _incompressible_text(seed=999, size=14000)
        big_file.write_text(huge_blob, encoding="utf-8")
        evaluate_read(
            _make_read_payload(big_file, cid=cid_bytes, step=20),
            raw_output=huge_blob, conv_id=cid_bytes, step_idx=20,
            policy=pol_bytes, state_dir=self.state_dir, workspace_dir=self.ws_dir, db_dir=self.db_dir,
        )
        b_dir = self.state_dir / "read_ledger" / cid_bytes
        disk_bytes_after = sum(f.stat().st_size for f in (b_dir / "snaps").glob("*.zlib"))
        self.assertLessEqual(disk_bytes_after, 4500)

    def test_same_mtime_same_size_edit_never_falsely_dedups(self) -> None:
        """Even on coarse-mtime filesystems with same-length edits, sha256 triggers Layer 2 diff."""
        import os

        target = self.ws_dir / "coarse.py"
        lines = [f"ITEM_{i:03d} = 'aaaa_bbbb_cccc_dddd_eeee_ffff'\n" for i in range(100)]
        v1 = "".join(lines)
        target.write_text(v1, encoding="utf-8")
        st1 = target.stat()

        ev1 = evaluate_read(
            _make_read_payload(target, cid="c-coarse", step=1),
            raw_output=v1,
            conv_id="c-coarse",
            step_idx=1,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev1.action, "pass")

        lines[25] = "ITEM_025 = 'ZZZZ_YYYY_XXXX_WWWW_VVVV_UUUU'\n"
        v2 = "".join(lines)
        self.assertEqual(len(v1), len(v2))
        target.write_text(v2, encoding="utf-8")
        os.utime(target, ns=(st1.st_atime_ns, st1.st_mtime_ns))

        ev2 = evaluate_read(
            _make_read_payload(target, cid="c-coarse", step=2),
            raw_output=v2,
            conv_id="c-coarse",
            step_idx=2,
            state_dir=self.state_dir,
            workspace_dir=self.ws_dir,
            db_dir=self.db_dir,
        )
        self.assertEqual(ev2.action, "diff")
        self.assertIn("+ITEM_025 = 'ZZZZ_YYYY_XXXX_WWWW_VVVV_UUUU'", ev2.output)

    def test_extract_read_request_binary_and_slice_flags(self) -> None:
        req_bin = extract_read_request({
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/a.pdf", "DocumentOptions": {"StartPage": 1}}}
        })
        self.assertIsNotNone(req_bin)
        assert req_bin is not None
        self.assertTrue(req_bin.is_binary_option)

        req_slice = extract_read_request({
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/a.py", "StartLine": 20, "EndLine": 40}}
        })
        self.assertIsNotNone(req_slice)
        assert req_slice is not None
        self.assertTrue(req_slice.is_sliced)
        self.assertEqual(req_slice.lines_label, "20-40")


if __name__ == "__main__":
    unittest.main()
