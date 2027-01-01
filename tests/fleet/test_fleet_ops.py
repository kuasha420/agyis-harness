# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for fleet sync-git, keepawake, 4-stage recover, capability route, and sidecar."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from typing import Any, Callable, Dict, List, Optional

from harness.automation.templates import validate_sidecar_config
from harness.cli import main as cli_main
from harness.fleet.manifest import FleetManifest, FleetNode, VirtualTarget, save_manifest
from harness.fleet.ops import keepawake_node, recover_node, route_task, sidecar_install, sidecar_status
from harness.fleet.status import _build_gpu_probe_snippet, build_node_probe_command, parse_node_probe_output
import pytest

pytestmark = pytest.mark.integration
from harness.fleet.sync_git import sync_node_git


class FakeOpsRemoteRunner:
    """In-memory RemoteRunner stand-in tracking SSH calls and socket cleanups."""

    def __init__(
        self,
        handler: Callable[[str, str], subprocess.CompletedProcess[str]],
    ) -> None:
        self.handler = handler
        self.calls: List[Dict[str, Any]] = []
        self.cleaned_targets: List[str] = []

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
        self.calls.append({"target": target, "cmd": cmd})
        return self.handler(target, cmd)

    def cleanup_target_socket(
        self,
        target: str,
        port: Optional[int] = None,
        extra_options: Optional[List[str]] = None,
        socket_dir: Optional[Path] = None,
    ) -> List[Path]:
        self.cleaned_targets.append(target)
        return [Path(f"/tmp/cm_{target}")]


class TestFleetOps(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest = FleetManifest(
            anchor="anchor-box",
            nodes=[
                FleetNode(
                    alias="anchor-box",
                    ssh_host="localhost",
                    role="anchor",
                    hardware_tags=("ram_32gb",),
                    repo_roots=("/srv/app",),
                    is_local=True,
                ),
                FleetNode(
                    alias="gpu-node",
                    ssh_host="dev@gpu-node.example.test",
                    role="compute",
                    hardware_tags=("cuda", "ram_64gb"),
                    repo_roots=("/srv/app",),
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
                    target_id="cloud:gemini-api",
                    kind="cloud",
                    surface="4b",
                    capabilities=("cloud", "programmatic", "ci", "airgap"),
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
                    capabilities=("gpu", "tpu", "ml", "train"),
                    enabled=True,
                ),
            ],
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sync_git_clean_dirty_guard_and_worktree(self) -> None:
        # 1. Dirty tree refuses destructive pull --ff-only
        dirty_runner = FakeOpsRemoteRunner(
            lambda _t, cmd: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=" M src/main.py\n" if "status --porcelain" in cmd else "",
                stderr="",
            )
        )
        res_dirty = sync_node_git("gpu-node", manifest=self.manifest, runner=dirty_runner)  # type: ignore[arg-type]
        self.assertFalse(res_dirty["ok"])
        self.assertTrue(res_dirty["dirty"])
        self.assertEqual(res_dirty["stage"], "dirty_guard")

        # 2. Clean tree fetches and runs pull --ff-only
        clean_runner = FakeOpsRemoteRunner(
            lambda _t, cmd: subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        )
        res_clean = sync_node_git(
            "gpu-node",
            branch="main",
            manifest=self.manifest,
            runner=clean_runner,  # type: ignore[arg-type]
        )
        self.assertTrue(res_clean["ok"])
        self.assertEqual(len(clean_runner.calls), 3)
        self.assertIn("pull --ff-only", clean_runner.calls[2]["cmd"])

        # 3. Isolated --worktree succeeds even when main checkout is dirty
        wt_runner = FakeOpsRemoteRunner(
            lambda _t, cmd: subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=" M dirty.py\n" if "status --porcelain" in cmd else "Preparing worktree",
                stderr="",
            )
        )
        res_wt = sync_node_git(
            "gpu-node",
            worktree="feature-x",
            manifest=self.manifest,
            runner=wt_runner,  # type: ignore[arg-type]
        )
        self.assertTrue(res_wt["ok"])
        self.assertTrue(res_wt["dirty_main_tree"])
        self.assertEqual(res_wt["worktree_path"], "/srv/app/.worktrees/feature-x")
        self.assertEqual(res_wt["branch"], "fleet/feature-x")

    def test_keepawake_systemd_inhibit_and_bounds(self) -> None:
        runner = FakeOpsRemoteRunner(
            lambda _t, _cmd: subprocess.CompletedProcess(args=[], returncode=0, stdout="43210\n", stderr="")
        )
        res = keepawake_node("gpu-node", minutes=90, manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(res["ok"])
        self.assertEqual(res["seconds"], 5400)
        self.assertEqual(res["pid"], 43210)
        self.assertIn("systemd-inhibit", res["command"])

        bad = keepawake_node("gpu-node", minutes=0, manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertFalse(bad["ok"])

    def test_recover_4_stage_socket_retry_dirty_worktree_and_daemon(self) -> None:
        pong_attempts = {"n": 0}

        def _recover_handler(_target: str, cmd: str) -> subprocess.CompletedProcess[str]:
            if cmd == "echo PONG":
                pong_attempts["n"] += 1
                if pong_attempts["n"] == 1:
                    return subprocess.CompletedProcess(args=[], returncode=255, stdout="", stderr="ControlSocket broken")
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="PONG\n", stderr="")
            if "free -m" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="MEM=8000/65536\nDISK=42%\n", stderr="")
            if "index.lock" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="REPO=/srv/app|3|yes|2\n", stderr="")
            if "DAEMON=" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=0, stdout="DAEMON=inactive\nLS=0\n", stderr="")
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        runner = FakeOpsRemoteRunner(_recover_handler)
        rec = recover_node("gpu-node", manifest=self.manifest, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(rec["ok"])
        self.assertFalse(rec["healthy"])
        self.assertEqual(len(rec["stages"]), 4)
        self.assertTrue(rec["stages"][0]["ok"])  # Recovered after ControlMaster cleanup!
        self.assertEqual(runner.cleaned_targets, ["dev@gpu-node.example.test"])
        self.assertEqual(len(rec["dirty_repos"]), 1)
        self.assertTrue(rec["dirty_repos"][0]["stale_index_lock"])
        self.assertFalse(rec["stages"][3]["ok"])
        self.assertTrue(any("agy remote-control start" in r for r in rec["recommendations"]))

        with self.subTest("stage4_pgrep_bracket_escaped_zero_self_match"):
            s4_cmd = next(c["cmd"] for c in runner.calls if "DAEMON=" in c["cmd"])
            self.assertIn("pgrep -f '[a]gy remote-control'", s4_cmd)
            self.assertNotIn("'agy remote-control'", s4_cmd)
            self.assertIn("pgrep -fc '[l]anguage_server'", s4_cmd)
            self.assertNotIn("'language_server'", s4_cmd)

            bin_dir = self.root / "ops_bin"
            bin_dir.mkdir(exist_ok=True)
            fake_sc = bin_dir / "systemctl"
            fake_sc.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
            fake_sc.chmod(stat.S_IRWXU)
            tok = f"agyis_ops_probe_{os.getpid()}"
            esc = f"[{tok[0]}]{tok[1:]}"
            scoped = s4_cmd.replace("[a]gy remote-control", esc).replace("[l]anguage_server", esc)
            proc = subprocess.run(
                ["sh", "-c", scoped],
                capture_output=True,
                text=True,
                env={**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"},
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
            self.assertEqual(proc.stdout.strip().splitlines(), ["DAEMON=inactive", "LS=0"])

    def test_route_matches_physical_and_virtual_targets(self) -> None:
        r_cuda = route_task("cuda", manifest=self.manifest)
        self.assertTrue(r_cuda["ok"])
        self.assertEqual(r_cuda["recommended"]["target"], "gpu-node")

        r_tpu = route_task("ml", required_tags=("tpu",), manifest=self.manifest)
        self.assertTrue(r_tpu["ok"])
        self.assertEqual(r_tpu["recommended"]["target"], "compute:colab-mcp")

        r_sync = route_task("bulk-sync", manifest=self.manifest)
        self.assertTrue(r_sync["ok"])
        self.assertEqual(r_sync["recommended"]["target"], "storage:rclone")

        r_cloud = route_task("pr-triage", manifest=self.manifest)
        self.assertTrue(r_cloud["ok"])
        self.assertEqual(r_cloud["recommended"]["target"], "cloud:remote-agent")

    def test_sidecar_install_disabled_by_default_and_cli_route(self) -> None:
        cfg_dir = self.root / "gemini_cfg"
        before = sidecar_status(config_dir=cfg_dir)
        self.assertFalse(before["installed"])

        installed = sidecar_install(config_dir=cfg_dir, workspace_root=self.root, tz="UTC")
        self.assertTrue(installed["ok"])
        self.assertFalse(installed["enabled"])
        self.assertFalse((cfg_dir / "config.json").exists())

        written_cfg = json.loads(Path(installed["path"]).read_text(encoding="utf-8"))
        valid, errors = validate_sidecar_config(written_cfg)
        self.assertTrue(valid, f"Unexpected sidecar validation errors: {errors}")

        after = sidecar_status(config_dir=cfg_dir)
        self.assertTrue(after["installed"])
        self.assertTrue(after["valid"])
        self.assertFalse(after["enabled"])

        # CLI route smoke check
        mf_path = save_manifest(self.manifest, self.root / "mf.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["fleet", "route", "cuda", "--manifest", str(mf_path), "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["recommended"]["target"], "gpu-node")

        with self.subTest("cli_fleet_exec_flexible_flag_ordering_e2e"):
            for argv in (
                ["fleet", "exec", "--json", "--timeout", "15", "--manifest", str(mf_path), "anchor-box", "--", "echo --json"],
                ["fleet", "exec", "anchor-box", "--json", "--timeout", "15", "--manifest", str(mf_path), "--", "echo --json"],
            ):
                ebuf = io.StringIO()
                with contextlib.redirect_stdout(ebuf):
                    erc = cli_main(argv)
                self.assertEqual(erc, 0)
                eparsed = json.loads(ebuf.getvalue())
                self.assertTrue(eparsed["ok"])
                self.assertEqual(eparsed["node"], "anchor-box")
                self.assertEqual(eparsed["stdout"].strip(), "--json")

            ebuf_u = io.StringIO()
            with contextlib.redirect_stdout(ebuf_u):
                erc_u = cli_main(
                    ["fleet", "exec", "anchor-box", "--timeout", "15", "--json", "--manifest", str(mf_path), "--", "echo", "--timeout", "--json"]
                )
            self.assertEqual(erc_u, 0)
            eparsed_u = json.loads(ebuf_u.getvalue())
            self.assertTrue(eparsed_u["ok"])
            self.assertEqual(" ".join(eparsed_u["stdout"].split()), "--timeout --json")

        with self.subTest("local_sh_gpu_probe_single_line_and_bounded"):
            gpu_snippet = _build_gpu_probe_snippet()
            self.assertIn("timeout 0.6s lspci", gpu_snippet)
            self.assertNotIn("timeout 0.3s lspci", gpu_snippet)
            probe_cmd = build_node_probe_command()
            proc = subprocess.run(["sh", "-c", probe_cmd], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
            gpu_lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("GPU=")]
            self.assertEqual(len(gpu_lines), 1, f"stdout={proc.stdout}")
            parsed_probe = parse_node_probe_output(proc.stdout)
            self.assertLessEqual(len(parsed_probe["gpu"]), 120)
            self.assertNotIn("\n", parsed_probe["gpu"])
            if Path("/sys/class/drm").is_dir() and any(Path("/sys/class/drm").glob("card*/device/vendor")):
                self.assertNotEqual(parsed_probe["gpu"], "none")


if __name__ == "__main__":
    unittest.main()
