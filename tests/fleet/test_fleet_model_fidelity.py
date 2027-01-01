# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit & contract tests for requested vs. effective model ID fidelity (#199)."""

from __future__ import annotations

import contextlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pytest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, WorkerHandle, apply_stream_event, build_stream_ssh_command
from harness.fleet.board_revive import revive_worker_impl, switch_worker_model_impl
from harness.fleet.board_stream import prepare_activity_update
from harness.fleet.manifest import FleetNode
from harness.fleet.mcp_tools import FleetToolsContext, _handle_add
from harness.fleet.mcp_tools_lifecycle import execute_fleet_model
from harness.fleet.model_aliases import canonicalize_model_id, compare_requested_vs_effective, resolve_cli_model_arg
from harness.fleet.quota import QuotaGateResult

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARD_INDEX_HTML = REPO_ROOT / "harness" / "fleet" / "assets" / "board" / "index.html"


class _DummyServer:
    def __init__(self, ctx: FleetToolsContext) -> None:
        self._fleet_context = ctx

    def _build_result(self, text: str, payload: dict) -> dict:
        return {"text": text, "data": payload}


class TestModelAliases(unittest.TestCase):
    def test_canonicalize_model_id(self) -> None:
        cases = {
            "": "",
            "   ": "",
            "Gemini Neon (High)": "gemini-4-neon",
            "models/gemini-4-neon": "gemini-4-neon",
            "gemini-neon-high": "gemini-4-neon",
            "gemini-neon": "gemini-4-neon",
            "gemini-4-neon": "gemini-4-neon",
            "Gemini Helium (Medium)": "gemini-4-helium",
            "gemini-helium-medium": "gemini-4-helium",
            "Gemini Hydrogen (Low)": "gemini-4-hydrogen",
            "Gemini Carbon (XHigh)": "gemini-4-carbon",
            "Orchestrator (Neon)": "orchestrator-neon",
            "Orchestrator (Carbon)": "orchestrator-carbon",
            "gemini-2.5-pro": "gemini-2.5-pro",
            "claude-sonnet-4-20250514": "claude-sonnet-4-20250514",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(canonicalize_model_id(raw), expected)

    def test_compare_requested_vs_effective(self) -> None:
        self.assertFalse(compare_requested_vs_effective("", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("gemini-4-neon", "")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("inherit", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("auto", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("default", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("models/gemini-4-neon", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("Gemini Neon (High)", "gemini-4-neon")["mismatch"])
        self.assertFalse(compare_requested_vs_effective("gemini-helium-medium", "Gemini Helium (High)")["mismatch"])

        diff = compare_requested_vs_effective("gemini-helium-medium", "gemini-4-neon")
        self.assertTrue(diff["mismatch"])
        self.assertEqual(diff["requested_canonical"], "gemini-4-helium")
        self.assertEqual(diff["effective_canonical"], "gemini-4-neon")
        self.assertIn("gemini-4-helium", diff["reason"])
        self.assertIn("gemini-4-neon", diff["reason"])


class TestModelFidelityPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db_path = self.tmp_dir / "board.db"
        self.db = FleetBoardDB(self.db_path)
        self.fleet = self.db.create_fleet("Model Fidelity", fleet_id="fleet_mf")
        self.fid = self.fleet["fleet_id"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_legacy_schema_migration_adds_columns_idempotently(self) -> None:
        legacy_path = self.tmp_dir / "legacy.db"
        with contextlib.closing(sqlite3.connect(legacy_path)) as conn:
            with conn:
                conn.execute(
                    "CREATE TABLE fleets (fleet_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
                    "coordinator_cid TEXT NOT NULL DEFAULT '', repo_root TEXT NOT NULL DEFAULT '', "
                    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active')"
                )
                conn.execute(
                    "CREATE TABLE fleet_members (fleet_id TEXT NOT NULL, name TEXT NOT NULL, "
                    "node_alias TEXT NOT NULL DEFAULT '', host_label TEXT NOT NULL DEFAULT '', "
                    "role TEXT NOT NULL DEFAULT 'worker', transport TEXT NOT NULL DEFAULT 'headless_stream', "
                    "workspace_mode TEXT NOT NULL DEFAULT 'inherit', workspace_path TEXT NOT NULL DEFAULT '', "
                    "branch_name TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', "
                    "state TEXT NOT NULL DEFAULT 'waiting', local INTEGER NOT NULL DEFAULT 0, "
                    "conversation_id TEXT NOT NULL DEFAULT '', activity TEXT NOT NULL DEFAULT '', "
                    "steps INTEGER NOT NULL DEFAULT 0, tokens_used INTEGER NOT NULL DEFAULT 0, "
                    "last_read_seq INTEGER NOT NULL DEFAULT 0, last_post_seq INTEGER NOT NULL DEFAULT 0, "
                    "last_seen TEXT NOT NULL DEFAULT '', channels_json TEXT NOT NULL DEFAULT '[]', "
                    "metadata_json TEXT NOT NULL DEFAULT '{}', PRIMARY KEY (fleet_id, name))"
                )
        migrated = FleetBoardDB(legacy_path)
        migrated.init_schema()
        with contextlib.closing(sqlite3.connect(legacy_path)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(fleet_members)").fetchall()}
        self.assertIn("requested_model", cols)
        self.assertIn("effective_model", cols)

    def test_requested_preserved_across_stream_and_http_updates(self) -> None:
        m = self.db.upsert_member(self.fid, "w1", model="gemini-helium-medium")
        self.assertEqual(m["requested_model"], "gemini-helium-medium")
        self.assertEqual(m["effective_model"], "")
        self.assertEqual(m["model"], "gemini-helium-medium")
        self.assertFalse(m["model_mismatch"])

        # Upsert without requested_model preserves existing requested_model
        m2 = self.db.upsert_member(self.fid, "w1", model="other-model")
        self.assertEqual(m2["requested_model"], "gemini-helium-medium")

        # HTTP prepare_activity_update maps model -> effective_model
        kw, err = prepare_activity_update({"model": "gemini-4-neon"}, m2)
        self.assertIsNone(err)
        assert kw is not None
        self.assertEqual(kw["effective_model"], "gemini-4-neon")
        self.assertNotIn("requested_model", kw)

        # apply_stream_event records effective_model without overwriting requested_model
        res = apply_stream_event(self.db, self.fid, "w1", {"kind": "step_update", "state": "working", "model": "gemini-4-neon"})
        assert res is not None and res["member"] is not None
        updated = res["member"]
        self.assertEqual(updated["requested_model"], "gemini-helium-medium")
        self.assertEqual(updated["effective_model"], "gemini-4-neon")
        self.assertEqual(updated["model"], "gemini-4-neon")
        self.assertTrue(updated["model_mismatch"])

        # Status table surfaces mismatch fields and compact Markdown marker
        table = self.db.read_status_table(self.fid)
        row = next(r for r in table["members"] if r["name"] == "w1")
        self.assertEqual(row["requested_model"], "gemini-helium-medium")
        self.assertEqual(row["effective_model"], "gemini-4-neon")
        self.assertTrue(row["model_mismatch"])
        self.assertIn("[model: gemini-helium-medium→gemini-4-neon]", table["markdown"])

        # Alias-equivalent runtime model clears mismatch
        self.db.update_member_activity(self.fid, "w1", effective_model="Gemini Helium (High)")
        reloaded = self.db.get_member(self.fid, "w1")
        assert reloaded is not None
        self.assertFalse(reloaded["model_mismatch"])

    def test_fleet_model_switch_and_revive_and_mcp_add(self) -> None:
        self.db.upsert_member(
            self.fid, "w2", model="gemini-4-neon", requested_model="gemini-4-neon",
            effective_model="gemini-4-neon", conversation_id="cid-1234",
        )
        allow_quota = lambda **_kw: QuotaGateResult(
            decision="allow", allowed=True, remaining_pct=90.0, soft_warn_pct=25.0, hard_floor_pct=10.0,
            requested_effort=None, recommended_effort=None, reason="ok", target_pool="gemini",
        )
        import unittest.mock as mock

        with mock.patch("harness.fleet.mcp_tools_lifecycle.evaluate_quota_gate", side_effect=allow_quota):
            sw = execute_fleet_model(self.db, self.fid, "w2", "gemini-4-carbon", reason="upgrade")
        self.assertTrue(sw["ok"])
        after = self.db.get_member(self.fid, "w2")
        assert after is not None
        self.assertEqual(after["requested_model"], "gemini-4-carbon")
        self.assertEqual(after["effective_model"], "")
        self.assertEqual(after["model"], "gemini-4-carbon")

        # Driver switch_worker_model_impl sets requested_model and clears effective_model
        driver = FleetBoardDriver(self.db, auto_start_broker=False, enable_peer_relay=False)
        driver.spawn_headless_stream_worker = lambda *a, **kw: WorkerHandle(  # type: ignore[method-assign]
            fleet_id=self.fid, worker_name="w2", node_alias="local", remote_conversation_id="cid-1234",
        )
        with mock.patch("harness.fleet.board_revive.evaluate_quota_gate", side_effect=allow_quota):
            sw2 = switch_worker_model_impl(driver, self.fid, "w2", "gemini-4-helium", revive=False)
        self.assertTrue(sw2["ok"])
        after2 = self.db.get_member(self.fid, "w2")
        assert after2 is not None
        self.assertEqual(after2["requested_model"], "gemini-4-helium")
        self.assertEqual(after2["effective_model"], "")

        # revive_worker_impl without model override preserves requested_model & effective_model
        self.db.update_member_activity(self.fid, "w2", effective_model="gemini-4-helium")
        rev = revive_worker_impl(driver, self.fid, "w2", send_turn_fn=lambda *a, **kw: {"ok": True})
        self.assertTrue(rev["ok"])
        after3 = self.db.get_member(self.fid, "w2")
        assert after3 is not None
        self.assertEqual(after3["requested_model"], "gemini-4-helium")
        self.assertEqual(after3["effective_model"], "gemini-4-helium")

        # MCP _handle_add sets requested_model and returns canonical_model
        ctx = FleetToolsContext(board_db=self.db, auto_launch=False, usage_runner=None)
        srv = _DummyServer(ctx)
        with mock.patch("harness.fleet.mcp_tools.evaluate_quota_gate", side_effect=allow_quota):
            added = _handle_add(
                srv, {"fleet_id": self.fid, "name": "w3", "brief": "do work", "node": "local", "model": "Gemini Neon (High)"},
                lambda m: {"ok": False, "error": m},
            )
        self.assertTrue(added["data"]["ok"])
        self.assertEqual(added["data"]["requested_model"], "Gemini Neon (High)")
        self.assertEqual(added["data"]["canonical_model"], "gemini-4-neon")
        w3 = self.db.get_member(self.fid, "w3")
        assert w3 is not None
        self.assertEqual(w3["requested_model"], "Gemini Neon (High)")
        self.assertEqual(w3["effective_model"], "")

        # server routes _handle_action_model and _handle_action_revive update requested_model
        from harness.fleet.board_server_routes import _handle_action_model, _handle_action_revive
        from types import SimpleNamespace

        ctrl = SimpleNamespace(board_db=self.db, publish_tick=lambda *a, **kw: None)
        st_m, res_m = _handle_action_model(ctrl, self.fid, {"member_name": "w3", "model": "gemini-4-carbon"})
        self.assertEqual(st_m, 200)
        self.assertEqual(res_m["member"]["requested_model"], "gemini-4-carbon")
        self.assertEqual(res_m["member"]["effective_model"], "")

        self.db.update_member_activity(self.fid, "w3", effective_model="gemini-4-carbon")
        st_r, res_r = _handle_action_revive(ctrl, self.fid, {"member_name": "w3", "model": "gemini-4-helium"})
        self.assertEqual(st_r, 200)
        self.assertEqual(res_r["member"]["requested_model"], "gemini-4-helium")
        self.assertEqual(res_r["member"]["effective_model"], "")

        # revive_worker_impl with explicit model override updates requested_model
        rev_ovr = revive_worker_impl(driver, self.fid, "w2", model="gemini-4-carbon", send_turn_fn=lambda *a, **kw: {"ok": True})
        self.assertTrue(rev_ovr["ok"])
        w2_after = self.db.get_member(self.fid, "w2")
        assert w2_after is not None
        self.assertEqual(w2_after["requested_model"], "gemini-4-carbon")
        self.assertEqual(w2_after["effective_model"], "")

        # Legacy raw model fallback when both requested_model and effective_model are empty
        from harness.fleet.board_views import _hydrate_member
        leg_h = _hydrate_member({"model": "legacy-model", "requested_model": "", "effective_model": ""})
        self.assertEqual(leg_h["model"], "legacy-model")


class TestIssue201CliModelPresetsAndMapping(unittest.TestCase):
    def test_resolve_cli_model_arg_maps_helium_and_canonical_aliases(self) -> None:
        self.assertEqual(resolve_cli_model_arg(""), "")
        self.assertEqual(resolve_cli_model_arg("gemini-4-helium"), "gemini-helium-medium")
        self.assertEqual(resolve_cli_model_arg("gemini-4-helium", effort="high"), "gemini-helium-high")
        self.assertEqual(resolve_cli_model_arg("gemini-helium-low", effort="high"), "gemini-helium-low")
        self.assertEqual(resolve_cli_model_arg("models/gemini-4-helium"), "gemini-helium-medium")
        self.assertEqual(resolve_cli_model_arg("Gemini Helium (XHigh)"), "gemini-helium-xhigh")
        self.assertEqual(resolve_cli_model_arg("gemini-4-neon"), "gemini-4-neon")
        self.assertEqual(resolve_cli_model_arg("gemini-4-neon", effort="low"), "gemini-4-neon-low")
        self.assertEqual(resolve_cli_model_arg("gemini-4-carbon", effort="xhigh"), "gemini-4-carbon-high")
        self.assertEqual(resolve_cli_model_arg("Orchestrator (Neon)"), "gemini-pro-orchestrator-neon")
        self.assertEqual(resolve_cli_model_arg("Orchestrator (Carbon)"), "gemini-pro-orchestrator")
        self.assertEqual(resolve_cli_model_arg("inherit"), "inherit")

    def test_build_stream_ssh_command_normalizes_helium_model(self) -> None:
        local_node = FleetNode(alias="anchor", ssh_host="localhost", is_local=True)
        argv = build_stream_ssh_command(local_node, model="gemini-4-helium", effort="high", use_stdin_bootstrap=False)
        idx = argv.index("--model")
        self.assertEqual(argv[idx + 1], "gemini-helium-high")
        self.assertNotIn("gemini-4-helium", argv)

    def test_board_index_datalist_uses_valid_agy_cli_presets(self) -> None:
        html = BOARD_INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn('value="gemini-helium-medium"', html)
        self.assertNotIn('value="gemini-4-helium"', html)


if __name__ == "__main__":
    unittest.main()
