# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for quota gate, parallel status snapshot, dispatch, fanout, wait, and handoff."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from typing import Any, Callable, Dict, List, Optional, Sequence

from harness.fleet.dispatch import (
    dispatch_task,
    exec_on_node,
    fanout_tasks,
    handoff_to_node,
    wait_for_jobs,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, default_virtual_targets
from harness.fleet.quota import evaluate_quota_gate, parse_usage_payload, poll_agy_usage
from harness.fleet.status import collect_fleet_status, parse_node_probe_output
from harness.policy.models import AgyisPolicy, FleetPolicy


class FakeRemoteRunner:
    """Deterministic in-memory stand-in for harness.remote.runner.RemoteRunner."""

    def __init__(
        self,
        handler: Callable[[str, str, Optional[str]], subprocess.CompletedProcess[str]],
    ) -> None:
        self.handler = handler
        self.calls: List[Dict[str, Any]] = []

    def run(
        self,
        target: str,
        remote_cmd: Optional[str] = None,
        input: Optional[str] = None,
        port: Optional[int] = None,
        timeout: Optional[int] = None,
        login_shell: bool = False,
        extra_options: Optional[List[str]] = None,
        capture_output: bool = True,
        text: bool = True,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = remote_cmd or ""
        self.calls.append({"target": target, "cmd": cmd, "input": input, "port": port, "login_shell": login_shell})
        return self.handler(target, cmd, input)


def _usage_runner_from_dict(payload: Dict[str, Any], returncode: int = 0) -> Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    def _run(cmd: Sequence[str], _timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=list(cmd),
            returncode=returncode,
            stdout=json.dumps(payload),
            stderr="",
        )

    return _run


class TestQuotaGate(unittest.TestCase):
    def test_tiered_quota_allow_soft_warn_block_and_force(self) -> None:
        policy = AgyisPolicy(fleet=FleetPolicy(quota_soft_warn_pct=20.0, quota_hard_floor_pct=5.0))

        # >= 20% -> allow without downgrade
        res_ok = evaluate_quota_gate(
            policy=policy,
            requested_effort="xhigh",
            runner=_usage_runner_from_dict(
                {"gemini": {"five_hour": {"remaining_fraction": 0.65, "reset_time": "2026-12-26T06:00:00Z"}}}
            ),
        )
        self.assertEqual(res_ok.decision, "allow")
        self.assertTrue(res_ok.allowed)
        self.assertEqual(res_ok.remaining_pct, 65.0)
        self.assertEqual(res_ok.recommended_effort, "xhigh")
        self.assertFalse(res_ok.downgraded)

        # 5% <= remaining < 20% -> soft_warn + downgrade xhigh -> medium
        res_warn = evaluate_quota_gate(
            policy=policy,
            requested_effort="xhigh",
            runner=_usage_runner_from_dict(
                {"pools": [{"name": "gemini_5h", "remaining_fraction": 0.14}, {"name": "3p_5h", "remaining_fraction": 0.40}]}
            ),
        )
        self.assertEqual(res_warn.decision, "soft_warn")
        self.assertTrue(res_warn.allowed)
        self.assertEqual(res_warn.recommended_effort, "medium")
        self.assertTrue(res_warn.downgraded)

        # < 5% -> block unless --force
        low_runner = _usage_runner_from_dict({"pools": [{"name": "3p_5h", "remaining_fraction": 0.03}]})
        res_block = evaluate_quota_gate(policy=policy, requested_effort="high", force=False, runner=low_runner)
        self.assertEqual(res_block.decision, "block")
        self.assertFalse(res_block.allowed)
        self.assertIn("--force", res_block.reason)

        res_forced = evaluate_quota_gate(policy=policy, requested_effort="high", force=True, runner=low_runner)
        self.assertEqual(res_forced.decision, "allow_forced")
        self.assertTrue(res_forced.allowed)
        self.assertTrue(res_forced.forced)
        self.assertEqual(res_forced.recommended_effort, "medium")

    def test_quota_fail_open_when_agy_unavailable(self) -> None:
        def _missing(_cmd: Sequence[str], _t: float) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("agy binary not found")

        snap = poll_agy_usage(runner=_missing)
        self.assertFalse(snap["available"])
        self.assertIn("failing open", snap["warning"])

        gate = evaluate_quota_gate(runner=_missing, requested_effort="high")
        self.assertEqual(gate.decision, "allow")
        self.assertTrue(gate.allowed)
        self.assertTrue(gate.fail_open)
        self.assertEqual(gate.recommended_effort, "high")

        # Zero remaining fraction must parse as 0.0% (not skipped as falsy)
        pools = parse_usage_payload({"gemini": {"remaining_fraction": 0.0}})
        self.assertEqual(len(pools), 1)
        self.assertEqual(pools[0].remaining_pct, 0.0)


class TestFleetStatusAndDispatch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._orig_state = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.root / "state")
        self.db = FleetJobsDB(self.root / "jobs.db")
        self.manifest = FleetManifest(
            anchor="anchor-1",
            nodes=[
                FleetNode(alias="anchor-1", ssh_host="localhost", role="anchor", repo_roots=("/srv/repo",), is_local=True),
                FleetNode(
                    alias="gpu-1",
                    ssh_host="dev@gpu-1.example.test",
                    role="compute",
                    hardware_tags=("cuda", "ram_64gb"),
                    repo_roots=("/srv/repo",),
                    agentapi_port=41234,
                ),
                FleetNode(
                    alias="worker-2",
                    ssh_host="dev@worker-2.example.test",
                    role="worker",
                    hardware_tags=("ram_32gb",),
                    repo_roots=("/srv/repo",),
                ),
            ],
            virtual_targets=default_virtual_targets(),
        )

    def tearDown(self) -> None:
        if self._orig_state is None:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        else:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self._orig_state
        self.tmp.cleanup()

    def test_parallel_fleet_status_and_atomic_snapshot(self) -> None:
        sample_probe = "\n".join(
            [
                "HOST=gpu-1",
                "CPU_CORES=16",
                "LOADAVG=0.72",
                "MEM=12000/65536",
                "DISK=120G/1.0T (12%)",
                "GPU=Example GPU 24GB, 1024 MiB, 24576 MiB",
                "RC_DAEMON=active",
                "LS_COUNT=2",
                "GIT=/srv/repo|main|abc1234|1",
            ]
        )
        parsed = parse_node_probe_output(sample_probe)
        self.assertEqual(parsed["cpu_cores"], 16)
        self.assertEqual(parsed["ram_total_mb"], 65536)
        self.assertEqual(parsed["remote_control_daemon"], "active")
        self.assertEqual(parsed["active_ls_count"], 2)
        self.assertTrue(parsed["git_repos"][0]["dirty"])

        def _ssh_handler(target: str, _cmd: str, _inp: Optional[str]) -> subprocess.CompletedProcess[str]:
            if target == "dev@gpu-1.example.test":
                return subprocess.CompletedProcess(args=[], returncode=0, stdout=sample_probe, stderr="")
            return subprocess.CompletedProcess(args=[], returncode=255, stdout="", stderr="ssh: connect timeout")

        def _local_probe(_cmd: str, _t: float) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="HOST=anchor-1\nCPU_CORES=8\nLOADAVG=0.20\nMEM=4000/32768\nDISK=50G/500G (10%)\nGPU=none\nRC_DAEMON=active\nLS_COUNT=1\n",
                stderr="",
            )

        snap_file = self.root / "state" / "fleet_nodes.json"
        status = collect_fleet_status(
            manifest=self.manifest,
            runner=FakeRemoteRunner(_ssh_handler),  # type: ignore[arg-type]
            local_runner=_local_probe,
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.80}}),
            include_cloud=True,
            cloud_status_provider=lambda: {"ok": True, "surface_4a": {"available": False, "sessions": []}, "surface_4b": {"total_jobs": 0}},
            snapshot_path=snap_file,
        )
        self.assertEqual(status["summary"]["total_nodes"], 3)
        self.assertEqual(status["summary"]["reachable_nodes"], 2)
        self.assertEqual(status["summary"]["unreachable_nodes"], 1)
        self.assertTrue(snap_file.is_file())
        persisted = json.loads(snap_file.read_text(encoding="utf-8"))
        self.assertEqual(persisted["schema_version"], "fleet.nodes.v1")
        self.assertEqual(len(persisted["nodes"]), 3)
        self.assertIn("cloud", persisted)

    def test_exec_and_auto_visible_with_headless_fallback(self) -> None:
        # 1. exec_on_node
        runner = FakeRemoteRunner(
            lambda _t, cmd, _i: subprocess.CompletedProcess(args=[], returncode=0, stdout=f"ran:{cmd}\n", stderr="")
        )
        ex = exec_on_node("gpu-1", "uname -a", manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(ex["ok"])
        self.assertIn("ran:uname -a", ex["stdout"])

        # 2. auto mode succeeds via visible ConversationService over SSH stdin
        vis_runner = FakeRemoteRunner(
            lambda _t, _c, inp: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"conversation": {"id": "conv_visible_101"}}),
                stderr="",
            )
        )
        res_vis = dispatch_task(
            "gpu-1",
            prompt="Benchmark training loop",
            mode="auto",
            effort="xhigh",
            manifest=self.manifest,
            db=self.db,
            runner=vis_runner,  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.15}}),
        )
        self.assertTrue(res_vis["ok"])
        self.assertEqual(res_vis["effective_mode"], "visible")
        self.assertEqual(res_vis["effective_effort"], "medium")  # soft_warn downgraded xhigh -> medium
        self.assertEqual(res_vis["remote_conversation_id"], "conv_visible_101")
        self.assertIsNotNone(vis_runner.calls[0]["input"])
        self.assertIn("Benchmark training loop", vis_runner.calls[0]["input"])

        # 3. auto mode falls back cleanly to headless when NO_ACTIVE_LS (exit 42)
        def _fallback_handler(_t: str, cmd: str, inp: Optional[str]) -> subprocess.CompletedProcess[str]:
            if "ConversationService" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=42, stdout="", stderr="NO_ACTIVE_LS\n")
            return subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"status": "ok", "echo": inp}),
                stderr="",
            )

        fb_runner = FakeRemoteRunner(_fallback_handler)
        res_fb = dispatch_task(
            "gpu-1",
            prompt="Run headless fallback task",
            mode="auto",
            manifest=self.manifest,
            db=self.db,
            runner=fb_runner,  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.70}}),
        )
        self.assertTrue(res_fb["ok"])
        self.assertEqual(res_fb["effective_mode"], "headless")
        self.assertEqual(res_fb["fallback_reason"], "no_active_ls")
        self.assertEqual(len(fb_runner.calls), 2)
        self.assertIn("agy -p --output-format stream-json", fb_runner.calls[1]["cmd"])

        # 4. Quota < 5% blocks dispatch unless --force
        res_blk = dispatch_task(
            "gpu-1",
            prompt="Should block",
            manifest=self.manifest,
            db=self.db,
            runner=vis_runner,  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.02}}),
        )
        self.assertFalse(res_blk["ok"])
        self.assertTrue(res_blk["blocked"])

    def test_fanout_barrier_wait_and_stdin_handoff(self) -> None:
        fan_runner = FakeRemoteRunner(
            lambda target, cmd, inp: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"node_target": target, "received": inp}),
                stderr="",
            )
        )
        ledger_path = self.root / "fanout_ledger.md"
        fan = fanout_tasks(
            ["gpu-1", "worker-2"],
            {"gpu-1": "Run CUDA tests", "worker-2": "Run integration lint"},
            ledger_out=ledger_path,
            manifest=self.manifest,
            db=self.db,
            runner=fan_runner,  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.55}}),
        )
        self.assertTrue(fan["ok"])
        self.assertEqual(fan["mode"], "headless")
        self.assertEqual(fan["barrier"]["total"], 2)
        self.assertTrue(fan["barrier"]["all_terminal"])
        self.assertTrue(ledger_path.is_file())
        self.assertIn("Anchor Operator Ledger", ledger_path.read_text(encoding="utf-8"))

        # wait_for_jobs over completed group returns immediately
        w_grp = wait_for_jobs(fan["group_id"], db=self.db, timeout=5.0, sleep_fn=lambda _s: None)
        self.assertTrue(w_grp["ok"])
        self.assertEqual(w_grp["kind"], "group")
        self.assertFalse(w_grp["timed_out"])

        # wait_for_jobs polls Ring 4B cloud job until completed
        c_job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity-preview-09-2026",
            mode="cloud_4b",
            status="running",
            result={"remote_job_id": "rem_4b_99"},
        )
        poll_count = {"n": 0}

        def _cloud_poller(cmd: Sequence[str], _cwd: Optional[Path], _t: float) -> subprocess.CompletedProcess[str]:
            poll_count["n"] += 1
            st = "running" if poll_count["n"] == 1 else "completed"
            return subprocess.CompletedProcess(
                args=list(cmd),
                returncode=0,
                stdout=json.dumps({"status": st, "tokens_used": 12345, "branch_or_pr": "cloud/fix-1"}),
                stderr="",
            )

        w_cloud = wait_for_jobs(
            c_job["job_id"],
            db=self.db,
            timeout=5.0,
            poll_interval=0.0,
            cloud_runner=_cloud_poller,
            sleep_fn=lambda _s: None,
        )
        self.assertTrue(w_cloud["ok"])
        self.assertEqual(w_cloud["job"]["status"], "completed")
        self.assertEqual(w_cloud["job"]["tokens_used"], 12345)

        # handoff_to_node redacts secrets/paths, blocks .dirtyroom/, streams stdin, dispatches visible
        ho_blocked = handoff_to_node(
            "gpu-1",
            brief="Inspect .dirtyroom/binary.so next",
            manifest=self.manifest,
            db=self.db,
            runner=fan_runner,  # type: ignore[arg-type]
        )
        self.assertFalse(ho_blocked["ok"])
        self.assertTrue(ho_blocked["blocked"])

        ho_runner = FakeRemoteRunner(
            lambda _t, _c, _i: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"conversation": {"id": "conv_ho_77"}}),
                stderr="",
            )
        )
        ho = handoff_to_node(
            "gpu-1",
            caller_cid="cid_origin_1",
            brief="Debug API_KEY=sk-proj-1234567890abcdefghijklmnop in /home/alice/project/app.py",
            role_hint="builder",
            manifest=self.manifest,
            workspace_root=self.root,
            db=self.db,
            runner=ho_runner,  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.90}}),
        )
        self.assertTrue(ho["ok"])
        self.assertEqual(ho["effective_mode"], "visible")
        self.assertIn("[CROSSTALK-V1]", ho["baton_prompt"])
        self.assertNotIn("sk-proj-1234567890", ho["baton_prompt"])
        self.assertNotIn("/home/alice", ho["baton_prompt"])
        self.assertIn("[CROSSTALK-V1]", ho_runner.calls[0]["input"])


if __name__ == "__main__":
    unittest.main()
