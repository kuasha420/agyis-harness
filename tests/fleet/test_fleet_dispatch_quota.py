# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for quota gate, parallel status snapshot, dispatch, fanout, wait, and handoff."""

from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import inspect
import io
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import unittest

import pytest

pytestmark = pytest.mark.integration
from typing import Any, Callable, Dict, List, Optional, Sequence

from harness.cli import build_parser
from harness.fleet.dispatch import (
    REMOTE_PATH_EXPORT, _build_visible_dispatch_cmd, _with_remote_path,
    dispatch_task, exec_on_node, fanout_tasks, handoff_to_node, wait_for_jobs,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, default_virtual_targets
from harness.fleet.quota import evaluate_quota_gate, parse_usage_payload, poll_agy_usage
from harness.fleet.status import _build_gpu_probe_snippet, build_node_probe_command, collect_fleet_status, parse_node_probe_output
from harness.policy.models import AgyisPolicy, FleetPolicy


class FakeRemoteRunner:
    """Deterministic in-memory stand-in for harness.remote.runner.RemoteRunner."""

    def __init__(self, handler: Callable[[str, str, Optional[str]], subprocess.CompletedProcess[str]]) -> None:
        self.handler = handler
        self.calls: List[Dict[str, Any]] = []

    def run(
        self, target: str, remote_cmd: Optional[str] = None, input: Optional[str] = None, port: Optional[int] = None,
        timeout: Optional[int] = None, login_shell: bool = False, extra_options: Optional[List[str]] = None,
        capture_output: bool = True, text: bool = True, check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = remote_cmd or ""
        self.calls.append({"target": target, "cmd": cmd, "input": input, "port": port, "login_shell": login_shell})
        return self.handler(target, cmd, input)


def _usage_runner_from_dict(payload: Dict[str, Any], returncode: int = 0) -> Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    def _run(cmd: Sequence[str], _timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=list(cmd), returncode=returncode, stdout=json.dumps(payload), stderr="")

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

        # Bool values must be rejected (not coerced to 100%/0%)
        self.assertEqual(parse_usage_payload({"gemini": {"remaining_fraction": True}}), [])
        self.assertEqual(parse_usage_payload({"gemini": {"remaining_pct": False}}), [])

        # Default poll_agy_usage timeout must be >= 15.0s for real agy CLI latency
        sig = inspect.signature(poll_agy_usage)
        self.assertGreaterEqual(sig.parameters["timeout"].default, 15.0)

    def test_quota_parses_real_nested_agy_groups_buckets_schema(self) -> None:
        real_schema = {
            "command": {
                "data": {
                    "groups": [
                        {
                            "id": "gemini",
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "remaining_fraction": 0.78,
                                    "reset_time": "2026-12-26T06:00:00Z",
                                },
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "remaining_fraction": 0.91,
                                },
                            ],
                        },
                        {
                            "id": "third_party",
                            "name": "Third-Party Models",
                            "buckets": [
                                {
                                    "id": "3p-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "remaining_fraction": 0.12,
                                },
                            ],
                        },
                    ]
                }
            }
        }
        pools = parse_usage_payload(real_schema)
        self.assertEqual([p.pool for p in pools], ["gemini-5h", "gemini-weekly", "3p-5h"])

        g_gem = evaluate_quota_gate(pool_filter="gemini", runner=_usage_runner_from_dict(real_schema))
        self.assertEqual(g_gem.decision, "allow")
        self.assertEqual(g_gem.remaining_pct, 78.0)

        g_3p = evaluate_quota_gate(pool_filter="3p", requested_effort="xhigh", runner=_usage_runner_from_dict(real_schema))
        self.assertEqual(g_3p.decision, "block")
        self.assertFalse(g_3p.allowed)
        self.assertEqual(g_3p.remaining_pct, 12.0)
        self.assertEqual(g_3p.target_pool, "3p")
        self.assertEqual(g_3p.recommended_effort, "medium")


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

        probe_cmd = build_node_probe_command(("/srv/repo",))
        gpu_snippet = _build_gpu_probe_snippet()
        with self.subTest("probe_command_bracket_escaped_pgrep_and_nvidia_guard"):
            self.assertIn(gpu_snippet, probe_cmd)
            self.assertIn("pgrep -f '[a]gy remote-control'", probe_cmd)
            self.assertNotIn("'agy remote-control'", probe_cmd)
            self.assertIn("pgrep -fc '[l]anguage_server'", probe_cmd)
            self.assertNotIn("'language_server'", probe_cmd)
            self.assertIn("[ -c /dev/nvidia0 ]", probe_cmd)
            self.assertIn("[ -e /dev/nvidiactl ]", probe_cmd)
            self.assertIn("timeout 0.4s nvidia-smi", probe_cmd)

        with self.subTest("probe_sh_exec_zero_pgrep_self_match"):
            bin_dir = self.root / "probe_bin"
            bin_dir.mkdir(exist_ok=True)
            fake_systemctl = bin_dir / "systemctl"
            fake_systemctl.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
            fake_systemctl.chmod(stat.S_IRWXU)
            fake_rocm_skip = bin_dir / "rocm-smi"
            fake_rocm_skip.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake_rocm_skip.chmod(stat.S_IRWXU)
            probe_env = {**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}

            tok = f"agyis_rc_probe_{os.getpid()}"
            escaped_tok = f"[{tok[0]}]{tok[1:]}"
            scoped_probe = (
                probe_cmd.replace("[a]gy remote-control", escaped_tok)
                .replace("[l]anguage_server", escaped_tok)
            )
            proc = subprocess.run(["sh", "-c", scoped_probe], capture_output=True, text=True, env=probe_env, check=False)
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
            parsed_live = parse_node_probe_output(proc.stdout)
            self.assertEqual(parsed_live["remote_control_daemon"], "inactive")
            self.assertEqual(parsed_live["active_ls_count"], 0)
            self.assertIn("LS_COUNT=0\n", proc.stdout)

        with self.subTest("probe_nvidia_device_guard_and_timeout_wrapper"):
            gpu_bin = self.root / "gpu_bin"
            gpu_bin.mkdir(exist_ok=True)
            marker = self.root / "nvidia_called.marker"
            timeout_log = self.root / "timeout_args.log"
            fake_nv = gpu_bin / "nvidia-smi"
            fake_nv.write_text(f"#!/bin/sh\necho called > {marker}\necho 'Fake GPU, 1 MiB, 8192 MiB'\n", encoding="utf-8")
            fake_nv.chmod(stat.S_IRWXU)
            fake_to = gpu_bin / "timeout"
            fake_to.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {timeout_log}\nexit 124\n", encoding="utf-8")
            fake_to.chmod(stat.S_IRWXU)
            for mac_tool in ("ioreg", "system_profiler"):
                stub = gpu_bin / mac_tool
                stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                stub.chmod(stat.S_IRWXU)
            gpu_env = {**os.environ, "PATH": f"{gpu_bin}:{os.environ.get('PATH', '')}"}
            missing_drm = str(self.root / "missing_drm")

            # Missing /dev/nvidia0 short-circuits without invoking nvidia-smi
            missing_cmd = (
                gpu_snippet.replace("/dev/nvidia0", str(self.root / "missing_nvidia0"))
                .replace("/sys/class/drm", missing_drm)
            )
            p_miss = subprocess.run(["sh", "-c", missing_cmd], capture_output=True, text=True, env=gpu_env, check=False)
            self.assertEqual(p_miss.returncode, 0, f"stderr={p_miss.stderr}")
            self.assertEqual(parse_node_probe_output(p_miss.stdout)["gpu"], "none")
            self.assertFalse(marker.exists())

            # Attached char device invokes bounded `timeout 0.4s nvidia-smi` and fails fast to GPU=none on exit 124
            if shutil.which("sh") and Path("/dev/null").exists():
                timeout_log.unlink(missing_ok=True)
                attached_cmd = (
                    gpu_snippet.replace("/dev/nvidia0", "/dev/null")
                    .replace("/dev/nvidiactl", "/dev/null")
                    .replace("/sys/class/drm", missing_drm)
                )
                p_to = subprocess.run(["sh", "-c", attached_cmd], capture_output=True, text=True, env=gpu_env, check=False)
                self.assertEqual(p_to.returncode, 0, f"stderr={p_to.stderr}")
                self.assertEqual(parse_node_probe_output(p_to.stdout)["gpu"], "none")
                logged_lines = timeout_log.read_text(encoding="utf-8").splitlines()
                self.assertTrue(logged_lines and logged_lines[0].startswith("0.4s nvidia-smi "))

        with self.subTest("probe_rocm_lspci_and_drm_fallback_chain"):
            fb_bin = self.root / "gpu_fb_bin"
            fb_bin.mkdir(exist_ok=True)
            fake_to_pass = fb_bin / "timeout"
            fake_to_pass.write_text("#!/bin/sh\nshift\nexec \"$@\"\n", encoding="utf-8")
            fake_to_pass.chmod(stat.S_IRWXU)
            fake_sc_fb = fb_bin / "systemctl"
            fake_sc_fb.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
            fake_sc_fb.chmod(stat.S_IRWXU)
            fake_rocm = fb_bin / "rocm-smi"
            fake_lspci = fb_bin / "lspci"
            fb_env = {**os.environ, "PATH": f"{fb_bin}:{os.environ.get('PATH', '')}"}
            no_nv_gpu = gpu_snippet.replace("/dev/nvidia0", str(self.root / "missing_nvidia0"))

            # 1. ROCm CSV output extracts Card Series cleanly
            fake_rocm.write_text(
                "#!/bin/sh\n"
                "echo 'WARNING: deprecated' >&2\n"
                "echo 'device,Card Series,Card Model,Card Vendor'\n"
                "echo 'card0,AMD Radeon RX 6600 XT,0x73ff,Advanced Micro Devices Inc.'\n",
                encoding="utf-8",
            )
            fake_rocm.chmod(stat.S_IRWXU)
            p_rocm = subprocess.run(["sh", "-c", no_nv_gpu], capture_output=True, text=True, env=fb_env, check=False)
            self.assertEqual(p_rocm.returncode, 0, f"stderr={p_rocm.stderr}")
            self.assertEqual(parse_node_probe_output(p_rocm.stdout)["gpu"], "AMD Radeon RX 6600 XT")

            # 1b. ROCm plain-text output also extracts Card Series cleanly
            fake_rocm.write_text(
                "#!/bin/sh\n"
                "echo 'GPU[0]\t\t: Card Series: \t\tAMD Radeon Vega 8'\n",
                encoding="utf-8",
            )
            p_rocm_plain = subprocess.run(["sh", "-c", no_nv_gpu], capture_output=True, text=True, env=fb_env, check=False)
            self.assertEqual(p_rocm_plain.returncode, 0, f"stderr={p_rocm_plain.stderr}")
            self.assertEqual(parse_node_probe_output(p_rocm_plain.stdout)["gpu"], "AMD Radeon Vega 8")

            # 2. ROCm empty/N/A falls back to lspci stripping (prog-if ...) and (rev ...) in either order
            fake_rocm.write_text("#!/bin/sh\necho 'device,Card Series'\necho 'card0,N/A'\n", encoding="utf-8")
            fake_lspci.write_text(
                "#!/bin/sh\n"
                "echo '00:00.0 Host bridge: Advanced Micro Devices, Inc.'\n"
                "echo '04:00.0 VGA compatible controller: Advanced Micro Devices, Inc. [AMD/ATI] VanGogh [AMD Custom GPU 0405] (prog-if 00 [VGA controller]) (rev ae)'\n",
                encoding="utf-8",
            )
            fake_lspci.chmod(stat.S_IRWXU)
            p_lspci = subprocess.run(["sh", "-c", no_nv_gpu], capture_output=True, text=True, env=fb_env, check=False)
            self.assertEqual(p_lspci.returncode, 0, f"stderr={p_lspci.stderr}")
            gpu_lspci = parse_node_probe_output(p_lspci.stdout)["gpu"]
            self.assertEqual(gpu_lspci, "AMD VanGogh [AMD Custom GPU 0405]")
            self.assertLessEqual(len(gpu_lspci), 120)
            self.assertNotIn("\n", gpu_lspci)

            # 2b. Long dual-GPU lspci output in full probe_cmd stays single-line <=120 chars without leaking into RC_DAEMON
            fake_lspci.write_text(
                "#!/bin/sh\n"
                "echo '00:02.0 VGA compatible controller: Intel Corporation " + ("A" * 70) + " (rev 0c)'\n"
                "echo '01:00.0 3D controller: NVIDIA Corporation " + ("B" * 70) + " (rev a1)'\n",
                encoding="utf-8",
            )
            no_nv_full = probe_cmd.replace("/dev/nvidia0", (self.root / "missing_nvidia0").as_posix())
            p_long = subprocess.run(["sh", "-c", no_nv_full], capture_output=True, text=True, env=fb_env, check=False)
            self.assertEqual(p_long.returncode, 0, f"stderr={p_long.stderr}")
            self.assertEqual(len([ln for ln in p_long.stdout.splitlines() if ln.startswith("GPU=")]), 1)
            gpu_long = parse_node_probe_output(p_long.stdout)["gpu"]
            self.assertLessEqual(len(gpu_long), 120)
            self.assertTrue(gpu_long.startswith("Intel A"))
            self.assertIn("RC_DAEMON=", p_long.stdout)

            # 3. Empty rocm-smi + empty lspci falls back to /sys/class/drm/card*/device/vendor
            fake_lspci.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake_drm = self.root / "fake_drm"
            (fake_drm / "card1" / "device").mkdir(parents=True, exist_ok=True)
            (fake_drm / "card1" / "device" / "vendor").write_text("0x1002\n", encoding="utf-8")
            (fake_drm / "card1" / "device" / "device").write_text("0x73ff\n", encoding="utf-8")
            drm_cmd = no_nv_gpu.replace("/sys/class/drm", fake_drm.as_posix())
            p_drm = subprocess.run(["sh", "-c", drm_cmd], capture_output=True, text=True, env=fb_env, check=False)
            self.assertEqual(p_drm.returncode, 0, f"stderr={p_drm.stderr}")
            self.assertEqual(parse_node_probe_output(p_drm.stdout)["gpu"], "AMD DRM 0x73ff")

    def test_exec_and_auto_visible_with_headless_fallback(self) -> None:
        # 1. exec_on_node prepends remote SSH PATH without double-prefixing or mutating local commands
        runner = FakeRemoteRunner(
            lambda _t, cmd, _i: subprocess.CompletedProcess(args=[], returncode=0, stdout=f"ran:{cmd}\n", stderr="")
        )
        ex = exec_on_node("gpu-1", "uname -a", manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(ex["ok"])
        self.assertEqual(runner.calls[0]["cmd"], f"{REMOTE_PATH_EXPORT}; uname -a")
        self.assertIn("uname -a", ex["stdout"])
        ex_dup = exec_on_node("gpu-1", f"{REMOTE_PATH_EXPORT}; uname -a", manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(ex_dup["ok"])
        self.assertEqual(runner.calls[1]["cmd"].count(REMOTE_PATH_EXPORT), 1)
        self.assertEqual(_with_remote_path(""), "")
        local_cmds: List[str] = []
        ex_local = exec_on_node(
            "anchor-1", "uname -a", manifest=self.manifest,
            local_runner=lambda cmd, _i, _t: (local_cmds.append(cmd) or subprocess.CompletedProcess(args=[], returncode=0, stdout=cmd, stderr="")),
        )
        self.assertTrue(ex_local["ok"])
        self.assertEqual(local_cmds, ["uname -a"])
        self.assertNotIn(REMOTE_PATH_EXPORT, ex_local["stdout"])

        # 2. auto mode succeeds via visible ConversationService over SSH stdin (with remote PATH export)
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
        self.assertTrue(vis_runner.calls[0]["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; "))
        self.assertIsNotNone(vis_runner.calls[0]["input"])
        self.assertIn("Benchmark training loop", vis_runner.calls[0]["input"])

        # 3. auto mode falls back cleanly sidecar -> visible_dispatch -> headless when NO_ACTIVE_LS (exit 42)
        def _fallback_handler(_t: str, cmd: str, inp: Optional[str]) -> subprocess.CompletedProcess[str]:
            if "/api/crosstalk/create" in cmd:
                return subprocess.CompletedProcess(
                    args=[],
                    returncode=42,
                    stdout=json.dumps({"ok": False, "code": "SIDECAR_NOT_RUNNING", "error": "No live sidecar"}),
                    stderr="",
                )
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
        self.assertEqual(len(fb_runner.calls), 3)
        self.assertTrue(all(c["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; ") for c in fb_runner.calls))
        self.assertIn("agy -p --output-format stream-json", fb_runner.calls[-1]["cmd"])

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

        with self.subTest("fleet_exec_cli_flexible_flag_ordering_and_double_dash_preservation"):
            parser = build_parser()
            args_before = parser.parse_args(["fleet", "exec", "--json", "--timeout", "15", "gpu-1", "--", "echo --json"])
            args_after = parser.parse_args(["fleet", "exec", "gpu-1", "--json", "--timeout", "15", "--", "echo --json"])
            self.assertEqual(args_before.node, "gpu-1")
            self.assertEqual(args_after.node, "gpu-1")
            self.assertTrue(args_before.json)
            self.assertTrue(args_after.json)
            self.assertEqual(args_before.timeout, 15)
            self.assertEqual(args_after.timeout, 15)
            self.assertEqual(args_before.cmd, ["echo --json"])
            self.assertEqual(args_after.cmd, ["echo --json"])
            self.assertEqual(vars(args_before), vars(args_after))

            # Unquoted flags after `--` stay untouched as remote command tokens
            args_unquoted = parser.parse_args(
                ["fleet", "exec", "gpu-1", "--timeout", "15", "--json", "--", "ls", "--timeout", "99", "--json"]
            )
            self.assertEqual(args_unquoted.timeout, 15)
            self.assertTrue(args_unquoted.json)
            self.assertEqual(args_unquoted.cmd, ["ls", "--timeout", "99", "--json"])

            # Flags ONLY after `--` never mutate outer fleet exec options (including --help)
            args_remote_only = parser.parse_args(["fleet", "exec", "gpu-1", "--", "echo", "--json", "--timeout", "5", "--help"])
            self.assertFalse(args_remote_only.json)
            self.assertEqual(args_remote_only.timeout, 30)
            self.assertEqual(args_remote_only.cmd, ["echo", "--json", "--timeout", "5", "--help"])

            # Split flags before and after `<node>` with `=` syntax and `--login-shell`
            args_split = parser.parse_args(
                ["fleet", "exec", "--json", "gpu-1", "--timeout=15", "--login-shell", "--", "ls --timeout"]
            )
            self.assertTrue(args_split.json)
            self.assertEqual(args_split.timeout, 15)
            self.assertTrue(args_split.login_shell)
            self.assertEqual(args_split.cmd, ["ls --timeout"])

            # Invalid flags before `--`, dangling value flags before `--`, and leading `--` fail cleanly with exit 2
            for bad_argv in (
                ["fleet", "exec", "gpu-1", "--bogus", "--", "echo", "hi"],
                ["fleet", "exec", "gpu-1", "--timeout", "--", "echo", "hi"],
                ["fleet", "exec", "--", "echo", "--json"],
            ):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    with self.assertRaises(SystemExit) as cm:
                        parser.parse_args(bad_argv)
                self.assertEqual(cm.exception.code, 2, f"argv={bad_argv} stderr={err_buf.getvalue()}")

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
        self.assertTrue(all(c["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; ") for c in fan_runner.calls))
        self.assertEqual(fan["mode"], "headless")
        self.assertEqual(fan["barrier"]["total"], 2)
        self.assertTrue(fan["barrier"]["all_terminal"])
        self.assertTrue(ledger_path.is_file())
        self.assertIn("Operator Ledger", ledger_path.read_text(encoding="utf-8"))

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
        self.assertTrue(ho_runner.calls[0]["cmd"].startswith(f"{REMOTE_PATH_EXPORT}; "))
        self.assertEqual(ho["effective_mode"], "visible")
        self.assertIn("[CROSSTALK-V1]", ho["baton_prompt"])
        self.assertNotIn("sk-proj-1234567890", ho["baton_prompt"])
        self.assertNotIn("/home/alice", ho["baton_prompt"])
        self.assertIn("[CROSSTALK-V1]", ho_runner.calls[0]["input"])

        # handoff_to_node defaults to mode="auto" and falls back cleanly from visible -> headless on NO_ACTIVE_LS
        ho_args = build_parser().parse_args(["fleet", "handoff", "gpu-1", "--brief", "hi"])
        self.assertEqual(ho_args.mode, "auto")

        def _ho_fallback_handler(_t: str, cmd: str, inp: Optional[str]) -> subprocess.CompletedProcess[str]:
            if "python3 -s -c" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=42, stdout="", stderr="NO_ACTIVE_LS\n")
            return subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps({"ok": True}), stderr="")

        ho_fb = handoff_to_node(
            "gpu-1",
            brief="Fallback baton check",
            manifest=self.manifest,
            workspace_root=self.root,
            db=self.db,
            runner=FakeRemoteRunner(_ho_fallback_handler),  # type: ignore[arg-type]
            usage_runner=_usage_runner_from_dict({"gemini": {"remaining_fraction": 0.85}}),
        )
        self.assertTrue(ho_fb["ok"])
        self.assertEqual(ho_fb["requested_mode"], "auto")
        self.assertEqual(ho_fb["effective_mode"], "headless")
        self.assertEqual(ho_fb["fallback_reason"], "no_active_ls")

    @unittest.skipIf(os.name == "nt", "Requires POSIX sh with /usr/bin/python3")
    def test_visible_dispatch_cmd_executes_real_connect_rpc_and_no_ls_fallback(self) -> None:
        # 1. Unreachable loopback port & clean PATH -> valid Python, exits 42 with NO_ACTIVE_LS (no SyntaxError!)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            dead_port = sock.getsockname()[1]
        node = FleetNode(alias="gpu-1", ssh_host="dev@gpu-1.example.test", agentapi_port=dead_port)
        cmd = _build_visible_dispatch_cmd(node)
        py_dir = str(Path(os.path.dirname(os.path.realpath("/usr/bin/python3"))))
        clean_env = {
            "PATH": os.pathsep.join(dict.fromkeys([py_dir, "/bin", "/usr/bin"])),
            "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{dead_port}",
            "ANTIGRAVITY_CSRF_TOKEN": "tok-dead",
        }
        proc_dead = subprocess.run(
            ["sh", "-c", cmd],
            input=json.dumps({"prompt": "ping", "title": "Test", "ls_address": f"127.0.0.1:{dead_port}"}),
            capture_output=True,
            text=True,
            env=clean_env,
            check=False,
        )
        self.assertEqual(proc_dead.returncode, 42, f"stderr={proc_dead.stderr}")
        self.assertIn("NO_ACTIVE_LS", proc_dead.stderr)

        # 2. Live loopback Connect RPC stub verifies real ConversationService/CreateConversation JSON schema
        received: Dict[str, Any] = {}

        class _ConnectHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                received["path"] = self.path
                received["csrf"] = self.headers.get("x-antigravity-csrf-token")
                received["connect_ver"] = self.headers.get("Connect-Protocol-Version")
                received["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                resp_bytes = json.dumps({"conversation": {"id": "conv_real_http_9"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        server = HTTPServer(("127.0.0.1", 0), _ConnectHandler)
        live_port = server.server_address[1]
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        try:
            live_node = FleetNode(alias="gpu-1", ssh_host="dev@gpu-1.example.test", agentapi_port=live_port)
            live_cmd = _build_visible_dispatch_cmd(live_node)
            live_env = {**clean_env, "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{live_port}", "ANTIGRAVITY_CSRF_TOKEN": "csrf-xyz"}
            proc_live = subprocess.run(
                ["sh", "-c", live_cmd],
                input=json.dumps({"prompt": "Run live check", "title": "Live Title", "ls_address": f"127.0.0.1:{live_port}"}),
                capture_output=True,
                text=True,
                env=live_env,
                check=False,
            )
        finally:
            thread.join(timeout=2.0)
            server.server_close()

        self.assertEqual(proc_live.returncode, 0, f"stderr={proc_live.stderr}")
        self.assertEqual(received["path"], "/product.v1.ConversationService/CreateConversation")
        self.assertEqual(received["csrf"], "csrf-xyz")
        self.assertEqual(received["connect_ver"], "1")
        self.assertEqual(received["body"], {"title": "Live Title", "prompt": [{"text": "Run live check"}]})
        self.assertEqual(json.loads(proc_live.stdout)["conversation"]["id"], "conv_real_http_9")

    def test_wait_for_jobs_polls_ring4b_with_default_cli_runner(self) -> None:
        # Place an executable fake gemini-api on PATH and verify wait_for_jobs polls Ring 4B when cloud_runner=None
        bin_dir = self.root / "fake_bin"
        bin_dir.mkdir()
        if os.name == "nt":
            fake_cli = bin_dir / "gemini-api.cmd"
            fake_cli.write_text(
                '@echo {"status":"completed","tokens_used":4321,"branch_or_pr":"cloud/done"}\r\n',
                encoding="utf-8",
            )
        else:
            fake_cli = bin_dir / "gemini-api"
            fake_cli.write_text(
                "#!/bin/sh\necho '{\"status\":\"completed\",\"tokens_used\":4321,\"branch_or_pr\":\"cloud/done\"}'\n",
                encoding="utf-8",
            )
            fake_cli.chmod(stat.S_IRWXU)

        job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity-preview-09-2026",
            mode="cloud_4b",
            status="running",
            result={"remote_job_id": "rem_default_poll"},
        )
        orig_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{orig_path}"
        try:
            res = wait_for_jobs(job["job_id"], db=self.db, timeout=5.0, poll_interval=0.0, sleep_fn=lambda _s: None)
        finally:
            os.environ["PATH"] = orig_path

        self.assertTrue(res["ok"])
        self.assertEqual(res["job"]["status"], "completed")
        self.assertEqual(res["job"]["tokens_used"], 4321)

    def test_dispatch_visible_sidecar_first_and_fallback_chain(self) -> None:
        ok_usage = _usage_runner_from_dict({"gemini": {"remaining_fraction": 0.85}})

        # 1. Remote mode="visible" succeeds immediately via sidecar POST /api/crosstalk/create (no visible_dispatch.py call!)
        sc_runner = FakeRemoteRunner(
            lambda _t, _c, _i: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({
                    "ok": True,
                    "conversation_id": "cid-sidecar-88",
                    "transport_used": "ls_connect",
                    "result": {"conversation": {"id": "cid-sidecar-88"}},
                }),
                stderr="",
            )
        )
        res_sc = dispatch_task(
            "gpu-1",
            prompt="Launch visible GPU task",
            mode="visible",
            title="GPU Visible",
            model="gemini-4",
            manifest=self.manifest,
            db=self.db,
            runner=sc_runner,  # type: ignore[arg-type]
            usage_runner=ok_usage,
        )
        self.assertTrue(res_sc["ok"], res_sc)
        self.assertEqual(res_sc["effective_mode"], "visible")
        self.assertEqual(res_sc["conversation_id"], "cid-sidecar-88")
        self.assertEqual(res_sc["remote_conversation_id"], "cid-sidecar-88")
        self.assertEqual(res_sc["transport_used"], "ls_connect")
        self.assertEqual(len(sc_runner.calls), 1)
        sent_req = json.loads(sc_runner.calls[0]["input"] or "{}")
        self.assertEqual(sent_req["action"], "create")
        self.assertEqual(sent_req["payload"]["title"], "GPU Visible")
        self.assertEqual(sent_req["payload"]["model"], "gemini-4")
        saved_job = self.db.get_job(res_sc["job"]["job_id"])
        assert saved_job is not None
        self.assertEqual(saved_job["result"]["conversation_id"], "cid-sidecar-88")
        self.assertEqual(saved_job["result"]["transport_used"], "ls_connect")

        # 2. Local anchor mode="visible" succeeds directly against local loopback sidecar /api/crosstalk/create
        op_tok = "op_tok_dispatch_local_secret"
        local_received: List[Dict[str, Any]] = []

        class _LocalCreateHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps({"ok": True, "port": srv.server_address[1]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                if self.headers.get("Authorization") != f"Bearer {op_tok}":
                    self.send_response(401)
                    self.end_headers()
                    return
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                local_received.append({"path": self.path, "body": json.loads(raw.decode("utf-8"))})
                body = json.dumps({"ok": True, "conversation_id": "cid-local-7", "transport_used": "agentapi", "result": {"id": "cid-local-7"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        srv = HTTPServer(("127.0.0.1", 0), _LocalCreateHandler)
        t_srv = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        t_srv.start()
        try:
            local_broker = self.root / "local_dispatch_broker.json"
            local_broker.write_text(
                json.dumps({"pid": os.getpid(), "host": "127.0.0.1", "port": srv.server_address[1], "operator_token": op_tok}),
                encoding="utf-8",
            )
            res_loc = dispatch_task(
                "anchor-1",
                prompt="Open local desktop task",
                mode="visible",
                title="Local Visible",
                manifest=self.manifest,
                db=self.db,
                broker_file=local_broker,
                usage_runner=ok_usage,
            )
        finally:
            srv.shutdown()
            t_srv.join(timeout=2.0)
            srv.server_close()

        self.assertTrue(res_loc["ok"], res_loc)
        self.assertEqual(res_loc["conversation_id"], "cid-local-7")
        self.assertEqual(res_loc["transport_used"], "agentapi")
        self.assertEqual(local_received[0]["path"], "/api/crosstalk/create")
        self.assertNotIn(op_tok, json.dumps(res_loc))

        # 3. Remote sidecar SIDECAR_NOT_RUNNING -> falls back cleanly to visible_dispatch.py
        def _sidecar_down_vis_ok(_t: str, cmd: str, _i: Optional[str]) -> subprocess.CompletedProcess[str]:
            if "/api/crosstalk/create" in cmd:
                return subprocess.CompletedProcess(
                    args=[], returncode=42,
                    stdout=json.dumps({"ok": False, "code": "SIDECAR_NOT_RUNNING", "error": "No live sidecar"}),
                    stderr="",
                )
            return subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout=json.dumps({"conversation": {"id": "cid-vis-fallback"}}),
                stderr="",
            )

        fb_vis_runner = FakeRemoteRunner(_sidecar_down_vis_ok)
        res_fb_vis = dispatch_task(
            "gpu-1", prompt="Fallback to visible script", mode="visible",
            manifest=self.manifest, db=self.db, runner=fb_vis_runner, usage_runner=ok_usage,  # type: ignore[arg-type]
        )
        self.assertTrue(res_fb_vis["ok"], res_fb_vis)
        self.assertEqual(res_fb_vis["effective_mode"], "visible")
        self.assertEqual(res_fb_vis["conversation_id"], "cid-vis-fallback")
        self.assertEqual(res_fb_vis["remote_conversation_id"], "cid-vis-fallback")
        self.assertEqual(len(fb_vis_runner.calls), 2)

        # 4. .dirtyroom/ prompt blocked pre-SSH in visible mode (never falls back to visible_dispatch.py!)
        blk_runner = FakeRemoteRunner(lambda _t, _c, _i: subprocess.CompletedProcess(args=[], returncode=0, stdout="{}", stderr=""))
        res_dirty = dispatch_task(
            "gpu-1", prompt="Inspect .dirtyroom/secret.bin", mode="visible",
            manifest=self.manifest, db=self.db, runner=blk_runner, usage_runner=ok_usage,  # type: ignore[arg-type]
        )
        self.assertFalse(res_dirty["ok"])
        self.assertTrue(res_dirty.get("blocked"))
        self.assertEqual(res_dirty.get("code"), "dirtyroom_leakage")
        self.assertEqual(blk_runner.calls, [])


if __name__ == "__main__":
    unittest.main()
