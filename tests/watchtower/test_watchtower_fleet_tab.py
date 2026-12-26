# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Watchtower v2.2 Fleet & Cloud live binding, MCP App tab, and Mobile/CLI fallback."""

from __future__ import annotations

import datetime
import importlib.resources
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.status import write_fleet_nodes_snapshot
from harness.gui.mcp_app import MCPAppServer
from harness.watchtower import (
    FLEET_CLOUD_SCHEMA_VERSION,
    FLEET_EMPTY_GUIDANCE,
    MAX_MCP_STATE_BYTES,
    WatchtowerEngine,
    probe_ring4a_sessions,
)
from harness.watchtower.fleet_cloud import load_fleet_board_summary, load_local_subswarms_summary

_BANNED_MCP_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b"
    r"|Roboto|transition:\s*all|Math\.random|\bfetch\s*\(|localStorage|indexedDB",
    re.IGNORECASE,
)
_PERSONAL_RE = re.compile(r"/home/[a-z0-9._-]+/|/Users/[a-z0-9._-]+/", re.IGNORECASE)


def _iso_utc(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _write_transcript(brain_dir: Path, cid: str, events: list[dict], *, mtime: float) -> Path:
    tf = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
    tf.parent.mkdir(parents=True, exist_ok=True)
    tf.write_text("\n".join(json.dumps(ev) for ev in events) + "\n", encoding="utf-8")
    os.utime(tf, (mtime, mtime))
    return tf


class _EnvSandbox:
    """Hermetic env isolator restoring modified variables cleanly on exit."""

    def __init__(self, overrides: dict[str, str | None]) -> None:
        self._overrides = overrides
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> _EnvSandbox:
        for key, val in self._overrides.items():
            self._saved[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        return self

    def __exit__(self, *_: object) -> None:
        for key, orig in self._saved.items():
            if orig is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = orig


def _make_populated_fixture(
    root: Path,
    *,
    now: float,
    anchor: str,
    nodes: list[dict],
    quota: dict,
    claude_model: str,
    claude_age_s: float,
    claude_tokens: int,
) -> tuple[Path, Path, Path, Path]:
    brain_dir = root / "brain"
    state_dir = root / "state"
    ws_dir = root / "workspace"
    jobs_db_path = root / "fleet" / "jobs.db"
    state_dir.mkdir(parents=True, exist_ok=True)
    ws_dir.mkdir(parents=True, exist_ok=True)

    # 1. Atomic Ring 3 fleet_nodes.json snapshot
    snap = {
        "schema_version": "fleet.nodes.v1",
        "generated_at": _iso_utc(now - 25.0),
        "anchor": anchor,
        "summary": {
            "total_nodes": len(nodes),
            "reachable_nodes": sum(1 for n in nodes if n.get("reachable")),
            "unreachable_nodes": sum(1 for n in nodes if not n.get("reachable")),
            "virtual_targets_enabled": 1,
        },
        "nodes": nodes,
        "virtual_targets": [
            {"target_id": "cloud:gemini-api", "kind": "cloud", "surface": "4b", "capabilities": ["burst"], "enabled": True}
        ],
        "quota": quota,
    }
    write_fleet_nodes_snapshot(snap, snapshot_path=state_dir / "fleet_nodes.json")

    # 2. Persistent WAL jobs.db
    db = FleetJobsDB(db_path=jobs_db_path)
    db.create_job(
        job_id="flt_r4b_run",
        ring="ring4b",
        target="cloud:gemini-api:antigravity-preview-09-2026",
        mode="cloud_4b",
        status="running",
        prompt_summary="Run integration sweep for module alpha",
        branch_or_pr="PR #42",
        token_budget=150000,
        tokens_used=45000,
    )
    ledger_dir = ws_dir / ".agents" / "artifacts" / "fleet"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    pass_ledger = ledger_dir / "harvest_flt_r4b_done.md"
    pass_ledger.write_text(
        "# Operator Ledger — Cloud Harvest `flt_r4b_done`\n\n"
        f"- **Generated**: `{_iso_utc(now - 120.0)}`\n"
        "- **Source**: `PR #41` (`pr`)\n"
        "- **Gate 2 Verdict**: **`PASS`**\n",
        encoding="utf-8",
    )
    db.create_job(
        job_id="flt_r4b_done",
        ring="ring4b",
        target="cloud:gemini-api:antigravity-preview-09-2026",
        mode="cloud_4b",
        status="completed",
        prompt_summary="Refactor cache index",
        branch_or_pr="PR #41",
        token_budget=100000,
        tokens_used=62000,
        result={
            "harvest": {
                "gate2_passed": True,
                "ledger_path": str(pass_ledger),
                "harvested_at": _iso_utc(now - 120.0),
            }
        },
    )
    db.create_job(
        job_id="flt_r4b_pend",
        ring="ring4b",
        target="cloud:gemini-api:antigravity-preview-09-2026",
        mode="cloud_4b",
        status="completed",
        prompt_summary="Draft docs update awaiting local harvest",
        branch_or_pr="PR #43",
        token_budget=80000,
        tokens_used=20000,
    )

    # 3. Real 3P Claude transcript inside brain_dir
    _write_transcript(
        brain_dir,
        "11111111-2222-3333-4444-555555555555",
        [
            {
                "type": "USER_INPUT",
                "content": "Review Ring 4 harvest ledger",
                "created_at": _iso_utc(now - claude_age_s - 5.0),
                "model": claude_model,
            },
            {
                "type": "PLANNER_RESPONSE",
                "content": "Checking Gate 2 certification.",
                "created_at": _iso_utc(now - claude_age_s),
                "model": claude_model,
                "input_tokens": 5000,
                "cache_read_tokens": claude_tokens - 5000,
                "output_tokens": 800,
            },
        ],
        mtime=now - claude_age_s,
    )
    return brain_dir, state_dir, ws_dir, jobs_db_path


class TestWatchtowerFleetCloudTab(unittest.TestCase):
    """Hermetic tests covering empty state, populated multi-fixtures, UI bundle, and mobile text fallback."""

    def test_unconfigured_empty_state_has_zero_fakes_and_does_not_create_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain_dir = root / "brain"
            state_dir = root / "state"
            ws_dir = root / "ws"
            brain_dir.mkdir()
            state_dir.mkdir()
            ws_dir.mkdir()
            missing_db = root / "absent_fleet" / "jobs.db"

            with _EnvSandbox({
                "AGYIS_FLEET_JOBS_DB": None,
                "AGYIS_FLEET_BOARD_DB": None,
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                "AGYIS_FEATURE_WATCHTOWER_V2": "1",
            }):
                engine = WatchtowerEngine(
                    brain_dir=brain_dir,
                    state_dir=state_dir,
                    telemetry_db=root / "none_tel.db",
                    opencode_db=root / "none_oc.db",
                    repo_roots=[],
                    enable_systemd_probe=False,
                    enable_disk_probe=False,
                    home_dir=root,
                    jobs_db=missing_db,
                    workspace_root=ws_dir,
                )
                state = engine.get_state(force_slow=True)
                fc = state["fleet_cloud"]
                self.assertEqual(fc["schema_version"], FLEET_CLOUD_SCHEMA_VERSION)
                self.assertFalse(fc["configured"])
                self.assertEqual(fc["nodes"], [])
                self.assertEqual(fc["jobs"], [])
                self.assertEqual(fc["ring4a"]["sessions"], [])
                self.assertFalse(fc["sources"]["fleet_nodes_present"])
                self.assertFalse(fc["sources"]["jobs_db_present"])
                self.assertFalse(fc["sources"]["board_db_present"])
                self.assertFalse(fc["sources"]["subswarms_present"])
                self.assertEqual(fc["board_summary"]["active_fleets"], 0)
                self.assertEqual(fc["sub_swarms"]["total_subswarms"], 0)
                self.assertIsNone(fc["cache_ttl"]["third_party_ttl"])
                self.assertEqual(fc["empty_guidance"], FLEET_EMPTY_GUIDANCE)
                # Strictly read-only: missing jobs.db and board.db must NEVER be created on disk
                self.assertFalse(missing_db.exists())
                self.assertFalse((root / ".local" / "share" / "agyis" / "fleet" / "board.db").exists())

                srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})
                st_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_watchtower_state", "arguments": {"refresh": False}},
                })
                assert st_resp is not None
                txt = st_resp["result"]["content"][0]["text"]
                self.assertIn("### Fleet & Cloud", txt)
                self.assertIn("Unconfigured", txt)
                self.assertIn("agyis fleet init && agyis fleet status", txt)
                self.assertNotIn("[ONLINE]", txt)

                br_resp = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "run_watchtower_brief", "arguments": {"backend": "heuristic"}},
                })
                assert br_resp is not None
                br_txt = br_resp["result"]["content"][0]["text"]
                self.assertIn("agyis fleet init && agyis fleet status", br_txt)

    def test_populated_multi_fixture_ring3_ring4_jobs_3p_ttl_and_ring4a_failopen(self) -> None:
        now = time.time()

        # Fixture A: warm Sonnet 3P TTL, healthy quota, 1 online + 1 offline node, live Ring 4A JSON
        with tempfile.TemporaryDirectory() as tmp_a:
            root_a = Path(tmp_a)
            nodes_a = [
                {
                    "alias": "node-anchor-1",
                    "ssh_host": "local",
                    "role": "anchor",
                    "hardware_tags": ["cuda", "ram64"],
                    "is_local": True,
                    "enabled": True,
                    "reachable": True,
                    "latency_ms": 8.4,
                    "hostname": "host-anchor-1",
                    "cpu_cores": 16,
                    "cpu_load": "1.15",
                    "ram_used_mb": 16384,
                    "ram_total_mb": 65536,
                    "gpu": "GPU-A, 2048 MiB, 24564 MiB",
                    "disk_root": "120G/1.0T (12%)",
                    "remote_control_daemon": "active",
                    "active_ls_count": 3,
                    "git_repos": [
                        {"path": str(root_a / "repo-a"), "branch": "develop", "head": "1b0694b", "dirty_count": 2, "dirty": True}
                    ],
                },
                {
                    "alias": "node-worker-2",
                    "ssh_host": "worker-2.lan",
                    "role": "worker",
                    "hardware_tags": ["vulkan"],
                    "is_local": False,
                    "enabled": True,
                    "reachable": False,
                    "latency_ms": 500.0,
                    "error": "ssh timeout",
                },
            ]
            quota_a = {
                "decision": "allow",
                "allowed": True,
                "remaining_pct": 74.0,
                "soft_warn_pct": 20.0,
                "hard_floor_pct": 5.0,
                "downgraded": False,
                "fail_open": False,
                "pools": [{"pool": "gemini", "remaining_pct": 74.0}],
                "warnings": [],
            }
            brain_a, state_a, ws_a, jobs_a = _make_populated_fixture(
                root_a,
                now=now,
                anchor="node-anchor-1",
                nodes=nodes_a,
                quota=quota_a,
                claude_model="claude-sonnet-5-5",
                claude_age_s=45.0,
                claude_tokens=120_000,
            )

            # Add an extra FAIL harvest ledger on disk to prove workspace ledger scan merges cleanly
            (ws_a / ".agents" / "artifacts" / "fleet" / "harvest_pr99.md").write_text(
                "# Operator Ledger — Cloud Harvest `pr99`\n\n"
                f"- **Generated**: `{_iso_utc(now - 300.0)}`\n"
                "- **Source**: `PR #99` (`pr`)\n"
                "- **Gate 2 Verdict**: **`FAIL`**\n",
                encoding="utf-8",
            )

            def _ring4a_ok(_cmd: object, _timeout: float) -> subprocess.CompletedProcess[str]:
                payload = [{"id": "r4a-01", "title": "Cloud Fix", "status": "running", "branch_or_pr": "PR #88"}]
                return subprocess.CompletedProcess(args=["agy"], returncode=0, stdout=json.dumps(payload), stderr="")

            # Seed real WAL board.db + local nested sub-swarm hermetically inside root_a
            board_db_a = root_a / ".local" / "share" / "agyis" / "fleet" / "board.db"
            bdb_a = FleetBoardDB(db_path=board_db_a)
            f_live = bdb_a.create_fleet("Wave 10 Hive Mesh", fleet_id="flt_hive_a")
            bdb_a.upsert_member(f_live["fleet_id"], "lead-1", node_alias="node-anchor-1", state="working")
            bdb_a.upsert_member(f_live["fleet_id"], "worker-2", node_alias="node-worker-2", state="waiting")
            bdb_a.create_fleet("Old Fleet", fleet_id="flt_done_a", status="done")

            sub_dir_a = brain_a / "sub-cid-a" / ".system_generated" / "swarm"
            sub_dir_a.mkdir(parents=True, exist_ok=True)
            (sub_dir_a / "members.json").write_text(json.dumps({
                "title": "Desktop Sub-Swarm Alpha",
                "members": {
                    "coordinator": {"role": "coordinator", "state": "waiting"},
                    "w-ui": {"role": "worker", "state": "working"},
                },
            }), encoding="utf-8")
            (sub_dir_a / "board.jsonl").write_text(
                json.dumps({"seq": 7, "agent": "w-ui", "text": "building refresh"}) + "\n",
                encoding="utf-8",
            )

            with _EnvSandbox({"AGYIS_FLEET_JOBS_DB": str(jobs_a), "AGYIS_FLEET_BOARD_DB": None}):
                eng_a = WatchtowerEngine(
                    brain_dir=brain_a,
                    state_dir=state_a,
                    telemetry_db=root_a / "missing.db",
                    opencode_db=root_a / "missing_oc.db",
                    repo_roots=[],
                    enable_systemd_probe=False,
                    enable_disk_probe=False,
                    home_dir=root_a,
                    workspace_root=ws_a,
                    ring4a_runner=_ring4a_ok,
                )
                fc_a = eng_a.get_state(force_slow=True)["fleet_cloud"]

            self.assertTrue(fc_a["configured"])
            self.assertTrue(fc_a["sources"]["board_db_present"])
            self.assertTrue(fc_a["sources"]["subswarms_present"])
            self.assertEqual(fc_a["board_summary"]["active_fleets"], 1)
            self.assertEqual(fc_a["board_summary"]["total_fleets"], 2)
            self.assertEqual(fc_a["board_summary"]["working_members"], 1)
            self.assertEqual(fc_a["board_summary"]["total_members"], 2)
            self.assertEqual(fc_a["board_summary"]["latest_fleet_title"], "Wave 10 Hive Mesh")
            self.assertEqual(fc_a["sub_swarms"]["active_subswarms"], 1)
            self.assertEqual(fc_a["sub_swarms"]["total_subswarms"], 1)
            self.assertEqual(fc_a["sub_swarms"]["active_subworkers"], 2)
            self.assertEqual(fc_a["sub_swarms"]["swarms"][0]["title"], "Desktop Sub-Swarm Alpha")
            self.assertEqual(fc_a["sub_swarms"]["swarms"][0]["head"], 7)

            # Hermetic isolation sanity check: explicit home_dir with no DB/swarms never leaks host state
            with tempfile.TemporaryDirectory() as iso_tmp:
                iso_root = Path(iso_tmp)
                with _EnvSandbox({"AGYIS_FLEET_BOARD_DB": None}):
                    iso_bs = load_fleet_board_summary(home_dir=iso_root, home_dir_is_explicit=True)
                    iso_sw = load_local_subswarms_summary(home_dir=iso_root, home_dir_is_explicit=True)
                self.assertFalse(iso_bs["available"])
                self.assertEqual(iso_bs["active_fleets"], 0)
                self.assertFalse(iso_sw["available"])
                self.assertEqual(iso_sw["total_subswarms"], 0)
            self.assertEqual(fc_a["anchor"], "node-anchor-1")
            self.assertEqual(fc_a["summary"]["total_nodes"], 2)
            self.assertEqual(fc_a["summary"]["reachable_nodes"], 1)
            self.assertEqual(fc_a["summary"]["total_jobs"], 3)
            self.assertEqual(fc_a["summary"]["active_jobs"], 1)
            self.assertEqual(fc_a["summary"]["ring4b_jobs"], 3)
            self.assertEqual(fc_a["summary"]["ring4a_sessions"], 1)
            self.assertEqual(fc_a["nodes"][0]["git_repos"][0]["path"], "~/repo-a")
            self.assertEqual(fc_a["quota"]["remaining_pct"], 74.0)
            self.assertEqual(fc_a["quota"]["decision"], "allow")
            self.assertEqual(fc_a["anchor_ledger"]["gate2_passed"], 1)
            self.assertEqual(fc_a["anchor_ledger"]["gate2_failed"], 1)
            self.assertEqual(fc_a["anchor_ledger"]["pending_harvest"], 1)

            tp_a = fc_a["cache_ttl"]["third_party_ttl"]
            self.assertIsNotNone(tp_a)
            self.assertFalse(tp_a["is_cold"])
            self.assertEqual(tp_a["state"], "warm")
            self.assertIn("3P CACHE ", tp_a["label"])
            fk_a = fc_a["cache_ttl"]["fork_cold_prefill"]
            self.assertIsNotNone(fk_a)
            self.assertEqual(fk_a["context_tokens"], 120_000)
            self.assertIn("FORK COLD:", fk_a["label"])

        # Fixture B: distinct nodes, hard-floor blocked quota, cold Opus 3P TTL, Ring 4A Usage-help & OSError fail-open
        with tempfile.TemporaryDirectory() as tmp_b:
            root_b = Path(tmp_b)
            nodes_b = [
                {
                    "alias": "edge-west",
                    "ssh_host": "edge-west.example",
                    "role": "compute",
                    "hardware_tags": ["arm"],
                    "is_local": False,
                    "enabled": True,
                    "reachable": True,
                    "latency_ms": 22.0,
                    "cpu_cores": 8,
                    "cpu_load": "0.40",
                    "ram_used_mb": 4096,
                    "ram_total_mb": 16384,
                    "gpu": "none",
                    "disk_root": "40G/256G (16%)",
                    "remote_control_daemon": "inactive",
                    "active_ls_count": 0,
                    "git_repos": [],
                },
            ]
            quota_b = {
                "decision": "block",
                "allowed": False,
                "remaining_pct": 3.5,
                "soft_warn_pct": 20.0,
                "hard_floor_pct": 5.0,
                "downgraded": True,
                "recommended_effort": "medium",
                "fail_open": False,
                "pools": [{"pool": "3p", "remaining_pct": 3.5}],
                "warnings": ["Hard floor reached"],
            }
            brain_b, state_b, ws_b, jobs_b = _make_populated_fixture(
                root_b,
                now=now,
                anchor="edge-west",
                nodes=nodes_b,
                quota=quota_b,
                claude_model="claude-opus-5-5",
                claude_age_s=420.0,
                claude_tokens=100_000,
            )

            def _ring4a_usage(_cmd: object, _timeout: float) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(
                    args=["agy"], returncode=0, stdout="Usage: agy agentview [search] [flags]\n\nFlags:\n", stderr=""
                )

            with _EnvSandbox({"AGYIS_FLEET_JOBS_DB": str(jobs_b)}):
                eng_b = WatchtowerEngine(
                    brain_dir=brain_b,
                    state_dir=state_b,
                    telemetry_db=root_b / "missing.db",
                    opencode_db=root_b / "missing_oc.db",
                    repo_roots=[],
                    enable_systemd_probe=False,
                    enable_disk_probe=False,
                    home_dir=root_b,
                    workspace_root=ws_b,
                    ring4a_runner=_ring4a_usage,
                )
                fc_b = eng_b.get_state(force_slow=True)["fleet_cloud"]

            self.assertEqual([n["alias"] for n in fc_b["nodes"]], ["edge-west"])
            self.assertEqual(fc_b["quota"]["decision"], "block")
            self.assertEqual(fc_b["quota"]["remaining_pct"], 3.5)
            self.assertTrue(fc_b["quota"]["downgraded"])
            self.assertEqual(fc_b["ring4a"]["sessions"], [])
            self.assertFalse(fc_b["ring4a"]["available"])

            # Hermetic isolation: explicit home_dir=None must never leak host board.db or sub-swarms
            with _EnvSandbox({"AGYIS_FLEET_BOARD_DB": None}):
                iso_bs = load_fleet_board_summary(home_dir=None, home_dir_is_explicit=True)
                iso_ss = load_local_subswarms_summary(home_dir=None, home_dir_is_explicit=True)
            self.assertFalse(iso_bs["available"])
            self.assertEqual(iso_bs["active_fleets"], 0)
            self.assertEqual(iso_bs["total_fleets"], 0)
            self.assertFalse(iso_ss["available"])
            self.assertEqual(iso_ss["active_subswarms"], 0)
            tp_b = fc_b["cache_ttl"]["third_party_ttl"]
            self.assertIsNotNone(tp_b)
            self.assertTrue(tp_b["is_cold"])
            self.assertEqual(tp_b["label"], "COLD (+$0.48 rewrite)")

            def _ring4a_missing(_cmd: object, _timeout: float) -> subprocess.CompletedProcess[str]:
                raise FileNotFoundError("agy not installed")

            missing_res = probe_ring4a_sessions(runner=_ring4a_missing, timeout=1.0)
            self.assertFalse(missing_res["available"])
            self.assertEqual(missing_res["sessions"], [])
            self.assertIn("failing open", missing_res["warning"])

    def test_mobile_cli_markdown_fallback_and_mcp_size_cap(self) -> None:
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nodes = [
                {
                    "alias": "anchor-desk",
                    "ssh_host": "local",
                    "role": "anchor",
                    "hardware_tags": ["cuda"],
                    "is_local": True,
                    "enabled": True,
                    "reachable": True,
                    "latency_ms": 5.0,
                    "cpu_cores": 24,
                    "cpu_load": "0.85",
                    "ram_used_mb": 20480,
                    "ram_total_mb": 65536,
                    "gpu": "GPU-Pro, 1024 MiB, 24564 MiB",
                    "disk_root": "200G/2.0T (10%)",
                    "remote_control_daemon": "active",
                    "active_ls_count": 2,
                    "git_repos": [{"path": str(root / "proj"), "branch": "develop", "head": "1b0694b", "dirty_count": 1, "dirty": True}],
                },
                {
                    "alias": "deck-mobile",
                    "ssh_host": "deck.lan",
                    "role": "handheld",
                    "is_local": False,
                    "enabled": True,
                    "reachable": False,
                    "latency_ms": 200.0,
                    "error": "host asleep",
                },
            ]
            quota = {
                "decision": "soft_warn",
                "allowed": True,
                "remaining_pct": 16.5,
                "soft_warn_pct": 20.0,
                "hard_floor_pct": 5.0,
                "downgraded": True,
                "recommended_effort": "medium",
                "fail_open": False,
                "pools": [{"pool": "gemini", "remaining_pct": 16.5}],
                "warnings": ["Soft warn active"],
            }
            brain_dir, state_dir, ws_dir, jobs_path = _make_populated_fixture(
                root,
                now=now,
                anchor="anchor-desk",
                nodes=nodes,
                quota=quota,
                claude_model="claude-sonnet-5-5",
                claude_age_s=60.0,
                claude_tokens=100_000,
            )

            def _ring4a_ok(_cmd: object, _timeout: float) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(
                    args=["agy"],
                    returncode=0,
                    stdout=json.dumps([{"id": "r4a-mob", "title": "Mobile PR Triage", "status": "running", "branch_or_pr": "PR #77"}]),
                    stderr="",
                )

            # Seed board.db + local sub-swarm to verify Fleet-of-Swarms line in Mobile/CLI Markdown
            mob_bdb = FleetBoardDB(db_path=root / ".local" / "share" / "agyis" / "fleet" / "board.db")
            mob_f = mob_bdb.create_fleet("Mobile Swarm Ops", fleet_id="flt_mob_1")
            mob_bdb.upsert_member(mob_f["fleet_id"], "w-mob", node_alias="anchor-desk", state="working")
            mob_sw = brain_dir / "mob-swarm-1" / ".system_generated" / "swarm"
            mob_sw.mkdir(parents=True, exist_ok=True)
            (mob_sw / "members.json").write_text(json.dumps({
                "title": "CLI Sub-Swarm",
                "members": {"worker-1": {"role": "worker", "state": "working"}},
            }), encoding="utf-8")
            (mob_sw / "board.jsonl").write_text(json.dumps({"seq": 4, "agent": "worker-1", "text": "ok"}) + "\n", encoding="utf-8")

            with _EnvSandbox({
                "AGYIS_FLEET_JOBS_DB": str(jobs_path),
                "AGYIS_FLEET_BOARD_DB": None,
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "AGYIS_RELEASE_CHANNEL": "stable",
                "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP": "1",
                "AGYIS_FEATURE_WATCHTOWER_V2": "1",
            }):
                engine = WatchtowerEngine(
                    brain_dir=brain_dir,
                    state_dir=state_dir,
                    telemetry_db=root / "none.db",
                    opencode_db=root / "none_oc.db",
                    repo_roots=[],
                    enable_systemd_probe=False,
                    enable_disk_probe=False,
                    home_dir=root,
                    workspace_root=ws_dir,
                    ring4a_runner=_ring4a_ok,
                )
                # Non-UI Mobile/CLI client omits io.modelcontextprotocol/ui
                srv = MCPAppServer(
                    brain_dir=brain_dir,
                    workspace_root=ws_dir,
                    state_dir=state_dir,
                    watchtower_engine=engine,
                )
                srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}})

                st_res = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_watchtower_state", "arguments": {"refresh": True}},
                })
                assert st_res is not None
                self.assertNotIn("isError", st_res["result"])
                st_txt = st_res["result"]["content"][0]["text"]
                for expected in (
                    "### Fleet & Cloud",
                    "**Fleet-of-Swarms**: 1 active/1 fleets (1/1 working) · 1 active/1 sub-swarms (1 active workers) | latest: Mobile Swarm Ops",
                    "CLI Sub-Swarm (1/1 active, #4)",
                    "**Ring 3 Fleet**: 1/2 reachable",
                    "`anchor-desk` [ONLINE]",
                    "rc:active",
                    "LS:2",
                    "`deck-mobile` [OFFLINE]",
                    "**Ring 4 Cloud**:",
                    "`flt_r4b_run` [ring4b] running",
                    "45.0k/150.0k tok",
                    "PR #42",
                    "Gate2:PASS",
                    "[ring4a] Mobile PR Triage",
                    "**Shared Quota**: 16.5% remaining (soft_warn -> effort:medium;",
                    "**3P Cache TTL**: 3P CACHE",
                    "**Fork Warning**: FORK COLD:",
                    "**Anchor Operator Ledger**: 1 Gate 2 PASS, 0 FAIL, 1 pending harvest",
                ):
                    self.assertIn(expected, st_txt, f"Missing {expected!r} in state fallback:\n{st_txt}")
                self.assertLess(len(json.dumps(st_res["result"]).encode("utf-8")), MAX_MCP_STATE_BYTES)

                br_res = srv.handle_message({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "run_watchtower_brief", "arguments": {"backend": "heuristic"}},
                })
                assert br_res is not None
                self.assertNotIn("isError", br_res["result"])
                br_txt = br_res["result"]["content"][0]["text"]
                for expected in (
                    "Watchtower brief tick #1",
                    "### Fleet & Cloud",
                    "`anchor-desk` [ONLINE]",
                    "`flt_r4b_run`",
                    "16.5% remaining",
                    "3P Cache TTL",
                    "Anchor Operator Ledger",
                ):
                    self.assertIn(expected, br_txt, f"Missing {expected!r} in brief fallback:\n{br_txt}")

                # Oversized jobs.db + huge state still trims strictly under MAX_MCP_STATE_BYTES
                db_big = FleetJobsDB(db_path=jobs_path)
                for idx in range(45):
                    db_big.create_job(
                        job_id=f"flt_big_{idx:02d}",
                        ring="ring4b",
                        target="cloud:gemini-api:antigravity-preview-09-2026",
                        mode="cloud_4b",
                        status="completed",
                        prompt_summary="S" * 350,
                        token_budget=150000,
                        tokens_used=120000,
                    )
                bounded = engine.get_bounded_mcp_state(force_slow=False, max_bytes=12_000)
                self.assertLessEqual(len(json.dumps(bounded).encode("utf-8")), 12_000)

    def test_desktop_ui_bundle_cap_syntax_csp_and_fleet_cloud_dom_rendering(self) -> None:
        assets_dir = importlib.resources.files("harness.gui.assets")
        mcp_html = assets_dir.joinpath("mcp_app_hud.html").read_text(encoding="utf-8")
        wt_shell = assets_dir.joinpath("watchtower_shell.html").read_text(encoding="utf-8")
        wt_js = assets_dir.joinpath("watchtower_v2.js").read_text(encoding="utf-8")
        wt_css = assets_dir.joinpath("watchtower_v2.css").read_text(encoding="utf-8")

        # Externalized assets strictly under <920 KiB total MCP App / GUI bundle cap
        total_bytes = sum(
            item.read_bytes().__len__()
            for item in assets_dir.iterdir()
            if item.is_file() and item.name.endswith((".html", ".js", ".css"))
        )
        self.assertLess(total_bytes, 920 * 1024, f"GUI asset bundle exceeded 920 KiB cap: {total_bytes} B")

        # Strict CSP & hygiene checks (zero external scripts/links, zero fetch/localStorage, zero personal paths)
        self.assertIsNone(_BANNED_MCP_RE.search(mcp_html))
        self.assertNotIn("<script src=", mcp_html.lower())
        self.assertNotIn("<link ", mcp_html.lower())
        for name, content in (
            ("mcp_app_hud.html", mcp_html),
            ("watchtower_shell.html", wt_shell),
            ("watchtower_v2.js", wt_js),
            ("watchtower_v2.css", wt_css),
        ):
            self.assertIsNone(_PERSONAL_RE.search(content), f"Personal path leaked in {name}")

        self.assertIn('data-tab="fleet_cloud"', mcp_html)
        self.assertIn("Fleet &amp; Cloud", mcp_html)
        self.assertIn("Pulse &amp; DAG", mcp_html)
        self.assertNotIn("Fleet &amp; DAG", mcp_html)
        self.assertIn('id="panel-fleet-cloud"', mcp_html)
        self.assertIn('data-tab="fleet_cloud"', wt_shell)
        self.assertIn("Pulse &amp; DAG", wt_shell)
        self.assertNotIn("Fleet &amp; DAG", wt_shell)
        self.assertIn('id="panel-fleet-cloud"', wt_shell)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to validate JS syntax and DOM rendering")
        assert node_bin is not None

        # Syntax check watchtower_v2.js and extracted mcp_app_hud.html <script> via node --check
        script_match = re.search(r"<script>\s*([\s\S]*?)\s*</script>", mcp_html)
        self.assertIsNotNone(script_match)
        assert script_match is not None
        with tempfile.TemporaryDirectory() as td:
            js_tmp = Path(td) / "mcp_app_hud_inline.js"
            js_tmp.write_text(script_match.group(1), encoding="utf-8")
            for chk_path in (js_tmp, Path(str(assets_dir.joinpath("watchtower_v2.js")))):
                chk = subprocess.run([node_bin, "--check", str(chk_path)], capture_output=True, text=True, timeout=5.0)
                self.assertEqual(chk.returncode, 0, chk.stderr)

        # Live Node.js DOM execution for BOTH unconfigured & populated Fleet & Cloud tab (incl. XSS escaping)
        empty_state = {
            "schema_version": "watchtower.v2",
            "counts": {"p0": 0, "p1": 0, "p2": 0, "retired": 0, "priority": 0},
            "items": [],
            "fleet_cloud": {
                "schema_version": FLEET_CLOUD_SCHEMA_VERSION,
                "configured": False,
                "nodes": [],
                "jobs": [],
                "ring4a": {"available": False, "sessions": [], "warning": None},
                "quota": {"available": False, "decision": "unknown", "remaining_pct": None, "soft_warn_pct": 20.0, "hard_floor_pct": 5.0},
                "cache_ttl": {"third_party_ttl": None, "third_party_sessions": [], "fork_cold_prefill": None},
                "anchor_ledger": {"total_harvests": 0, "gate2_passed": 0, "gate2_failed": 0, "pending_harvest": 0, "latest": None, "ledgers": []},
                "empty_guidance": FLEET_EMPTY_GUIDANCE,
            },
        }
        populated_state = {
            "schema_version": "watchtower.v2",
            "counts": {"p0": 0, "p1": 1, "p2": 0, "retired": 0, "priority": 1},
            "items": [],
            "fleet_cloud": {
                "schema_version": FLEET_CLOUD_SCHEMA_VERSION,
                "configured": True,
                "generated_at": "2026-12-25T20:00:00Z",
                "snapshot_stale": False,
                "anchor": "node-anchor-1",
                "board_summary": {"available": True, "active_fleets": 1, "total_fleets": 2, "working_members": 2, "total_members": 3, "latest_fleet_title": "Hive Alpha"},
                "sub_swarms": {
                    "available": True, "active_subswarms": 1, "total_subswarms": 1, "active_subworkers": 2,
                    "swarms": [{"swarm_id": "sw-1111", "surface": "desktop", "title": "Nested UI Swarm", "active_count": 2, "total_count": 3, "head": 19}],
                },
                "summary": {"total_nodes": 2, "reachable_nodes": 1, "total_jobs": 1, "active_jobs": 1, "ring4a_sessions": 1},
                "nodes": [
                    {
                        "alias": "node-anchor-1<img src=x onerror=alert(1)>",
                        "role": "anchor",
                        "hardware_tags": ["cuda"],
                        "reachable": True,
                        "latency_ms": 9.0,
                        "cpu_cores": 16,
                        "cpu_load": "1.20",
                        "ram_used_mb": 16384,
                        "ram_total_mb": 65536,
                        "gpu": "RTX-GPU",
                        "disk_root": "100G/1T (10%)",
                        "remote_control_daemon": "active",
                        "active_ls_count": 3,
                        "git_repos": [{"path": "~/repo", "branch": "develop", "head": "1b0694b", "dirty_count": 2, "dirty": True}],
                    },
                    {
                        "alias": "node-offline-2",
                        "role": "worker",
                        "reachable": False,
                        "error": "ssh timeout",
                    },
                ],
                "jobs": [
                    {
                        "job_id": "flt_cloud_77",
                        "ring": "ring4b",
                        "target": "cloud:gemini-api",
                        "status": "running",
                        "token_budget": 150000,
                        "tokens_used": 45000,
                        "token_pct": 30.0,
                        "branch_or_pr": "PR #42",
                        "harvest": {"status": "pass", "gate2_passed": True, "ledger_path": "~/.agents/artifacts/fleet/harvest_77.md"},
                    }
                ],
                "ring4a": {
                    "available": True,
                    "sessions": [{"id": "r4a-1", "title": "Cloud Sweep", "status": "running", "branch_or_pr": "PR #88"}],
                    "warning": None,
                },
                "quota": {
                    "available": True,
                    "decision": "soft_warn",
                    "remaining_pct": 18.0,
                    "soft_warn_pct": 20.0,
                    "hard_floor_pct": 5.0,
                    "downgraded": True,
                    "recommended_effort": "medium",
                    "pools": [{"pool": "gemini", "remaining_pct": 18.0}],
                },
                "cache_ttl": {
                    "third_party_ttl": {"label": "3P CACHE 03:45", "state": "warm", "is_cold": False, "model": "claude-sonnet-5-5", "context_tokens": 120000},
                    "fork_cold_prefill": {"label": "FORK COLD: 120,000 tok (+$0.29 vs warm · $0.36 prefill)", "context_tokens": 120000, "warning": "Fork inherits 0% KV cache"},
                },
                "anchor_ledger": {"total_harvests": 1, "gate2_passed": 1, "gate2_failed": 0, "pending_harvest": 0, "latest": {"ledger_path": "~/.agents/artifacts/fleet/harvest_77.md"}, "ledgers": []},
                "empty_guidance": FLEET_EMPTY_GUIDANCE,
            },
        }

        mcp_driver = (
            "const EMPTY = " + json.dumps(empty_state) + ";\n"
            "const POP = " + json.dumps(populated_state) + ";\n"
            r"""
const posted = [], listeners = {}, elements = {};
function mkClassList(init) {
  const s = new Set((init || "").split(/\s+/).filter(Boolean));
  return {
    add(c){s.add(c);}, remove(c){s.delete(c);}, contains(c){return s.has(c);},
    toggle(c,f){ if(f===undefined){s.has(c)?s.delete(c):s.add(c);} else if(f) s.add(c); else s.delete(c); }
  };
}
function mkEl(id, tag) {
  let _html = "", _cls = "";
  const attrs = {}, loc = {};
  return {
    id, tagName: String(tag || "div").toUpperCase(), textContent: "", value: "", title: "", href: "",
    dataset: {}, style: { width: "", setProperty(){} }, classList: mkClassList("hidden"),
    get className(){return _cls;}, set className(v){_cls=String(v||""); this.classList=mkClassList(_cls);},
    get innerHTML(){return _html;}, set innerHTML(v){_html=String(v||""); if(_html==="") this.children=[];},
    children: [], appendChild(ch){this.children.push(ch); return ch;},
    addEventListener(ev, fn){ (listeners["el:"+id+":"+ev]||=[]).push(fn); (loc[ev]||=[]).push(fn); },
    dispatch(ev, p){ for (const fn of (loc[ev]||[]).slice()) fn(p||{}); },
    setAttribute(k, v){ attrs[k] = String(v); },
    getAttribute(k){ return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : "all"; },
    contains(t){ return t===this || this.children.some((c)=>c&&c.contains&&c.contains(t)); }
  };
}
const fcTabBtn = mkEl("tab-btn-fc", "button");
fcTabBtn.setAttribute("data-tab", "fleet_cloud");
Date.now = () => 1000000;
global.window = { parent: { postMessage(m){ posted.push(m); } }, addEventListener(e,f){ (listeners["win:"+e]||=[]).push(f); } };
global.window.parent.window = global.window.parent;
global.document = {
  documentElement: mkEl("root", "html"),
  getElementById(id){ return (elements[id] ||= mkEl(id, "div")); },
  createElement(tag){ return mkEl("d:" + tag + ":" + String(global.__s = (global.__s||0)+1), tag); },
  querySelectorAll(sel){ return sel === ".tab-btn" ? [fcTabBtn] : []; },
  addEventListener(){}
};
""" + script_match.group(1) + r"""
function walk(n, out) { out.push(n); for (const c of n.children || []) walk(c, out); return out; }
(async () => {
  const onMsg = listeners["win:message"][0];
  const init = posted.find((m) => m.method === "ui/initialize");
  onMsg({ data: { jsonrpc: "2.0", id: init.id, result: { hostCapabilities: {}, hostContext: { theme: "dark" } } } });
  await Promise.resolve();

  // 1) Click Fleet & Cloud tab -> verify unconfigured empty state with zero fakes
  fcTabBtn.dispatch("click", {});
  await Promise.resolve();
  const wt1 = posted.filter((m) => m.method === "tools/call" && m.params && m.params.name === "get_watchtower_state").slice(-1)[0];
  if (!wt1) throw new Error("Clicking fleet_cloud did not invoke get_watchtower_state");
  onMsg({ data: { jsonrpc: "2.0", id: wt1.id, result: { structuredContent: EMPTY } } });
  await Promise.resolve(); await Promise.resolve();

  const emptyNodes = walk(elements["fleet-cloud-content"], []);
  const emptyText = emptyNodes.map((n) => n.textContent || "").join(" ");
  for (const tok of ["UNCONFIGURED", "/fleet", "agyis fleet init && agyis fleet status", "agyis onboard --remote-agent", "Fleet & Cloud Not Configured"]) {
    if (!emptyText.includes(tok)) throw new Error("Missing empty-state token " + tok + " in: " + emptyText);
  }
  const copyBtns = emptyNodes.filter((n) => n.tagName === "BUTTON" && n.getAttribute("data-testid") === "wt-copy-cmd");
  if (copyBtns.length < 3) throw new Error("Expected >=3 Copy quickstart buttons in empty state, got " + copyBtns.length);
  if (emptyText.includes("ONLINE")) throw new Error("Empty state fabricated fake online node: " + emptyText);

  // 2) Click Refresh button -> receive populated multi-node + cloud jobs + quota + 3P TTL + Hive summary + HW micro-bars + XSS test
  const refBtn = emptyNodes.find((n) => n.tagName === "BUTTON" && n.getAttribute("data-fc-refresh") === "1");
  if (!refBtn) throw new Error("Missing Fleet & Cloud refresh button");
  refBtn.dispatch("click", {});
  const wt2 = posted.filter((m) => m.method === "tools/call" && m.params && m.params.name === "get_watchtower_state").slice(-1)[0];
  if (!wt2 || wt2.id === wt1.id || wt2.params.arguments.refresh !== true) throw new Error("Refresh did not force refresh=true");
  onMsg({ data: { jsonrpc: "2.0", id: wt2.id, result: { structuredContent: POP } } });
  await Promise.resolve(); await Promise.resolve();

  const popNodes = walk(elements["fleet-cloud-content"], []);
  const popText = popNodes.map((n) => n.textContent || "").join(" ");
  for (const tok of [
    "Fleet & Swarm Summary", "1/2 Active Fleets", "2/3 working", "1/1 Local Swarms", "Nested UI Swarm", "Latest Fleet: Hive Alpha",
    "CONFIGURED", "Coordinator: node-anchor-1", "Shared Quota: 18.0% · SOFT_WARN", "Effort -> medium",
    "3P CACHE 03:45", "FORK COLD: 120,000 tok", "ONLINE · 9ms", "OFFLINE", "16c · 1.20 / 16.0/64.0G",
    "RTX-GPU · 100G/1T (10%)", "rc:active", "LS:3", "develop@1b0694b", "2 dirty",
    "flt_cloud_77", "ring4b", "cloud:gemini-api", "45.0k / 150.0k (30%)", "PR #42", "Gate 2 PASS",
    "Cloud Sweep", "PR #88", "Ledger: ~/.agents/artifacts/fleet/harvest_77.md"
  ]) {
    if (!popText.includes(tok)) throw new Error("Missing populated token " + tok + " in: " + popText);
  }
  const qFill = popNodes.find((n) => n.id === "fc-quota-bar-fill");
  if (!qFill || qFill.style.transform !== "scaleX(0.180)") throw new Error("Quota bar scaleX mismatch: " + (qFill && qFill.style.transform));
  const hwBars = popNodes.filter((n) => n.classList && n.classList.contains("wt-hw-fill"));
  if (hwBars.length < 3 || !hwBars.every((b) => String(b.style.transform || "").startsWith("scaleX("))) {
    throw new Error("Expected >=3 GPU scaleX() hardware micro-bars on Ring 3 node, got " + hwBars.length);
  }
  if (elements["hdr-fleet-board-badge"].textContent !== "1F · 1S · 1/2") {
    throw new Error("Header Hive badge mismatch: " + elements["hdr-fleet-board-badge"].textContent);
  }
  // Ensure untrusted XSS payload stayed strictly textContent (never injected as innerHTML IMG tag)
  if (popNodes.some((n) => n.tagName === "IMG" || (n.innerHTML && n.innerHTML.includes("<img")))) {
    throw new Error("XSS payload injected into DOM");
  }
  console.log("MCP_FLEET_CLOUD_DOM_OK");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""
        )
        proc = subprocess.run([node_bin], input=mcp_driver, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("MCP_FLEET_CLOUD_DOM_OK", proc.stdout)

        # Also verify watchtower_v2.js localhost Fleet & Cloud + Pulse & DAG tabs render edge cases cleanly
        wt_empty_no_guidance = {
            "dag": {"barriers": [{"phase": "Gate 1", "state": "done", "barrier": "all_pass", "task_count": 2}], "nodes": []},
            "fleet_cloud": {
                "configured": False,
                "empty_guidance": "",
                "sub_swarms": {
                    "active_subswarms": 0,
                    "total_subswarms": 1,
                    "active_subworkers": 0,
                    "swarms": [{"title": "", "swarm_id": "", "active_count": 0, "total_count": 1}],
                },
            },
        }
        wt_swarm_pos = {
            "dag": {"barriers": [], "nodes": []},
            "fleet_cloud": {
                "configured": True,
                "anchor": "node-a",
                "nodes": [],
                "jobs": [],
                "sub_swarms": {
                    "active_subswarms": 1,
                    "total_subswarms": 1,
                    "active_subworkers": 2,
                    "swarms": [{"title": "Nested UI Swarm", "swarm_id": "", "active_count": 2, "total_count": 2}],
                },
            },
        }
        wt_driver = (
            "const POP = " + json.dumps(populated_state) + ";\n"
            "const EMPTY_NG = " + json.dumps(wt_empty_no_guidance) + ";\n"
            "const SWARM_POS = " + json.dumps(wt_swarm_pos) + ";\n"
            r"""
let CURRENT = POP;
const elements = {}, listeners = {};
function mkNode(tag, id) {
  let _html = "";
  const attrs = {};
  return {
    nodeType: 1, tagName: String(tag || "div").toUpperCase(), id: id || "", textContent: "",
    className: "", value: "", checked: false, style: {}, children: [],
    get innerHTML(){return _html;}, set innerHTML(v){_html=String(v||""); if(_html==="") this.children=[];},
    classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, toggle(c,f){ if(f) this._s.add(c); else this._s.delete(c); }, contains(c){return this._s.has(c);} },
    appendChild(c){ this.children.push(c); return c; },
    setAttribute(k, v){ attrs[k] = String(v); }, getAttribute(k){ return attrs[k] || null; },
    addEventListener(e, fn){ (listeners[(id || tag) + ":" + e] ||= []).push(fn); }
  };
}
const fleetTab = mkNode("button", "tab-fleet");
fleetTab.setAttribute("data-tab", "fleet");
const fcTab = mkNode("button", "tab-fc");
fcTab.setAttribute("data-tab", "fleet_cloud");
global.window = { location: { port: "40624", search: "" }, addEventListener(){} };
global.document = {
  getElementById(id){ return (elements[id] ||= mkNode("div", id)); },
  createElement(tag){ return mkNode(tag); },
  querySelectorAll(sel){ return sel === ".wt-tab" ? [fleetTab, fcTab] : []; }
};
global.fetch = async (url) => ({
  ok: true, status: 200,
  async json(){
    const u = String(url);
    return (u.includes("/api/v2/watchtower/state") || u.includes("/api/watchtower/fleet")) ? CURRENT : { version: "2.2.0" };
  }
});
""" + wt_js + r"""
function collect(n) { return (n.textContent || "") + " " + (n.children || []).map(collect).join(" "); }
// Switch from default Pulse & DAG to Fleet & Cloud via tab click, then verify #wt-refresh preserves activeTab
(listeners["tab-fc:click"] || []).forEach((fn) => fn({}));
setTimeout(() => {
  const txt = collect(elements["panel-fleet-cloud"]);
  for (const tok of ["CONFIGURED", "Quota 18.0%", "3P CACHE 03:45", "FORK COLD:", "RTX-GPU", "flt_cloud_77", "PR #42", "PASS"]) {
    if (!txt.includes(tok)) { console.error("Missing wt_v2 token:", tok, txt); process.exit(1); }
  }
  CURRENT = EMPTY_NG;
  (listeners["wt-refresh:click"] || []).forEach((fn) => fn({}));
  setTimeout(() => {
    if (elements["panel-fleet-cloud"].classList.contains("hidden") || !elements["panel-fleet"].classList.contains("hidden")) {
      console.error("Clicking #wt-refresh kicked user off Fleet & Cloud tab!");
      process.exit(1);
    }
    if (!fcTab.classList.contains("active") || fcTab.getAttribute("aria-selected") !== "true" || fleetTab.classList.contains("active")) {
      console.error("Active tab highlight reset after #wt-refresh click!");
      process.exit(1);
    }
    const emptyTxt = collect(elements["panel-fleet-cloud"]);
    if (!emptyTxt.includes("agyis fleet init && agyis fleet status")) {
      console.error("Missing fallback empty_guidance command:", emptyTxt);
      process.exit(1);
    }
    if (!emptyTxt.includes("0/1 local swarms") || emptyTxt.includes("· 0 active")) {
      console.error("Unexpected zero active_workers pill text:", emptyTxt);
      process.exit(1);
    }
    if (!emptyTxt.includes("local swarm")) {
      console.error("Missing fallback 'local swarm' title:", emptyTxt);
      process.exit(1);
    }
    CURRENT = SWARM_POS;
    (listeners["wt-refresh:click"] || []).forEach((fn) => fn({}));
    setTimeout(() => {
      const posTxt = collect(elements["panel-fleet-cloud"]);
      if (!posTxt.includes("· 2 active") || !posTxt.includes("Nested UI Swarm")) {
        console.error("Missing active swarm workers or title fallback:", posTxt);
        process.exit(1);
      }
      CURRENT = EMPTY_NG;
      (listeners["tab-fleet:click"] || []).forEach((fn) => fn({}));
      (listeners["wt-refresh:click"] || []).forEach((fn) => fn({}));
      setTimeout(() => {
        const dagTxt = collect(elements["panel-fleet"]);
        if (!dagTxt.includes("Barrier DAG") || !dagTxt.includes("Gate 1")) {
          console.error("Missing Barrier DAG entry on panel-fleet:", dagTxt);
          process.exit(1);
        }
        console.log("WT_V2_FLEET_CLOUD_DOM_OK");
        process.exit(0);
      }, 20);
    }, 20);
  }, 20);
}, 25);
"""
        )
        wt_proc = subprocess.run([node_bin], input=wt_driver, capture_output=True, text=True, timeout=5.0)
        self.assertEqual(wt_proc.returncode, 0, wt_proc.stderr or wt_proc.stdout)
        self.assertIn("WT_V2_FLEET_CLOUD_DOM_OK", wt_proc.stdout)


if __name__ == "__main__":
    unittest.main()
