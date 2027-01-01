# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for v2.2.1 /fleet soak fixes (#201, #202, #203, #204)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

from harness.fleet.board_client import _parse_loopback_board_url, resolve_fleet_data_dir, resolve_remote_board_env
from harness.fleet.board_descriptor import (
    cleanup_descriptor,
    resolve_descriptor_path,
    write_descriptor,
)
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import build_stream_ssh_command
from harness.fleet.board_revive import switch_worker_model_impl
from harness.fleet.board_waiter import wait_for_board_event
from harness.fleet.manifest import FleetNode
from harness.fleet.mcp_tools_lifecycle import execute_fleet_revive
from harness.fleet.model_aliases import resolve_cli_model_arg

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARD_INDEX_HTML = REPO_ROOT / "harness" / "fleet" / "assets" / "board" / "index.html"


def _ok_usage_runner(_cmd: object, _timeout: float) -> subprocess.CompletedProcess[str]:
    payload = {
        "pools": [
            {"pool": "gemini", "remaining_pct": 90.0},
            {"pool": "claude", "remaining_pct": 90.0},
        ]
    }
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(payload), stderr="")


class _FakeRegistry:
    def __init__(self) -> None:
        self._handles: dict[tuple[str, str], object] = {}

    def get(self, fleet_id: str, worker_name: str) -> object | None:
        return self._handles.get((fleet_id, worker_name))


class _FakeReviveDriver:
    def __init__(self, board_db: FleetBoardDB) -> None:
        self.board_db = board_db
        self.registry = _FakeRegistry()
        self.revive_calls: list[dict[str, object]] = []
        self._usage_runner = _ok_usage_runner
        self._policy = None

    def stop_worker(self, _fleet_id: str, _worker_name: str) -> dict[str, object]:
        return {"ok": True}

    def revive_worker(
        self,
        fleet_id: str,
        worker_name: str,
        *,
        model: str = "",
        effort: str = "",
        message: str = "",
    ) -> dict[str, object]:
        self.revive_calls.append(
            {
                "fleet_id": fleet_id,
                "worker_name": worker_name,
                "model": model,
                "effort": effort,
                "message": message,
            }
        )
        return {"ok": True, "revived": True, "model": model, "effort": effort}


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


class TestIssue202WaitEventRelayTelemetry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "board.db"
        self.db = FleetBoardDB(self.db_path)
        self.fid = "flt_wait_tel_202"
        self.db.create_fleet("Wait Event Telemetry", fleet_id=self.fid)
        self.db.upsert_member(self.fid, "coordinator", role="coordinator", state="waiting", local=True)
        self.db.upsert_member(self.fid, "worker-a", role="worker", state="working")

    def test_wait_for_board_event_records_cli_wait_event_telemetry(self) -> None:
        old_ts = (datetime.now(timezone.utc) - timedelta(milliseconds=120)).isoformat().replace("+00:00", "Z")
        msg = self.db.post_message(self.fid, "worker-a", "@coordinator [done] finished slice")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE fleet_messages SET created_at = ? WHERE seq = ?", (old_ts, msg["seq"]))
            conn.commit()
        finally:
            conn.close()

        res = wait_for_board_event(
            self.db,
            self.fid,
            since=0,
            target="coordinator",
            timeout=1.0,
            clock=lambda: 100.0,
            sleeper=lambda _s: None,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["events"]), 1)
        ev = res["events"][0]
        self.assertIsNotNone(ev.get("delivered_at"))
        self.assertGreaterEqual(float(ev.get("relay_latency_ms") or 0.0), 0.0)

        persisted = self.db.read_messages(self.fid, seqs=[msg["seq"]])[0]
        self.assertFalse(persisted["direct_peer"])
        self.assertIsNotNone(persisted["delivered_at"])
        self.assertGreaterEqual(float(persisted["relay_latency_ms"]), 0.0)

    def test_wait_for_board_event_survives_telemetry_sqlite_error(self) -> None:
        msg = self.db.post_message(self.fid, "worker-a", "@coordinator [done] resilient wake")
        orig_record = self.db.record_relay_telemetry

        def _boom(*_args: object, **_kwargs: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        self.db.record_relay_telemetry = _boom  # type: ignore[method-assign]
        try:
            res = wait_for_board_event(
                self.db,
                self.fid,
                since=0,
                target="coordinator",
                timeout=1.0,
                clock=lambda: 100.0,
                sleeper=lambda _s: None,
            )
        finally:
            self.db.record_relay_telemetry = orig_record  # type: ignore[method-assign]
        self.assertTrue(res["ok"])
        self.assertEqual(res["events"][0]["seq"], msg["seq"])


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


class TestIssue204Turn0StoppedRevive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "board.db"
        self.db = FleetBoardDB(self.db_path)
        self.fid = "flt_revive_204"
        self.db.create_fleet("Turn-0 Revive", fleet_id=self.fid)

    def test_switch_worker_model_relaunches_turn0_stopped_worker_without_cid(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-turn0",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
            metadata={"brief": "Fix issue #204 cleanly"},
        )
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-turn0",
            "gemini-helium-medium",
            reason="recover from invalid model id",
            usage_runner=_ok_usage_runner,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["switched"][0]["revived"])
        self.assertEqual(len(driver.revive_calls), 1)
        call = driver.revive_calls[0]
        self.assertEqual(call["model"], "gemini-helium-medium")
        self.assertIn("Fix issue #204 cleanly", str(call["message"]))

    def test_switch_worker_model_recovers_brief_from_board_message_when_metadata_empty(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-board-brief",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
        )
        self.db.post_message(self.fid, "coordinator", "@w-board-brief Real posted brief from board", kind="brief")
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-board-brief",
            "gemini-helium-medium",
            reason="recover turn-0 exit",
            usage_runner=_ok_usage_runner,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["switched"][0]["revived"])
        self.assertEqual(len(driver.revive_calls), 1)
        self.assertIn("Real posted brief from board", str(driver.revive_calls[0]["message"]))

    def test_switch_worker_model_does_not_relaunch_intentionally_suspended_worker_without_cid(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-susp",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
            conversation_id="",
            metadata={"suspended": True},
        )
        driver = _FakeReviveDriver(self.db)
        res = switch_worker_model_impl(
            driver,
            self.fid,
            "w-susp",
            "gemini-helium-medium",
            usage_runner=_ok_usage_runner,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["switched"][0]["revived"])
        self.assertEqual(driver.revive_calls, [])

    def test_execute_fleet_revive_db_only_reports_no_live_driver(self) -> None:
        self.db.upsert_member(
            self.fid,
            "w-cli",
            role="worker",
            transport="headless_stream",
            state="stopped",
            model="gemini-4-helium",
        )
        res = execute_fleet_revive(self.db, self.fid, "w-cli", driver=None, model="gemini-helium-medium")
        self.assertTrue(res["ok"])
        self.assertFalse(res["delegated"])
        self.assertFalse(res["driver_attached"])
        self.assertTrue(res["db_only"])
        self.assertIn("no live FleetBoardDriver attached", res["note"])


if __name__ == "__main__":
    unittest.main()
