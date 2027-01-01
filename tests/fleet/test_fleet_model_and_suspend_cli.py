# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for Phase 3B:
- `fleet_model` MCP tool (driver delegation + `board_db` fallback, D8 quota block/force, `killed` rejection, shard prefix & `"all"`)
- `agyis fleet {model,suspend,revive}` CLI twins (`--json` round-trips, audit posts, error handling)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
import unittest

import pytest

pytestmark = pytest.mark.unit

from harness.cli import main as cli_main
from harness.commands import fleet as fleet_cmd
from harness.commands import fleet_board as fleet_board_cmd
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver
from harness.fleet.mcp_tools import FLEET_MCP_TOOL_NAMES, FleetToolsContext
from harness.fleet.mcp_tools_lifecycle import (
    execute_fleet_model,
    execute_fleet_revive,
    execute_fleet_suspend,
)
from harness.fleet.quota import QuotaPoolSnapshot, _write_quota_cache, clear_quota_cache, resolve_quota_cache_path
from harness.gui.mcp_app import MCPAppServer


def _usage_runner(gemini_pct: float = 84.0, third_party_pct: float = 65.0) -> Any:
    def _runner(_cmd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
        payload = {
            "pools": [
                {"pool": "gemini", "remaining_pct": gemini_pct},
                {"pool": "claude", "remaining_pct": third_party_pct},
            ]
        }
        return subprocess.CompletedProcess([], 0, stdout=json.dumps(payload), stderr="")

    return _runner


def _run_cli(argv: List[str]) -> Tuple[int, str, str]:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            rc = int(cli_main(argv))
        except SystemExit as exc:
            rc = int(exc.code) if isinstance(exc.code, int) else 1
    return rc, out_buf.getvalue(), err_buf.getvalue()


class _DelegatingFakeDriver:
    """Fake driver implementing the exact post-merge `p3-revive-driver` lifecycle methods."""

    def __init__(self, board_db: FleetBoardDB, *, fail_model: bool = False) -> None:
        self.board_db = board_db
        self.fail_model = fail_model
        self.calls: List[Tuple[str, Dict[str, Any]]] = []

    def switch_worker_model(
        self,
        fleet_id: str,
        worker_name: str,
        model: str,
        *,
        effort: str = "",
        reason: str = "",
        force: bool = False,
    ) -> Dict[str, Any]:
        self.calls.append((
            "switch_worker_model",
            {
                "fleet_id": fleet_id,
                "worker_name": worker_name,
                "model": model,
                "effort": effort,
                "reason": reason,
                "force": force,
            },
        ))
        if self.fail_model:
            return {"ok": False, "blocked": True, "gate": "quota_d8", "error": "Driver D8 quota block"}
        updated = self.board_db.update_member_activity(
            fleet_id, worker_name, model=model, activity=f"driver switched -> {model}"
        )
        return {"ok": True, "worker": worker_name, "model": model, "effort": effort, "member": updated}

    def suspend_worker(self, fleet_id: str, worker_name: str, *, reason: str = "idle_suspend") -> Dict[str, Any]:
        self.calls.append(("suspend_worker", {"fleet_id": fleet_id, "worker_name": worker_name, "reason": reason}))
        updated = self.board_db.update_member_activity(
            fleet_id, worker_name, state="stopped", activity=f"driver suspended: {reason}"
        )
        return {"ok": True, "worker": worker_name, "reason": reason, "member": updated}

    def revive_worker(
        self,
        fleet_id: str,
        worker_name: str,
        *,
        message: str = "",
        model: str = "",
        effort: str = "",
        seq: int = 0,
    ) -> Dict[str, Any]:
        self.calls.append((
            "revive_worker",
            {
                "fleet_id": fleet_id,
                "worker_name": worker_name,
                "message": message,
                "model": model,
                "effort": effort,
                "seq": seq,
            },
        ))
        updated = self.board_db.update_member_activity(
            fleet_id, worker_name, state="working", model=model or None, activity="driver revived"
        )
        return {"ok": True, "worker": worker_name, "model": model, "effort": effort, "member": updated}


class _IsolatedEnv:
    def __init__(self, env_updates: Dict[str, str]) -> None:
        self._updates = env_updates
        self._saved: Dict[str, Optional[str]] = {}

    def __enter__(self) -> _IsolatedEnv:
        for k, v in self._updates.items():
            self._saved[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        for k, orig in self._saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig


class TestFleetModelMcpAndLifecycleCLI(unittest.TestCase):
    """Hermetic tests for `fleet_model` MCP tool and `agyis fleet {model,suspend,revive}` CLI twins."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "repo"
        self.state_dir = self.root / "state"
        self.cfg_dir = self.root / "cfg"
        self.brain_dir = self.root / "brain"
        for d in (self.ws, self.state_dir, self.cfg_dir, self.brain_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.board_db = FleetBoardDB(self.root / "board.db")
        self._env = _IsolatedEnv({
            "AGYIS_CONFIG_DIR": str(self.cfg_dir),
            "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
            "AGYIS_DATA_DIR": str(self.root / "data"),
            "AGYIS_FLEET_BOARD_DB": str(self.board_db.db_path),
            "AGYIS_FLEET_BOARD_URL": "",
            "AGYIS_FLEET_TOKEN": "",
            "AGYIS_FLEET_ID": "",
            "AGYIS_FLEET_WORKER": "",
            "AGYIS_FLEET_NODES_FILE": "",
            "AGYIS_RELEASE_CHANNEL": "stable",
            "AGYIS_FLEET_BOARD_V1": "",
            "AGYIS_FEATURE_FLEET_BOARD_V1": "",
        })
        self._env.__enter__()
        self.addCleanup(self._env.__exit__, None, None, None)
        clear_quota_cache()
        self.addCleanup(clear_quota_cache)

        self.fid = "flt_phase3b"
        self.board_db.create_fleet("Phase 3B Fleet", fleet_id=self.fid, repo_root=str(self.ws))
        self.board_db.upsert_member(self.fid, "coordinator", role="coordinator", state="working", local=True, channels=["*"])
        self.board_db.upsert_member(self.fid, "author-1", role="worker", state="waiting", model="gemini-4-helium")
        self.board_db.upsert_member(self.fid, "author-2", role="worker", state="stopped", model="gemini-4-helium")
        self.board_db.upsert_member(self.fid, "verifier", role="verifier", state="waiting", model="gemini-4-helium")
        self.board_db.upsert_member(self.fid, "retired-1", role="worker", state="killed", model="gemini-4-helium")

    def _make_server(self, *, driver: Any = None, gemini_pct: float = 84.0) -> MCPAppServer:
        eff_driver = driver
        if eff_driver is None:
            eff_driver = FleetBoardDriver(self.board_db, enable_peer_relay=False)
            self.addCleanup(eff_driver.close)
        ctx = FleetToolsContext(
            board_db=self.board_db,
            driver=eff_driver,
            state_dir=self.state_dir,
            usage_runner=_usage_runner(gemini_pct=gemini_pct),
        )
        return MCPAppServer(
            brain_dir=self.brain_dir,
            workspace_root=self.ws,
            state_dir=self.state_dir,
            fleet_context=ctx,
        )

    def _call(self, srv: MCPAppServer, name: str, arguments: Dict[str, Any], req_id: int = 1) -> Dict[str, Any]:
        resp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        assert resp is not None
        return resp["result"]

    def _seed_quota_cache(self, gemini_pct: float, third_party_pct: float = 65.0) -> None:
        clear_quota_cache()
        _write_quota_cache(
            resolve_quota_cache_path(),
            [
                QuotaPoolSnapshot(pool="gemini", remaining_pct=gemini_pct),
                QuotaPoolSnapshot(pool="claude", remaining_pct=third_party_pct),
            ],
            cached_at_epoch=time.time(),
        )

    def test_fleet_model_mcp_fallback_single_shard_all_and_audit(self) -> None:
        self.assertIn("fleet_model", FLEET_MCP_TOOL_NAMES)
        self.assertEqual(len(FLEET_MCP_TOOL_NAMES), 9)

        # Minimal driver lacking switch_worker_model exercises clean board_db fallback
        class _MinimalDriver:
            def close(self) -> None:
                pass

        srv = self._make_server(driver=_MinimalDriver(), gemini_pct=84.0)

        # Verify schema exposure via tools/list
        listed = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert listed is not None
        by_name = {t["name"]: t for t in listed["result"]["tools"]}
        self.assertIn("fleet_model", by_name)
        schema = by_name["fleet_model"]["inputSchema"]
        self.assertEqual(set(schema["required"]), {"name", "model"})
        self.assertEqual(schema["properties"]["effort"]["enum"], ["xhigh", "high", "medium", "low"])

        # 1. Exact worker switch
        res_one = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "verifier", "model": "gemini-4-neon", "effort": "high", "reason": "upgrade"},
            req_id=2,
        )
        self.assertNotIn("isError", res_one)
        sc_one = res_one["structuredContent"]
        self.assertTrue(sc_one["ok"])
        self.assertFalse(sc_one["delegated"])
        self.assertEqual(sc_one["targets"], ["verifier"])
        self.assertEqual(sc_one["member"]["model"], "gemini-4-neon")
        self.assertEqual(sc_one["member"]["metadata"]["effective_effort"], "high")
        self.assertEqual(sc_one["member"]["metadata"]["previous_model"], "gemini-4-helium")
        self.assertIn("[control:model]", sc_one["audit_post"]["text"])
        self.assertEqual(sc_one["audit_post"]["kind"], "control")

        # 2. Shard prefix ("author" -> author-1, author-2)
        res_shard = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "author", "model": "gemini-4-carbon", "effort": "medium"},
            req_id=3,
        )
        self.assertNotIn("isError", res_shard)
        sc_shard = res_shard["structuredContent"]
        self.assertEqual(sc_shard["targets"], ["author-1", "author-2"])
        self.assertEqual((self.board_db.get_member(self.fid, "author-1") or {})["model"], "gemini-4-carbon")
        self.assertEqual((self.board_db.get_member(self.fid, "author-2") or {})["model"], "gemini-4-carbon")

        # 3. "all" switches all live workers, skips killed retired-1, ignores coordinator
        res_all = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "all", "model": "gemini-4-hydrogen", "reason": "fleet-wide"},
            req_id=4,
        )
        self.assertNotIn("isError", res_all)
        sc_all = res_all["structuredContent"]
        self.assertEqual(sc_all["targets"], ["author-1", "author-2", "verifier"])
        self.assertEqual(sc_all["skipped_killed"], ["retired-1"])
        self.assertEqual((self.board_db.get_member(self.fid, "retired-1") or {})["model"], "gemini-4-helium")
        self.assertEqual((self.board_db.get_member(self.fid, "coordinator") or {})["model"], "")

    def test_fleet_model_mcp_quota_d8_block_force_and_killed_rejection(self) -> None:
        class _MinimalDriver:
            pass

        srv = self._make_server(driver=_MinimalDriver(), gemini_pct=2.0)

        # D8 hard floor (<5%) blocks without force=True
        blocked = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "author-1", "model": "gemini-4-neon"},
            req_id=10,
        )
        self.assertTrue(blocked["isError"])
        self.assertTrue(blocked["structuredContent"]["blocked"])
        self.assertEqual(blocked["structuredContent"]["gate"], "quota_d8")
        self.assertEqual((self.board_db.get_member(self.fid, "author-1") or {})["model"], "gemini-4-helium")

        # force=True bypasses D8 hard floor cleanly
        forced = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "author-1", "model": "gemini-4-neon", "force": True, "reason": "emergency"},
            req_id=11,
        )
        self.assertNotIn("isError", forced)
        self.assertTrue(forced["structuredContent"]["ok"])
        self.assertEqual(forced["structuredContent"]["quota"]["decision"], "allow_forced")
        self.assertEqual((self.board_db.get_member(self.fid, "author-1") or {})["model"], "gemini-4-neon")

        # Killed worker is strictly refused (even with force=True)
        killed_err = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "retired-1", "model": "gemini-4-neon", "force": True},
            req_id=12,
        )
        self.assertTrue(killed_err["isError"])
        self.assertTrue(killed_err["structuredContent"]["killed_rejected"])

        # Killed-only shard prefix is also refused
        killed_shard = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "retired", "model": "gemini-4-neon"},
            req_id=13,
        )
        self.assertTrue(killed_shard["isError"])
        self.assertTrue(killed_shard["structuredContent"]["killed_rejected"])

        # Unknown worker, unknown fleet, and invalid effort return isError=True
        missing = self._call(srv, "fleet_model", {"fleet_id": self.fid, "name": "ghost", "model": "gemini-4-neon"}, req_id=14)
        self.assertTrue(missing["isError"])
        missing_fleet = self._call(
            srv,
            "fleet_model",
            {"fleet_id": "flt_unknown_999", "name": "author-1", "model": "gemini-4-neon"},
            req_id=16,
        )
        self.assertTrue(missing_fleet["isError"])
        self.assertIn("flt_unknown_999", missing_fleet["content"][0]["text"])
        bad_eff = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "author-1", "model": "gemini-4-neon", "effort": "ultra"},
            req_id=15,
        )
        self.assertTrue(bad_eff["isError"])

    def test_driver_delegation_for_model_suspend_and_revive(self) -> None:
        fake_driver = _DelegatingFakeDriver(self.board_db)
        srv = self._make_server(driver=fake_driver, gemini_pct=84.0)

        # 1. MCP fleet_model delegates to driver.switch_worker_model
        res_m = self._call(
            srv,
            "fleet_model",
            {"fleet_id": self.fid, "name": "author", "model": "gemini-4-neon", "effort": "xhigh", "reason": "perf", "force": True},
            req_id=20,
        )
        self.assertNotIn("isError", res_m)
        sc_m = res_m["structuredContent"]
        self.assertTrue(sc_m["delegated"])
        self.assertEqual(sc_m["targets"], ["author-1", "author-2"])
        self.assertEqual(len(fake_driver.calls), 2)
        self.assertEqual(fake_driver.calls[0][0], "switch_worker_model")
        self.assertEqual(fake_driver.calls[0][1]["effort"], "xhigh")
        self.assertTrue(fake_driver.calls[0][1]["force"])

        # 2. execute_fleet_suspend delegates to driver.suspend_worker
        res_s = execute_fleet_suspend(self.board_db, self.fid, "verifier", driver=fake_driver, reason="cost_save")
        self.assertTrue(res_s["ok"])
        self.assertTrue(res_s["delegated"])
        self.assertEqual(fake_driver.calls[-1], ("suspend_worker", {"fleet_id": self.fid, "worker_name": "verifier", "reason": "cost_save"}))
        self.assertEqual((self.board_db.get_member(self.fid, "verifier") or {})["state"], "stopped")

        # 3. execute_fleet_revive delegates to driver.revive_worker
        res_r = execute_fleet_revive(
            self.board_db, self.fid, "verifier", driver=fake_driver, message="resume checks", model="gemini-4-neon", effort="high", seq=7
        )
        self.assertTrue(res_r["ok"])
        self.assertTrue(res_r["delegated"])
        self.assertEqual(
            fake_driver.calls[-1],
            ("revive_worker", {"fleet_id": self.fid, "worker_name": "verifier", "message": "resume checks", "model": "gemini-4-neon", "effort": "high", "seq": 7}),
        )
        self.assertEqual((self.board_db.get_member(self.fid, "verifier") or {})["state"], "working")

        # 4. Killed worker rejected BEFORE delegating to driver
        pre_calls = len(fake_driver.calls)
        self.assertFalse(execute_fleet_model(self.board_db, self.fid, "retired-1", "gemini-4-neon", driver=fake_driver)["ok"])
        self.assertFalse(execute_fleet_suspend(self.board_db, self.fid, "retired-1", driver=fake_driver)["ok"])
        self.assertFalse(execute_fleet_revive(self.board_db, self.fid, "retired-1", driver=fake_driver)["ok"])
        self.assertEqual(len(fake_driver.calls), pre_calls)

        # 5. Driver failure propagates cleanly as isError=True
        fail_srv = self._make_server(driver=_DelegatingFakeDriver(self.board_db, fail_model=True))
        fail_res = self._call(fail_srv, "fleet_model", {"fleet_id": self.fid, "name": "author-1", "model": "gemini-4-neon"}, req_id=21)
        self.assertTrue(fail_res["isError"])
        self.assertEqual(fail_res["structuredContent"]["gate"], "quota_d8")

    def test_cli_fleet_model_suspend_revive_json_round_trip(self) -> None:
        db_str = str(self.board_db.db_path)

        # 1. Healthy quota cache -> `agyis fleet model` succeeds and posts [control:model]
        self.assertTrue({"model", "suspend", "revive"}.issubset(fleet_board_cmd.BOARD_WRITE_CMDS))
        self.assertTrue(callable(fleet_cmd.cmd_fleet))
        self._seed_quota_cache(gemini_pct=88.0)
        rc_req, _out_req, err_req = _run_cli(["fleet", "model", "author-1", "--fleet", self.fid, "--db", db_str])
        self.assertNotEqual(rc_req, 0)
        self.assertIn("--model", err_req)
        rc_m, out_m, err_m = _run_cli([
            "fleet", "model", "author-1", "--model", "gemini-4-neon", "--effort", "high",
            "--reason", "quota rebalance", "--fleet", self.fid, "--db", db_str, "--json",
        ])
        self.assertEqual(rc_m, 0, err_m)
        data_m = json.loads(out_m)
        self.assertTrue(data_m["ok"])
        self.assertEqual(data_m["model"], "gemini-4-neon")
        self.assertEqual(data_m["effort"], "high")
        self.assertEqual(data_m["reason"], "quota rebalance")
        self.assertEqual(data_m["member"]["model"], "gemini-4-neon")
        self.assertEqual(data_m["member"]["metadata"]["effective_effort"], "high")
        self.assertIn("[control:model]", data_m["audit_post"]["text"])

        # 2. Hard-floor quota cache -> blocked without --force, allowed with --force
        self._seed_quota_cache(gemini_pct=2.5)
        rc_blk, out_blk, _ = _run_cli([
            "fleet", "model", "author-1", "--model", "gemini-4-carbon", "--fleet", self.fid, "--db", db_str, "--json",
        ])
        self.assertEqual(rc_blk, 1)
        blk_data = json.loads(out_blk)
        self.assertFalse(blk_data["ok"])
        self.assertEqual(blk_data["gate"], "quota_d8")

        rc_frc, out_frc, err_frc = _run_cli([
            "fleet", "model", "author-1", "--model", "gemini-4-carbon", "--force", "--fleet", self.fid, "--db", db_str, "--json",
        ])
        self.assertEqual(rc_frc, 0, err_frc)
        self.assertTrue(json.loads(out_frc)["ok"])

        # 3. `agyis fleet suspend` marks stopped + posts [control:suspend]
        rc_s, out_s, err_s = _run_cli([
            "fleet", "suspend", "author-1", "--reason", "idle_pause", "--fleet", self.fid, "--db", db_str, "--json",
        ])
        self.assertEqual(rc_s, 0, err_s)
        data_s = json.loads(out_s)
        self.assertTrue(data_s["ok"])
        self.assertEqual(data_s["member"]["state"], "stopped")
        self.assertTrue(data_s["member"]["metadata"]["suspended"])
        self.assertIn("[control:suspend]", data_s["audit_post"]["text"])

        # 4. `agyis fleet revive` restores waiting state, updates model/effort, posts [control:revive]
        rc_r, out_r, err_r = _run_cli([
            "fleet", "revive", "author-1", "--message", "finish unit tests",
            "--model", "gemini-4-helium", "--effort", "medium", "--fleet", self.fid, "--db", db_str, "--json",
        ])
        self.assertEqual(rc_r, 0, err_r)
        data_r = json.loads(out_r)
        self.assertTrue(data_r["ok"])
        self.assertEqual(data_r["member"]["state"], "waiting")
        self.assertEqual(data_r["member"]["model"], "gemini-4-helium")
        self.assertEqual(data_r["member"]["metadata"]["effective_effort"], "medium")
        self.assertFalse(data_r["member"]["metadata"]["suspended"])
        self.assertIn("[control:revive]", data_r["audit_post"]["text"])

        # 5. Killed worker rejected by all 3 CLI twins
        self._seed_quota_cache(gemini_pct=88.0)
        for cmd in (
            ["fleet", "model", "retired-1", "--model", "gemini-4-neon", "--fleet", self.fid, "--db", db_str, "--json"],
            ["fleet", "suspend", "retired-1", "--fleet", self.fid, "--db", db_str, "--json"],
            ["fleet", "revive", "retired-1", "--fleet", self.fid, "--db", db_str, "--json"],
        ):
            rc_k, out_k, _ = _run_cli(cmd)
            self.assertEqual(rc_k, 1, f"Expected failure for {cmd}")
            self.assertTrue(json.loads(out_k)["killed_rejected"])

        # 6. Bare `agyis fleet` usage prints model|suspend|revive
        rc_u, _out_u, err_u = _run_cli(["fleet"])
        self.assertEqual(rc_u, 1)
        for token in ("model", "suspend", "revive"):
            self.assertIn(token, err_u)


if __name__ == "__main__":
    unittest.main()
