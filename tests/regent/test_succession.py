# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Regent self-succession, lineage following, and regent-watch template (ADR-037)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.automation.templates import (
    AUTOMATION_TEMPLATES,
    scaffold_automation,
    validate_sidecar_config,
)
from harness.regent.state import (
    append_ledger_entry,
    load_regent_ledger,
    load_regent_state,
    save_regent_state,
)
from harness.regent.succession import (
    DEFAULT_MAX_HANDOFF_BYTES,
    REGENT_HANDOFF_PREFIX,
    execute_regent_succession,
    follow_target_lineage,
    prepare_regent_succession,
)


class TestRegentSuccessionAndLineage(unittest.TestCase):
    """Covers Ring 2 lineage following, <3 KiB secret-scrubbed baton, and single-flight succession."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True)
        self.crosstalk_dir = self.ws / ".agents" / "artifacts" / "crosstalk"
        self.crosstalk_dir.mkdir(parents=True)
        self._env = patch.dict(
            os.environ,
            {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _write_outbound(self, cid: str, successor: str) -> None:
        (self.crosstalk_dir / f"outbound_{cid}.json").write_text(
            json.dumps({"conversation_id": successor}),
            encoding="utf-8",
        )

    def test_follow_target_lineage_dry_run_apply_and_cycle_guard(self) -> None:
        save_regent_state("gen1", {"status": "watching", "last_board_seq": 42, "autonomy": "armed"})
        append_ledger_entry("gen1", {"kind": "MACRO", "status": "sent", "message": "check drift"})
        self._write_outbound("gen1", "gen2")
        self._write_outbound("gen2", "gen3")

        preview = follow_target_lineage("gen1", workspace_root=self.ws, state_dir=self.state_dir, apply=False)
        self.assertTrue(preview["followed"])
        self.assertFalse(preview["applied"])
        self.assertFalse(preview["cycle_detected"])
        self.assertEqual(preview["effective_target_cid"], "gen3")
        self.assertEqual(preview["chain"], ["gen1", "gen2", "gen3"])

        applied = follow_target_lineage("gen1", workspace_root=self.ws, state_dir=self.state_dir, apply=True)
        self.assertTrue(applied["applied"])
        old_state = load_regent_state("gen1", state_dir=self.state_dir)
        self.assertTrue(old_state["retired"])
        self.assertEqual(old_state["superseded_by"], "gen3")
        new_state = load_regent_state("gen3", state_dir=self.state_dir)
        self.assertEqual(new_state["prior_target_cid"], "gen2")
        self.assertEqual(new_state["lineage_history"], ["gen1", "gen2"])
        self.assertEqual(new_state["last_board_seq"], 0)
        self.assertFalse(new_state["retired"])
        self.assertEqual(len(load_regent_ledger("gen3", state_dir=self.state_dir)["entries"]), 1)

        # Cycle guard stops cleanly
        self._write_outbound("cyc_a", "cyc_b")
        self._write_outbound("cyc_b", "cyc_a")
        cyc = follow_target_lineage("cyc_a", workspace_root=self.ws, state_dir=self.state_dir, apply=False)
        self.assertTrue(cyc["cycle_detected"])
        self.assertEqual(cyc["chain"], ["cyc_a", "cyc_b"])

    def test_prepare_regent_succession_size_and_redaction(self) -> None:
        save_regent_state(
            "tgt-1",
            {
                "generation": 2,
                "mode": "cold_sovereign",
                "autonomy_override": "armed",
                "last_signals": [{"code": "TRUE_STALL"}],
            },
        )
        secret_tok = "sk-proj-1234567890abcdefghijklmnopqrstuvwxyz123456"
        for idx in range(7):
            append_ledger_entry(
                "tgt-1",
                {"kind": "OPS", "status": "sent", "message_preview": f"entry {idx} token={secret_tok} " + ("x" * 200)},
            )

        prep = prepare_regent_succession(
            "tgt-1",
            workspace_root=self.ws,
            state_dir=self.state_dir,
            regent_cid="reg-old",
        )
        self.assertEqual(prep["prefix"], REGENT_HANDOFF_PREFIX)
        self.assertTrue(prep["baton"].startswith(REGENT_HANDOFF_PREFIX))
        self.assertLessEqual(prep["byte_length"], DEFAULT_MAX_HANDOFF_BYTES)
        self.assertEqual(prep["generation"], 2)
        self.assertEqual(prep["next_generation"], 3)
        self.assertEqual(prep["ledger_tail_count"], 5)
        self.assertIn("SINGLE-FLIGHT", prep["baton"])
        self.assertIn("entry 6", prep["baton"])
        self.assertIn("briefing:", prep["baton"])
        self.assertNotIn(secret_tok, prep["baton"])

    def test_execute_regent_succession_dry_run_and_live(self) -> None:
        save_regent_state("tgt-2", {"generation": 1, "mode": "cold_sovereign"})

        dry = execute_regent_succession(
            "tgt-2",
            workspace_root=self.ws,
            state_dir=self.state_dir,
            regent_cid="reg-1",
            dry_run=True,
        )
        self.assertTrue(dry["success"])
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["dispatched"])
        self.assertEqual(load_regent_state("tgt-2")["generation"], 1)

        live = execute_regent_succession(
            "tgt-2",
            workspace_root=self.ws,
            state_dir=self.state_dir,
            regent_cid="reg-1",
            dry_run=False,
            handoff_runner=lambda ws, baton, **kw: {"success": True, "conversation_id": "reg-2"},
        )
        self.assertTrue(live["success"])
        self.assertTrue(live["dispatched"])
        self.assertEqual(live["successor_regent_cid"], "reg-2")

        st = load_regent_state("tgt-2", state_dir=self.state_dir)
        self.assertEqual(st["generation"], 2)
        self.assertEqual(st["successor_regent_cid"], "reg-2")
        self.assertTrue(st["succession_completed"])
        self.assertEqual(load_regent_ledger("tgt-2", state_dir=self.state_dir)["metrics"]["self_successions"], 1)

    def test_regent_watch_automation_template_disabled_and_valid(self) -> None:
        self.assertIn("regent-watch", AUTOMATION_TEMPLATES)
        cfg_dir = self.root / "cfg"
        cfg_dir.mkdir()
        res = scaffold_automation(
            "regent-watch",
            config_dir=cfg_dir,
            workspace_root=self.ws,
            tz="UTC",
        )
        self.assertFalse(res["enabled"])
        self.assertEqual(res["sidecar_id"], "agyis-regent-watch")
        self.assertEqual(res["schedule"], "CRON_TZ=UTC */5 * * * *")
        ok, errors = validate_sidecar_config(res["config"])
        self.assertTrue(ok, f"Invalid regent-watch sidecar config: {errors}")
        self.assertEqual(
            res["access_grants"],
            [
                "command(agyis regent probe)",
                "command(agyis regent status)",
                "command(agyis regent steer)",
            ],
        )


if __name__ == "__main__":
    unittest.main()
