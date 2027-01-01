# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic <1.0s tests for Wave 14 live-telemetry routing, unified `/subagent-router`
(A-L) -> `/fleet` workflow planning, `node="auto"` in `fleet_add`, and `agyis fleet offload`.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict, List
import unittest

import pytest

pytestmark = pytest.mark.unit
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, VirtualTarget, save_manifest
from harness.fleet.mcp_tools import FleetToolsContext, build_fleet_tool_definitions
from harness.fleet.ops import _TASK_ROUTING_PROFILES, route_task
from harness.fleet.workflow_router import (
    is_unambiguous_workflow_query,
    plan_fleet_workflow,
    resolve_auto_node,
)
from harness.gui.mcp_app import MCPAppServer, _mk_tool


def _fake_usage_ok(remaining_pct: float = 85.0) -> Any:
    def _runner(_cmd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"pools": [{"pool": "gemini", "remaining_pct": remaining_pct}]}), stderr=""
        )

    return _runner


def _sample_manifest(repo_root: str = "/srv/project") -> FleetManifest:
    return FleetManifest(
        anchor="anchor-box",
        nodes=[
            FleetNode(
                alias="anchor-box",
                ssh_host="localhost",
                role="anchor",
                hardware_tags=("ram_32gb", "cpu", "gpg"),
                repo_roots=(repo_root,),
                is_local=True,
            ),
            FleetNode(
                alias="gpu-worker",
                ssh_host="dev@gpu-worker.example.test",
                role="compute",
                hardware_tags=("cuda", "gpu", "ram_64gb", "build", "ci"),
                repo_roots=(repo_root,),
            ),
            FleetNode(
                alias="handheld-box",
                ssh_host="dev@handheld.example.test",
                role="handheld",
                hardware_tags=("handheld", "vulkan", "arm", "docs"),
                repo_roots=(repo_root,),
            ),
        ],
        virtual_targets=[
            VirtualTarget(
                target_id="cloud:remote-agent",
                kind="cloud",
                surface="4a",
                capabilities=("cloud", "async", "pr_triage", "mobile"),
                enabled=True,
            ),
            VirtualTarget(
                target_id="storage:rclone",
                kind="storage",
                surface="rclone",
                capabilities=("storage", "bulk_sync", "archive"),
                enabled=True,
            ),
            VirtualTarget(
                target_id="compute:colab-mcp",
                kind="compute",
                surface="colab-mcp",
                capabilities=("colab", "gpu", "cuda", "tpu", "ml", "train"),
                enabled=True,
            ),
        ],
    )


def _sample_snapshot(*, gpu_online: bool = True, handheld_online: bool = True, age_s: int = 30) -> Dict[str, Any]:
    ts = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": "fleet.nodes.v1",
        "generated_at": ts,
        "nodes": [
            {
                "alias": "anchor-box",
                "reachable": True,
                "cpu_cores": 8,
                "cpu_load": "2.0",
                "ram_used_mb": 16384,
                "ram_total_mb": 32768,
                "latency_ms": 1.0,
                "gpu": "Intel Integrated Graphics",
            },
            {
                "alias": "gpu-worker",
                "reachable": gpu_online,
                "cpu_cores": 16,
                "cpu_load": "1.6",
                "ram_used_mb": 8192,
                "ram_total_mb": 65536,
                "latency_ms": 20.0,
                "gpu": "NVIDIA GeForce RTX 4090, 1024 MiB, 24564 MiB",
            },
            {
                "alias": "handheld-box",
                "reachable": handheld_online,
                "cpu_cores": 8,
                "cpu_load": "0.8",
                "ram_used_mb": 4096,
                "ram_total_mb": 16384,
                "latency_ms": 40.0,
                "gpu": "AMD Radeon RDNA3",
            },
        ],
    }


class TestLiveTelemetryRouting(unittest.TestCase):
    """Verify capability profiles, offline gate, resource headroom scoring, and anchor/offload rules."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.data_dir = self.root / "data"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": str(self.data_dir),
                "AGYIS_FLEET_NODES_FILE": str(self.root / "missing_nodes.json"),
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_expanded_profiles_cover_all_required_capabilities(self) -> None:
        required = {
            "build", "compile", "ci", "test", "gpu", "cuda", "vulkan", "rocm", "ml", "train",
            "handheld", "arm", "ram", "high-ram", "research", "review", "audit", "verify",
            "docs", "fuzz", "offload", "merge", "custodian", "gpg", "cloud", "storage", "colab",
        }
        self.assertTrue(required.issubset(set(_TASK_ROUTING_PROFILES.keys())))

    def test_offline_gate_and_include_offline_behavior(self) -> None:
        mf = _sample_manifest()
        snap = _sample_snapshot(gpu_online=False, handheld_online=True)

        res = route_task("cuda", manifest=mf, nodes_snapshot=snap)
        self.assertTrue(res["live_telemetry_used"])
        self.assertEqual(res["excluded_offline"], ["gpu-worker"])
        self.assertIsNotNone(res["snapshot_age_s"])
        self.assertGreaterEqual(res["snapshot_age_s"], 25.0)
        targets = [c["target"] for c in res["candidates"]]
        self.assertNotIn("gpu-worker", targets)

        res_inc = route_task("cuda", manifest=mf, nodes_snapshot=snap, include_offline=True)
        self.assertEqual(res_inc["excluded_offline"], [])
        gpu_cand = next(c for c in res_inc["candidates"] if c["target"] == "gpu-worker")
        self.assertIn("offline_included", gpu_cand["reasons"])
        self.assertFalse(gpu_cand["telemetry"]["reachable"])

    def test_cpu_ram_latency_gpu_headroom_scoring_and_high_ram_bonus(self) -> None:
        mf = FleetManifest(
            anchor="other-anchor",
            nodes=[
                FleetNode(alias="node-a", ssh_host="a.example.test", role="worker", hardware_tags=()),
                FleetNode(alias="node-b", ssh_host="b.example.test", role="worker", hardware_tags=()),
            ],
        )
        # node-a: busy CPU, low RAM (8GB free), high latency (1000ms), AMD GPU
        # node-b: idle CPU, high RAM (48GB free -> +12.0 + 10 high-ram bonus), low latency (20ms), NVIDIA GPU
        snap = {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "nodes": [
                {
                    "alias": "node-a", "reachable": True, "cpu_cores": 8, "cpu_load": "8.0",
                    "ram_used_mb": 8192, "ram_total_mb": 16384, "latency_ms": 1000.0, "gpu": "AMD Radeon RX",
                },
                {
                    "alias": "node-b", "reachable": True, "cpu_cores": 16, "cpu_load": "0.0",
                    "ram_used_mb": 16384, "ram_total_mb": 65536, "latency_ms": 20.0, "gpu": "NVIDIA RTX 4090",
                },
            ],
        }
        res_build = route_task("build", manifest=mf, nodes_snapshot=snap)
        self.assertEqual(res_build["recommended"]["target"], "node-b")
        cand_a = next(c for c in res_build["candidates"] if c["target"] == "node-a")
        cand_b = next(c for c in res_build["candidates"] if c["target"] == "node-b")
        # node-b: role(20) + offload(15) + cpu(20.0) + ram(12.0) + high_ram(10.0) - lat(0.1) = 76.9
        self.assertAlmostEqual(cand_b["score"], 76.9, places=1)
        self.assertIn("high_ram_bonus=+10", cand_b["reasons"])
        # node-a: role(20) + offload(15) + cpu(0.0) + ram(2.0) - lat(5.0) = 32.0 (free_gb=8 < 16 -> no high_ram_bonus)
        self.assertAlmostEqual(cand_a["score"], 32.0, places=1)
        self.assertNotIn("high_ram_bonus=+10", cand_a["reasons"])

        # CUDA live GPU match: NVIDIA matches (+20), AMD does NOT
        res_cuda = route_task("cuda", manifest=mf, nodes_snapshot=snap)
        cuda_a = next(c for c in res_cuda["candidates"] if c["target"] == "node-a")
        cuda_b = next(c for c in res_cuda["candidates"] if c["target"] == "node-b")
        self.assertTrue(any(r.startswith("live_gpu=") for r in cuda_b["reasons"]))
        self.assertFalse(any(r.startswith("live_gpu=") for r in cuda_a["reasons"]))

        # Vulkan / ROCm / GPU match ANY non-'none' GPU (+20 for both)
        res_vk = route_task("vulkan", manifest=mf, nodes_snapshot=snap)
        vk_a = next(c for c in res_vk["candidates"] if c["target"] == "node-a")
        self.assertTrue(any(r.startswith("live_gpu=") for r in vk_a["reasons"]))

    def test_anchor_pinning_offload_preference_and_exclude_nodes(self) -> None:
        mf = _sample_manifest()
        snap = _sample_snapshot()

        # merge / custodian / gpg ALWAYS pin/prefer anchor even when offload=True & gpu-worker has huge headroom
        for anchor_task in ("merge", "custodian", "gpg"):
            res = route_task(anchor_task, manifest=mf, nodes_snapshot=snap, offload=True)
            self.assertEqual(res["recommended"]["target"], "anchor-box", f"task={anchor_task}")
            self.assertIn("anchor_pinned", res["recommended"]["reasons"])

        # Heavy offload prefers remote gpu-worker over anchor
        res_off = route_task("build", manifest=mf, nodes_snapshot=snap, offload=True)
        self.assertEqual(res_off["recommended"]["target"], "gpu-worker")
        self.assertIn("offload_prefer_remote", res_off["recommended"]["reasons"])

        # Excluding gpu-worker shifts recommendation cleanly to next online node
        res_exc = route_task("build", manifest=mf, nodes_snapshot=snap, offload=True, exclude_nodes=("gpu-worker",))
        self.assertNotIn("gpu-worker", [c["target"] for c in res_exc["candidates"]])
        self.assertEqual(res_exc["exclude_nodes"], ["gpu-worker"])

        # Snapshot loaded via snapshot_path file on disk
        snap_file = self.root / "fleet_nodes.json"
        snap_file.write_text(json.dumps(snap), encoding="utf-8")
        res_disk = route_task("fuzz", manifest=mf, snapshot_path=snap_file)
        self.assertTrue(res_disk["live_telemetry_used"])
        self.assertEqual(res_disk["recommended"]["target"], "gpu-worker")

        with self.subTest("explicit_offload_beats_high_ram_96gb_anchor"):
            mf96 = FleetManifest(
                anchor="desktop-anchor",
                nodes=[
                    FleetNode(
                        alias="desktop-anchor",
                        ssh_host="localhost",
                        role="anchor",
                        hardware_tags=("ram_64gb", "cpu", "gpg"),
                        is_local=True,
                    ),
                    FleetNode(
                        alias="laptop-compute",
                        ssh_host="dev@laptop.example.test",
                        role="compute",
                        hardware_tags=("cuda", "gpu"),
                    ),
                ],
            )
            snap96 = {
                "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "nodes": [
                    {
                        "alias": "desktop-anchor",
                        "reachable": True,
                        "cpu_cores": 16,
                        "cpu_load": "0.8",
                        "ram_used_mb": 4096,
                        "ram_total_mb": 98304,
                        "latency_ms": 0.5,
                        "gpu": "AMD Radeon RX",
                    },
                    {
                        "alias": "laptop-compute",
                        "reachable": True,
                        "cpu_cores": 8,
                        "cpu_load": "0.8",
                        "ram_used_mb": 4096,
                        "ram_total_mb": 16384,
                        "latency_ms": 12.0,
                        "gpu": "NVIDIA GA107M + AMD Cezanne",
                    },
                ],
            }
            res_test = route_task("test", manifest=mf96, nodes_snapshot=snap96, offload=True)
            self.assertEqual(res_test["recommended"]["target"], "laptop-compute")
            self.assertIn("offload_prefer_remote", res_test["recommended"]["reasons"])
            anchor_cand = next(c for c in res_test["candidates"] if c["target"] == "desktop-anchor")
            self.assertGreater(res_test["recommended"]["score"], anchor_cand["score"])

            # Anchor-pinned tasks still stay pinned to desktop-anchor even with offload=True
            res_merge = route_task("merge", manifest=mf96, nodes_snapshot=snap96, offload=True)
            self.assertEqual(res_merge["recommended"]["target"], "desktop-anchor")
            self.assertIn("anchor_pinned", res_merge["recommended"]["reasons"])

    def test_corrupt_nodes_nan_inf_bare_exclude_and_virtual_only_isolation(self) -> None:
        mf = _sample_manifest()

        # 1. Corrupt non-list `nodes` in fleet_nodes.json never crashes
        for bad_snap in ({"nodes": 123}, {"nodes": "not-a-list"}, {"nodes": {"gpu-worker": True}}):
            res_bad = route_task("build", manifest=mf, nodes_snapshot=bad_snap)  # type: ignore[arg-type]
            self.assertTrue(res_bad["ok"])
            self.assertFalse(res_bad["live_telemetry_used"])

        # 2. NaN / Inf / overflow strings never crash or leak non-JSON NaN/Infinity
        nan_snap = {
            "generated_at": "not-a-date",
            "nodes": [
                {
                    "alias": "gpu-worker",
                    "reachable": True,
                    "cpu_cores": "nan",
                    "cpu_load": "inf",
                    "ram_used_mb": "nan",
                    "ram_total_mb": "inf",
                    "ram_free_gb": "-inf",
                    "latency_ms": "1e500",
                    "gpu": "NVIDIA RTX 4090",
                },
                {
                    "alias": "anchor-box",
                    "reachable": True,
                    "cpu_cores": float("inf"),
                    "cpu_load": float("nan"),
                    "ram_used_mb": float("nan"),
                    "ram_total_mb": float("inf"),
                    "latency_ms": float("nan"),
                    "gpu": "none",
                },
            ],
        }
        res_nan = route_task("cuda", manifest=mf, nodes_snapshot=nan_snap)
        self.assertTrue(res_nan["ok"])
        strict_json = json.dumps(res_nan, allow_nan=False)
        self.assertIn("gpu-worker", strict_json)
        gpu_tel = next(c["telemetry"] for c in res_nan["candidates"] if c["target"] == "gpu-worker")
        self.assertIsNone(gpu_tel["cpu_cores"])
        self.assertIsNone(gpu_tel["cpu_load"])
        self.assertIsNone(gpu_tel["ram_used_mb"])
        self.assertIsNone(gpu_tel["ram_total_mb"])
        self.assertIsNone(gpu_tel["ram_free_gb"])
        self.assertIsNone(gpu_tel["latency_ms"])

        # 3. Bare string exclude_nodes excludes full aliases (not individual characters)
        res_str_exc = route_task("build", manifest=mf, nodes_snapshot=_sample_snapshot(), exclude_nodes="gpu-worker, handheld-box")
        self.assertEqual(res_str_exc["exclude_nodes"], ["gpu-worker", "handheld-box"])
        self.assertEqual(res_str_exc["recommended"]["target"], "anchor-box")
        self.assertEqual([c["target"] for c in res_str_exc["candidates"] if c["kind"] == "physical"], ["anchor-box"])

        # 4. Virtual-only tasks with live snapshot do NOT get polluted by unrelated physical nodes
        live_snap = _sample_snapshot()
        for v_task, expected_target in (("cloud", "cloud:remote-agent"), ("pr-triage", "cloud:remote-agent"), ("storage", "storage:rclone")):
            v_res = route_task(v_task, manifest=mf, nodes_snapshot=live_snap, offload=True)
            self.assertEqual(v_res["recommended"]["target"], expected_target, f"task={v_task}")
            self.assertTrue(
                all(c["kind"] != "physical" for c in v_res["candidates"]),
                f"Unrelated physical node polluted {v_task}: {v_res['candidates']}",
            )


class TestUnifiedWorkflowRouter(unittest.TestCase):
    """Verify all 12 workflows (A-L), aliases, cross-node Author!=Verifier, anchor pins, and fallback."""

    def test_all_12_workflows_and_all_mnemonic_aliases(self) -> None:
        mf = _sample_manifest()
        snap = _sample_snapshot()

        for letter in "ABCDEFGHIJKL":
            plan = plan_fleet_workflow(letter, manifest=mf, nodes_snapshot=snap)
            self.assertTrue(plan["ok"], f"Workflow {letter} failed")
            self.assertEqual(plan["workflow"], letter)
            self.assertTrue(plan["live_telemetry_used"])
            self.assertGreaterEqual(len(plan["stages"]), 2)
            self.assertIn("goal", plan["fleet_plan_payload"])
            self.assertIn("tasks", plan["fleet_plan_payload"])
            self.assertIn("threads", plan["fleet_plan_payload"])
            self.assertTrue(plan["fleet_add_templates"])
            # Coordinator is never emitted as a fleet_add template (reserved name)
            self.assertTrue(all(t["name"] != "coordinator" for t in plan["fleet_add_templates"]))

        alias_map = {
            "bugfix": "A", "feature": "B", "single": "C", "arch": "D", "overhaul": "D",
            "heisenbug": "E", "macro": "F", "research": "G", "cleanroom": "H",
            "merge": "I", "victory": "J", "issues": "K", "fuzz": "L",
        }
        for alias, expected_letter in alias_map.items():
            plan = plan_fleet_workflow(alias, manifest=mf, nodes_snapshot=snap)
            self.assertTrue(plan["ok"], f"Alias {alias} failed")
            self.assertEqual(plan["workflow"], expected_letter, f"Alias {alias} mismatch")

        bad = plan_fleet_workflow("nonexistent-xyz", manifest=mf, nodes_snapshot=snap)
        self.assertFalse(bad["ok"])

        # Auto-detection avoids colliding with task profiles like 'merge' / 'research' / 'fuzz'
        self.assertTrue(is_unambiguous_workflow_query("B"))
        self.assertTrue(is_unambiguous_workflow_query("feature"))
        self.assertTrue(is_unambiguous_workflow_query("bugfix"))
        self.assertFalse(is_unambiguous_workflow_query("cuda"))
        self.assertFalse(is_unambiguous_workflow_query("merge"))

    def test_cross_node_author_verifier_isolation_anchor_custodian_and_nested_swarm(self) -> None:
        mf = _sample_manifest()
        snap = _sample_snapshot()

        # Workflow B (Feature): builder on remote gpu-worker with lead+nested_swarm+share;
        # reviewer & auditor placed off gpu-worker; custodian strictly pinned to anchor-box!
        plan_b = plan_fleet_workflow("B", offload=True, prefer_nested_swarm=True, manifest=mf, nodes_snapshot=snap)
        by_stage = {s["stage"]: s for s in plan_b["stages"]}

        self.assertEqual(by_stage["builder"]["node"], "gpu-worker")
        self.assertEqual(by_stage["builder"]["workspace"], "share")
        self.assertEqual(by_stage["builder"]["role"], "lead")
        self.assertTrue(by_stage["builder"]["nested_swarm"])
        self.assertEqual(by_stage["builder"]["transport"], "headless_stream")

        self.assertNotEqual(by_stage["reviewer"]["node"], "gpu-worker")
        self.assertEqual(by_stage["reviewer"]["role"], "verifier")
        self.assertEqual(by_stage["reviewer"]["workspace"], "inherit")
        self.assertFalse(by_stage["reviewer"]["same_node_fallback"])
        self.assertIn("gpu-worker", by_stage["reviewer"]["excluded_nodes"])

        self.assertNotEqual(by_stage["auditor"]["node"], "gpu-worker")
        self.assertEqual(by_stage["auditor"]["role"], "verifier")
        self.assertFalse(by_stage["auditor"]["same_node_fallback"])

        self.assertEqual(by_stage["custodian"]["node"], "anchor-box")
        self.assertTrue(by_stage["custodian"]["pinned_anchor"])
        self.assertEqual(by_stage["custodian"]["workspace"], "inherit")
        self.assertEqual(by_stage["custodian"]["transport"], "local")

        self.assertEqual(by_stage["coordinator"]["node"], "anchor-box")
        self.assertEqual(by_stage["coordinator"]["role"], "coordinator")
        self.assertTrue(plan_b["cross_node_verified"])
        self.assertFalse(plan_b["same_node_fallback"])

        # prefer_nested_swarm=False disables lead/nested_swarm on B, D, G, L
        plan_d_flat = plan_fleet_workflow("D", prefer_nested_swarm=False, manifest=mf, nodes_snapshot=snap)
        arch = next(s for s in plan_d_flat["stages"] if s["stage"] == "architect")
        self.assertEqual(arch["role"], "worker")
        self.assertFalse(arch["nested_swarm"])
        self.assertEqual(arch["workspace"], "share")

        # Single online node graceful fallback: gpu-worker & handheld-box offline -> only anchor online
        snap_one = _sample_snapshot(gpu_online=False, handheld_online=False)
        plan_a_one = plan_fleet_workflow("A", manifest=mf, nodes_snapshot=snap_one)
        a_stages = {s["stage"]: s for s in plan_a_one["stages"]}
        self.assertEqual(a_stages["builder"]["node"], "anchor-box")
        self.assertEqual(a_stages["reviewer"]["node"], "anchor-box")
        self.assertTrue(a_stages["reviewer"]["same_node_fallback"])
        self.assertTrue(a_stages["auditor"]["same_node_fallback"])
        self.assertTrue(plan_a_one["same_node_fallback"])
        self.assertFalse(plan_a_one["cross_node_verified"])
        self.assertEqual(sorted(plan_a_one["excluded_offline"]), ["gpu-worker", "handheld-box"])


class TestAutoNodeMcpAndCliOffload(unittest.TestCase):
    """Verify `fleet_add(node='auto')`, CLI `fleet route --workflow`, `fleet add --node auto`, and `fleet offload`."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "repo"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.data_dir = self.root / "data"
        self.cfg_dir = self.root / "cfg"
        self.brain_dir = self.root / "brain"
        for d in (self.state_dir, self.data_dir, self.cfg_dir, self.brain_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.board_db = FleetBoardDB(self.root / "board.db")
        self.jobs_db = FleetJobsDB(self.root / "jobs.db")
        self.mf = _sample_manifest(str(self.ws))
        self.mf_path = save_manifest(self.mf, self.root / "fleet.json")
        self.snap_path = self.root / "fleet_nodes.json"
        self.snap_path.write_text(json.dumps(_sample_snapshot()), encoding="utf-8")

        self._env = patch.dict(
            os.environ,
            {
                "AGYIS_CONFIG_DIR": str(self.cfg_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DATA_DIR": str(self.data_dir),
                "AGYIS_FLEET_BOARD_DB": str(self.board_db.db_path),
                "AGYIS_FLEET_MANIFEST": str(self.mf_path),
                "AGYIS_FLEET_NODES_FILE": str(self.snap_path),
                "AGYIS_FLEET_BOARD_URL": "",
                "AGYIS_FLEET_TOKEN": "",
                "AGYIS_FLEET_BOARD_V1": "",
                "AGYIS_FEATURE_FLEET_BOARD_V1": "",
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def _call(self, srv: MCPAppServer, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        resp = srv.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        assert resp is not None
        return resp["result"]

    def test_mcp_fleet_add_auto_node_and_workflow_template_execution(self) -> None:
        defs = {t["name"]: t for t in build_fleet_tool_definitions(_mk_tool)}
        props = defs["fleet_add"]["inputSchema"]["properties"]
        self.assertIn("task_type", props)
        self.assertIn("exclude_nodes", props)

        ctx = FleetToolsContext(
            board_db=self.board_db, jobs_db=self.jobs_db, driver=FleetBoardDriver(self.board_db),
            manifest=self.mf, state_dir=self.state_dir, usage_runner=_fake_usage_ok(88.0),
        )
        srv = MCPAppServer(brain_dir=self.brain_dir, workspace_root=self.ws, state_dir=self.state_dir, fleet_context=ctx)
        fid = self._call(srv, "fleet_init_session", {"title": "W14 Auto", "workspace_root": str(self.ws)})["structuredContent"]["fleet_id"]

        # 1. Auto-route CUDA author -> gpu-worker
        r_cuda = self._call(
            srv, "fleet_add",
            {"fleet_id": fid, "name": "ml-author", "brief": "Run CUDA kernel bench", "node": "auto", "task_type": "cuda"},
        )
        self.assertNotIn("isError", r_cuda)
        sc = r_cuda["structuredContent"]
        self.assertEqual(sc["routed_node"], "gpu-worker")
        self.assertTrue(sc["routing_reasons"])
        self.assertEqual(sc["members"][0]["node_alias"], "gpu-worker")

        # 2. Auto-route verifier excluding author's gpu-worker -> distinct online node
        r_ver = self._call(
            srv, "fleet_add",
            {
                "fleet_id": fid, "name": "verifier", "brief": "Audit #1", "node": "auto",
                "role": "verifier", "task_type": "verify", "exclude_nodes": ["gpu-worker"],
            },
        )
        self.assertNotIn("isError", r_ver)
        self.assertNotEqual(r_ver["structuredContent"]["routed_node"], "gpu-worker")
        self.assertFalse(r_ver["structuredContent"]["same_node_fallback"])

        # 3. End-to-end: apply plan_fleet_workflow("C") payload & templates directly to fleet_plan + fleet_add!
        wf = plan_fleet_workflow("C", manifest=self.mf, snapshot_path=self.snap_path)
        plan_res = self._call(srv, "fleet_plan", {"fleet_id": fid, "plan": wf["fleet_plan_payload"]})
        self.assertNotIn("isError", plan_res)
        for tmpl in wf["fleet_add_templates"]:
            res = self._call(srv, "fleet_add", {"fleet_id": fid, **tmpl, "provision": False})
            self.assertNotIn("isError", res, f"Template failed: {tmpl}")

    def test_cli_route_workflow_add_auto_and_offload_dry_run_vs_execute(self) -> None:
        # 1. `agyis fleet route --workflow feature --json`
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["fleet", "route", "feature", "--workflow", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json"])
        self.assertEqual(rc, 0)
        wf_out = json.loads(buf.getvalue())
        self.assertEqual(wf_out["workflow"], "B")
        self.assertTrue(wf_out["cross_node_verified"])
        self.assertIn("fleet_plan_payload", wf_out)

        # 1b. Explicit `--workflow merge` overrides single-task `merge` collision -> Workflow I
        buf_wfm = io.StringIO()
        with contextlib.redirect_stdout(buf_wfm):
            rc_wfm = cli_main(["fleet", "route", "merge", "--workflow", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json"])
        self.assertEqual(rc_wfm, 0)
        wfm_out = json.loads(buf_wfm.getvalue())
        self.assertEqual(wfm_out["workflow"], "I")
        self.assertEqual(next(s for s in wfm_out["stages"] if s["stage"] == "custodian")["node"], "anchor-box")

        # 2. Auto-detected workflow letter `B` (human table output)
        buf_tbl = io.StringIO()
        with contextlib.redirect_stdout(buf_tbl):
            rc_tbl = cli_main(["fleet", "route", "B", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path)])
        self.assertEqual(rc_tbl, 0)
        self.assertIn("Fleet Workflow B", buf_tbl.getvalue())

        # 3. `agyis fleet route build --offload --exclude gpu-worker --json`
        buf_rt = io.StringIO()
        with contextlib.redirect_stdout(buf_rt):
            rc_rt = cli_main(["fleet", "route", "build", "--offload", "--exclude", "gpu-worker", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json"])
        self.assertEqual(rc_rt, 0)
        rt_out = json.loads(buf_rt.getvalue())
        self.assertNotEqual(rt_out["recommended"]["target"], "gpu-worker")

        # 4. `agyis fleet offload` defaults safely to dry-run preview without calling dispatch_task
        dispatched: List[Dict[str, Any]] = []
        with patch("harness.fleet.dispatch.dispatch_task", side_effect=lambda *a, **kw: dispatched.append({"a": a, "kw": kw}) or {"ok": True}):
            buf_dry = io.StringIO()
            with contextlib.redirect_stdout(buf_dry):
                rc_dry = cli_main([
                    "fleet", "offload", "build", "--prompt", "Run pytest suite",
                    "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_dry, 0)
            dry_out = json.loads(buf_dry.getvalue())
            self.assertTrue(dry_out["dry_run"])
            self.assertEqual(dry_out["target"], "gpu-worker")
            self.assertIsInstance(dry_out.get("reasons"), list)
            self.assertTrue(dry_out["reasons"])
            self.assertEqual(dry_out["reasons"], dry_out["routing"]["recommended"]["reasons"])
            self.assertEqual(dispatched, [])

            # Explicit `--dry-run --json` on `offload test` returns populated top-level `reasons`
            buf_tdry = io.StringIO()
            with contextlib.redirect_stdout(buf_tdry):
                rc_tdry = cli_main([
                    "fleet", "offload", "test", "--prompt", "Run targeted tests", "--dry-run",
                    "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_tdry, 0)
            tdry_out = json.loads(buf_tdry.getvalue())
            self.assertTrue(tdry_out["dry_run"])
            self.assertEqual(tdry_out["target"], "gpu-worker")
            self.assertIsInstance(tdry_out.get("reasons"), list)
            self.assertTrue(tdry_out["reasons"])
            self.assertIn("offload_prefer_remote", tdry_out["reasons"])
            self.assertEqual(tdry_out["reasons"], tdry_out["routing"]["recommended"]["reasons"])
            self.assertEqual(dispatched, [])

            # Explicit `--execute` invokes dispatch_task on resolved remote node
            buf_exec = io.StringIO()
            with contextlib.redirect_stdout(buf_exec):
                rc_exec = cli_main([
                    "fleet", "offload", "build", "--prompt", "Run pytest suite", "--mode", "headless",
                    "--execute", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_exec, 0)
            exec_out = json.loads(buf_exec.getvalue())
            self.assertEqual(exec_out["routed_node"], "gpu-worker")
            self.assertIsInstance(exec_out.get("reasons"), list)
            self.assertTrue(exec_out["reasons"])
            self.assertEqual(exec_out["reasons"], exec_out["routing"]["recommended"]["reasons"])
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0]["a"][0], "gpu-worker")
            self.assertEqual(dispatched[0]["kw"]["mode"], "headless")

            # `--no-dry-run` with `--exclude gpu-worker` executes on next best node
            buf_nodry = io.StringIO()
            with contextlib.redirect_stdout(buf_nodry):
                rc_nodry = cli_main([
                    "fleet", "offload", "docs", "--prompt", "Build docs", "--exclude", "gpu-worker",
                    "--no-dry-run", "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_nodry, 0)
            self.assertEqual(len(dispatched), 2)
            self.assertEqual(dispatched[1]["a"][0], "handheld-box")

            # `agyis fleet offload cloud` with live snapshot routes to virtual:cloud (not physical gpu-worker!)
            buf_cdry = io.StringIO()
            with contextlib.redirect_stdout(buf_cdry):
                rc_cdry = cli_main([
                    "fleet", "offload", "cloud", "--prompt", "Triage overnight PRs",
                    "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_cdry, 0)
            cdry_out = json.loads(buf_cdry.getvalue())
            self.assertTrue(cdry_out["dry_run"])
            self.assertEqual(cdry_out["target"], "cloud:remote-agent")
            self.assertEqual(cdry_out["kind"], "virtual:cloud")
            self.assertEqual(len(dispatched), 2)

            buf_cexec = io.StringIO()
            with contextlib.redirect_stdout(buf_cexec):
                rc_cexec = cli_main([
                    "fleet", "offload", "cloud", "--prompt", "Triage overnight PRs", "--execute",
                    "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
                ])
            self.assertEqual(rc_cexec, 0)
            self.assertEqual(len(dispatched), 3)
            self.assertIsNone(dispatched[2]["a"][0])
            self.assertTrue(dispatched[2]["kw"]["cloud"])

        # 5. CLI `agyis fleet add --node auto --task-type cuda --no-launch --json`
        buf_st = io.StringIO()
        with contextlib.redirect_stdout(buf_st):
            self.assertEqual(cli_main(["fleet", "start", "--title", "CLI Auto", "--db", str(self.board_db.db_path), "--json"]), 0)
        buf_add = io.StringIO()
        with contextlib.redirect_stdout(buf_add):
            rc_add = cli_main([
                "fleet", "add", "cuda-w", "--node", "auto", "--task-type", "cuda", "--brief", "Train model",
                "--no-launch", "--db", str(self.board_db.db_path), "--manifest", str(self.mf_path), "--snapshot", str(self.snap_path), "--json",
            ])
        self.assertEqual(rc_add, 0)
        add_out = json.loads(buf_add.getvalue())
        self.assertEqual(add_out["routed_node"], "gpu-worker")
        self.assertEqual(add_out["member"]["node_alias"], "gpu-worker")
        self.assertTrue(resolve_auto_node("explicit-node")["node"] == "explicit-node")


if __name__ == "__main__":
    unittest.main()
