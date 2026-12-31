# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness.regent.state (ADR-037)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.regent.state import (
    DEFAULT_QUOTA_CACHE_TTL_S,
    MAX_LEDGER_ENTRIES,
    REGENT_STATE_SUBDIR,
    append_ledger_entry,
    list_regent_watches,
    load_quota_cache,
    load_regent_ledger,
    load_regent_state,
    resolve_regent_state_dir,
    save_quota_cache,
    save_regent_ledger,
    save_regent_state,
    update_ledger_metrics,
)


class TestRegentStateAndLedger(unittest.TestCase):
    """Covers atomic state, bounded [REGENT-V1] ledger ring, watch listing, and quota cache."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True)
        self._env = patch.dict(
            os.environ,
            {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_state_roundtrip_and_corrupt_fallback(self) -> None:
        resolved = resolve_regent_state_dir()
        self.assertEqual(resolved, self.state_dir / REGENT_STATE_SUBDIR)
        self.assertTrue(resolved.is_dir())

        self.assertEqual(load_regent_state("cid-missing"), {})

        path = save_regent_state("cid/unsafe:1", {"status": "watching", "autonomy": "advisory"})
        self.assertTrue(path.is_file())
        loaded = load_regent_state("cid/unsafe:1")
        self.assertEqual(loaded["status"], "watching")
        self.assertEqual(loaded["autonomy"], "advisory")
        self.assertIn("updated_at", loaded)

        path.write_text("{corrupt", encoding="utf-8")
        self.assertEqual(load_regent_state("cid/unsafe:1"), {})

    def test_ledger_bounded_ring_and_metrics(self) -> None:
        empty = load_regent_ledger("cid-alpha")
        self.assertEqual(empty["entries"], [])
        self.assertEqual(empty["metrics"]["ticks_total"], 0)

        for i in range(MAX_LEDGER_ENTRIES + 10):
            append_ledger_entry(
                "cid-alpha",
                {"seq": i, "status": "sent" if i % 2 == 0 else "acked"},
            )

        ledger = load_regent_ledger("cid-alpha")
        self.assertEqual(len(ledger["entries"]), MAX_LEDGER_ENTRIES)
        self.assertEqual(ledger["entries"][0]["seq"], 10)
        self.assertEqual(ledger["entries"][-1]["seq"], MAX_LEDGER_ENTRIES + 9)
        self.assertEqual(ledger["metrics"]["steers_sent"], (MAX_LEDGER_ENTRIES + 10) // 2)
        self.assertEqual(ledger["metrics"]["steers_acked"], (MAX_LEDGER_ENTRIES + 10) // 2)

        updated = update_ledger_metrics(
            "cid-alpha",
            mode="cold_sovereign",
            tick_delta=3,
            silent_delta=2,
            false_stalls_delta=1,
            input_tokens=100,
            cache_read_tokens=40,
            output_tokens=25,
            self_succession_delta=1,
            retired=True,
        )
        m = updated["metrics"]
        self.assertEqual(m["mode"], "cold_sovereign")
        self.assertEqual(m["ticks_total"], 3)
        self.assertEqual(m["ticks_silent"], 2)
        self.assertEqual(m["false_stalls_disproved"], 1)
        self.assertEqual(m["regent_input_tokens"], 100)
        self.assertEqual(m["regent_cache_read_tokens"], 40)
        self.assertEqual(m["regent_output_tokens"], 25)
        self.assertEqual(m["self_successions"], 1)
        self.assertIsNotNone(m["retired_at"])

        save_regent_ledger("cid-beta", updated)
        self.assertEqual(load_regent_ledger("cid-beta")["metrics"]["ticks_total"], 3)

    def test_list_watches_filtering_and_limit(self) -> None:
        save_regent_state("cid-1", {"status": "watching"})
        save_regent_state("cid-2", {"status": "watching"})
        save_regent_state("cid-3", {"status": "retired"})
        update_ledger_metrics("cid-2", retired=True)

        active = list_regent_watches()
        self.assertEqual([w["target_cid"] for w in active], ["cid-1"])

        all_watches = list_regent_watches(include_retired=True, limit=2)
        self.assertEqual(len(all_watches), 2)

    def test_quota_cache_ttl(self) -> None:
        self.assertIsNone(load_quota_cache(now_ts=1000.0))
        save_quota_cache({"remaining_pct": 42.5}, now_ts=1000.0)
        hit = load_quota_cache(ttl_s=DEFAULT_QUOTA_CACHE_TTL_S, now_ts=1100.0)
        self.assertEqual(hit, {"remaining_pct": 42.5})
        miss = load_quota_cache(ttl_s=DEFAULT_QUOTA_CACHE_TTL_S, now_ts=1200.0)
        self.assertIsNone(miss)


if __name__ == "__main__":
    unittest.main()
