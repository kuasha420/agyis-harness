# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Issue #187: agy/agentapi fleet preflight, routing, and doctor capabilities."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.unit
from unittest.mock import patch

from harness.cli import build_parser
from harness.commands import fleet as fleet_cli_mod
from harness.commands.fleet_board import _cmd_board_add_or_kill
from harness.crosstalk.crosstalk import _resolve_agentapi_exe
from harness.fleet.assets import visible_dispatch as visible_dispatch_mod
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver, _REAL_POPEN
from harness.fleet.board_server_routes import _create_via_ls_or_agentapi
from harness.fleet.capabilities import (
    build_capability_probe_snippet,
    derive_supported_transports,
    parse_capability_probe_lines,
    preflight_node_transport,
)
from harness.fleet.dispatch import dispatch_task
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.mcp_tools import FleetToolsContext, dispatch_fleet_tool
from harness.fleet.ops import route_task
from harness.fleet.status import build_node_probe_command, parse_node_probe_output
from harness.fleet.workflow_router import resolve_auto_node, resolve_mcp_add_target
from harness.runtime.doctor_report import print_cli_report
from harness.runtime.surface_checks import (
    check_fleet_and_optional_capabilities,
    find_agentapi_binary,
    find_agy_binary,
)


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


class _DummyMCPServer:
    def __init__(self, ctx: FleetToolsContext, state_dir: Path) -> None:
        self._fleet_context = ctx
        self.state_dir = state_dir

    @staticmethod
    def _build_result(text: str, payload: dict) -> dict:
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": False}


class _FakeRemoteRunner:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.calls: list[dict] = []

    def run(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(kwargs)
        return subprocess.CompletedProcess(["ssh"], self.returncode, stdout=self.stdout, stderr="")


class TestIssue187FleetCapabilitiesAndDoctor(unittest.TestCase):
    """Covers per-node agy/agentapi probes, fail-fast preflight, transport-aware routing, and doctor."""

    def test_status_probe_and_parser_extract_agy_agentapi_and_supported_transports(self) -> None:
        probe = build_node_probe_command()
        self.assertIn("AGY_CLI=", probe)
        self.assertIn("AGENTAPI=", probe)
        self.assertIn(".gemini/antigravity/bin/agy", probe)
        self.assertIn("/opt/homebrew/bin/agy", probe)
        self.assertIn(".gemini/antigravity/bin/agentapi", probe)

        raw_both = (
            "HOST=mac-mini\nCPU_CORES=10\nLOADAVG=0.42\nMEM=4096/16384\n"
            "DISK=120G/500G (24%)\nGPU=Apple M2 (10-core GPU)\n"
            "RC_DAEMON=inactive\nLS_COUNT=1\n"
            "AGY_CLI=antigravity-cli 2.43.1\nAGENTAPI=available\n"
        )
        parsed = parse_node_probe_output(raw_both)
        self.assertTrue(parsed["agy_cli_available"])
        self.assertEqual(parsed["agy_cli_version"], "2.43.1")
        self.assertTrue(parsed["agentapi_available"])
        self.assertEqual(parsed["supported_transports"], ["headless_stream", "visible"])

        raw_desktop_only = "HOST=mac-mini\nCPU_CORES=10\nLS_COUNT=1\nAGY_CLI=missing\nAGENTAPI=available\n"
        parsed_desk = parse_node_probe_output(raw_desktop_only)
        self.assertFalse(parsed_desk["agy_cli_available"])
        self.assertIsNone(parsed_desk["agy_cli_version"])
        self.assertTrue(parsed_desk["agentapi_available"])
        self.assertEqual(parsed_desk["supported_transports"], ["visible"])

        raw_none = "HOST=headless-box\nLS_COUNT=0\nAGY_CLI=missing\nAGENTAPI=missing\n"
        parsed_none = parse_node_probe_output(raw_none)
        self.assertEqual(parsed_none["supported_transports"], [])
        self.assertEqual(
            derive_supported_transports(agy_cli_available=True),
            ["headless_stream"],
        )
        self.assertIn("AGY_CLI=", build_capability_probe_snippet())
        self.assertIn('[ -f "$_p" ] && [ -x "$_p" ]', build_capability_probe_snippet())
        self.assertIn("timeout 2", build_capability_probe_snippet())
        self.assertEqual(parse_capability_probe_lines("AGY_CLI=available\nAGENTAPI=missing\n")["agy_cli_available"], True)

        # POSIX sh safety: directory at $HOME/.local/bin/agentapi must NOT report AGENTAPI=available
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td)
            (fake_home / ".local" / "bin" / "agentapi").mkdir(parents=True)
            sh_res = subprocess.run(
                ["sh", "-c", build_capability_probe_snippet()],
                capture_output=True,
                text=True,
                env={"HOME": str(fake_home), "PATH": "/usr/bin:/bin"},
                check=False,
            )
            self.assertEqual(sh_res.returncode, 0, sh_res.stderr)
            parsed_dir = parse_capability_probe_lines(sh_res.stdout)
            self.assertFalse(parsed_dir["agentapi_available"])

    def test_agentapi_and_agy_fallback_resolution_in_non_desktop_shells(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            aa = _make_exec(home / ".gemini" / "antigravity" / "bin" / "agentapi")
            agy = _make_exec(home / ".gemini" / "antigravity" / "bin" / "agy")

            self.assertEqual(find_agentapi_binary(env={"PATH": ""}, home=home), str(aa))
            self.assertEqual(find_agy_binary(env={"PATH": ""}, home=home), str(agy))

            # Non-executable file at fallback path must NOT be returned as executable (POSIX exec bits)
            if os.name == "posix":
                non_exec_home = Path(td) / "non_exec_home"
                non_exec_aa = non_exec_home / ".gemini" / "antigravity" / "bin" / "agentapi"
                non_exec_aa.parent.mkdir(parents=True, exist_ok=True)
                non_exec_aa.write_text("#!/bin/sh\n", encoding="utf-8")
                non_exec_aa.chmod(0o644)
                self.assertIsNone(find_agentapi_binary(env={"PATH": ""}, home=non_exec_home))

            # visible_dispatch.main() resolves ~/.gemini/antigravity/bin/agentapi when PATH/env unset
            with (
                patch.dict("os.environ", {"PATH": "", "HOME": str(home), "ANTIGRAVITY_AGENTAPI_EXE": "", "ANTIGRAVITY_LS_ADDRESS": "", "ANTIGRAVITY_CSRF_TOKEN": ""}, clear=False),
                patch("sys.stdin", io.StringIO(json.dumps({"prompt": "hi", "title": "t"}))),
                patch("sys.stdout", io.StringIO()) as vis_out,
                patch.object(
                    visible_dispatch_mod.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([str(aa)], 0, stdout='{"id":"vis-187"}', stderr=""),
                ) as vis_run,
            ):
                self.assertEqual(visible_dispatch_mod.main(), 0)
                self.assertEqual(os.path.normpath(vis_run.call_args.args[0][0]), os.path.normpath(str(aa)))
                self.assertIn("vis-187", vis_out.getvalue())

            # Explicit env override wins over fallback
            self.assertEqual(
                find_agentapi_binary(env={"PATH": "", "ANTIGRAVITY_AGENTAPI_EXE": "/custom/agentapi"}, home=home),
                "/custom/agentapi",
            )

            # Crosstalk & board_server_routes both honor ~/.gemini/antigravity/bin/agentapi fallback
            with (
                patch.dict("os.environ", {"PATH": "", "ANTIGRAVITY_AGENTAPI_EXE": ""}, clear=False),
                patch("harness.runtime.surface_checks.Path.home", return_value=home),
            ):
                self.assertEqual(_resolve_agentapi_exe(), str(aa))
                with (
                    patch("harness.fleet.board_server_routes.resolve_ls_credentials", return_value=("", "")),
                    patch(
                        "harness.fleet.board_server_routes.subprocess.run",
                        return_value=subprocess.CompletedProcess([str(aa)], 0, stdout='{"conversation_id":"cid-187"}', stderr=""),
                    ) as mock_run,
                ):
                    code, body = _create_via_ls_or_agentapi("hi", title="t", project_id="", model="", tags=[])
                    self.assertEqual(code, 200)
                    self.assertEqual(body["conversation_id"], "cid-187")
                    self.assertEqual(mock_run.call_args.args[0][0], str(aa))

            # visible_dispatch.py standalone script also checks ~/.gemini/antigravity/bin/agentapi
            vis_script = Path(__file__).resolve().parents[2] / "harness" / "fleet" / "assets" / "visible_dispatch.py"
            self.assertIn(".gemini/antigravity/bin/agentapi", vis_script.read_text(encoding="utf-8"))

    def test_route_task_and_auto_node_filter_by_transport_capabilities(self) -> None:
        mf = FleetManifest(
            anchor="desktop",
            nodes=[
                FleetNode(alias="desktop", ssh_host="localhost", role="anchor", hardware_tags=["build"], is_local=True),
                FleetNode(alias="mac-mini", ssh_host="mac-mini", role="compute", hardware_tags=["arm", "build"], is_local=False),
                FleetNode(alias="laptop", ssh_host="laptop", role="compute", hardware_tags=["x86_64", "build"], is_local=False),
            ],
        )
        snap = {
            "generated_at": "2026-12-28T12:00:00Z",
            "nodes": [
                {
                    "alias": "desktop", "reachable": True, "is_local": True, "cpu_cores": 24, "cpu_load": "1.0",
                    "ram_used_mb": 8000, "ram_total_mb": 96000, "latency_ms": 5.0,
                    "active_ls_count": 1, "agy_cli_available": True, "agentapi_available": True,
                    "supported_transports": ["headless_stream", "visible"],
                },
                {
                    "alias": "mac-mini", "reachable": True, "is_local": False, "cpu_cores": 10, "cpu_load": "0.1",
                    "ram_used_mb": 2000, "ram_total_mb": 64000, "latency_ms": 2.0,
                    "active_ls_count": 1, "agy_cli_available": False, "agentapi_available": True,
                    "supported_transports": ["visible"],
                },
                {
                    "alias": "laptop", "reachable": True, "is_local": False, "cpu_cores": 16, "cpu_load": "2.0",
                    "ram_used_mb": 8000, "ram_total_mb": 16000, "latency_ms": 12.0,
                    "active_ls_count": 1, "agy_cli_available": True, "agentapi_available": True,
                    "supported_transports": ["headless_stream", "visible"],
                },
            ],
        }
        # Headless stream routing excludes Desktop-only mac-mini and picks laptop
        res_hs = route_task("build", offload=True, manifest=mf, nodes_snapshot=snap, transport="headless_stream")
        self.assertTrue(res_hs["ok"])
        self.assertEqual(res_hs["recommended"]["target"], "laptop")
        self.assertEqual(res_hs["excluded_unsupported"], ["mac-mini"])

        # Visible transport allows mac-mini (highest RAM/CPU headroom!)
        res_vis = route_task("build", offload=True, manifest=mf, nodes_snapshot=snap, transport="visible")
        self.assertTrue(res_vis["ok"])
        self.assertEqual(res_vis["recommended"]["target"], "mac-mini")
        self.assertEqual(res_vis["excluded_unsupported"], [])

        # resolve_auto_node, resolve_mcp_add_target, CLI --transport, and tag exclusion semantics
        auto_hs = resolve_auto_node("auto", task_type="build", offload=True, manifest=mf, nodes_snapshot=snap, transport="headless_stream")
        self.assertTrue(auto_hs["ok"])
        self.assertEqual(auto_hs["node"], "laptop")

        # Tag-filtered nodes must NOT be misclassified as excluded_offline
        res_cuda = route_task("build", required_tags=["cuda"], manifest=mf, nodes_snapshot=snap)
        self.assertFalse(res_cuda["ok"])
        self.assertEqual(res_cuda["excluded_offline"], [])

        # CLI `agyis fleet route --transport` parses and forwards transport filter
        parsed_cli = build_parser().parse_args(["fleet", "route", "build", "--transport", "visible"])
        self.assertEqual(parsed_cli.transport, "visible")
        self.assertTrue(callable(fleet_cli_mod.register_fleet_parser))

        # resolve_mcp_add_target forwards transport="visible" so Desktop-only mac-mini is chosen
        with tempfile.TemporaryDirectory() as rt_td:
            (Path(rt_td) / "fleet_nodes.json").write_text(json.dumps(snap), encoding="utf-8")
            with patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": rt_td, "AGYIS_FLEET_NODES_FILE": ""}, clear=False):
                tgt_vis, _, err_vis = resolve_mcp_add_target(
                    {"node": "auto", "transport": "visible", "task_type": "build"},
                    is_cloud=False, role="worker", manifest=mf, state_dir=Path(rt_td),
                )
            self.assertIsNone(err_vis)
            self.assertEqual(tgt_vis, "mac-mini")

        # Legacy snapshot (missing agentapi_available/supported_transports, ls_count=0) must NOT falsely exclude visible
        legacy_snap = {
            "nodes": [
                {"alias": "desktop", "reachable": True, "is_local": True, "active_ls_count": 0},
                {"alias": "mac-mini", "reachable": True, "is_local": False, "active_ls_count": 0},
            ]
        }
        res_legacy = route_task("build", offload=True, manifest=mf, nodes_snapshot=legacy_snap, transport="visible")
        self.assertTrue(res_legacy["ok"])
        self.assertEqual(res_legacy["excluded_unsupported"], [])

    def test_preflight_blocks_missing_agy_and_gemini_api_before_spawn(self) -> None:
        mf = FleetManifest(
            anchor="desktop",
            nodes=[
                FleetNode(alias="desktop", ssh_host="localhost", role="anchor", is_local=True),
                FleetNode(alias="mac-mini", ssh_host="mac-mini", role="compute", is_local=False),
            ],
        )
        snap = {
            "nodes": [
                {
                    "alias": "mac-mini", "reachable": True, "is_local": False,
                    "active_ls_count": 1, "agy_cli_available": False, "agentapi_available": True,
                    "supported_transports": ["visible"],
                }
            ]
        }
        # 1. Snapshot-backed preflight fails fast with --visible suggestion
        pf_snap = preflight_node_transport("mac-mini", "headless_stream", manifest=mf, snapshot=snap, allow_live_probe=False)
        self.assertFalse(pf_snap["ok"])
        self.assertEqual(pf_snap["code"], "MISSING_AGY_CLI")
        self.assertTrue(pf_snap["suggest_visible"])
        self.assertIn("--visible", pf_snap["error"])

        # 2. Live SSH preflight (isolated from host fleet_nodes.json) fails fast when remote lacks agy
        with tempfile.TemporaryDirectory() as iso_td:
            ssh_fake = _FakeRemoteRunner("AGY_CLI=missing\nAGENTAPI=available\nLS_COUNT=1\n")
            with patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": iso_td, "AGYIS_FLEET_NODES_FILE": ""}, clear=False):
                pf_ssh = preflight_node_transport(
                    "mac-mini", "headless_stream", manifest=mf, runner=ssh_fake,
                    fallback_state_dir=Path(iso_td), allow_live_probe=True,
                )
            self.assertFalse(pf_ssh["ok"])
            self.assertEqual(pf_ssh["code"], "MISSING_AGY_CLI")
            self.assertEqual(pf_ssh["source"], "live_ssh")
            self.assertIn("--visible", pf_ssh["error"])
            self.assertEqual(len(ssh_fake.calls), 1)

            # Stale implicit fleet_nodes.json with agy=False re-verifies live and succeeds once agy is installed
            (Path(iso_td) / "fleet_nodes.json").write_text(json.dumps(snap), encoding="utf-8")
            ssh_installed = _FakeRemoteRunner("AGY_CLI=antigravity-cli 1.6.4\nAGENTAPI=available\nLS_COUNT=1\n")
            with patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": iso_td, "AGYIS_FLEET_NODES_FILE": ""}, clear=False):
                pf_recheck = preflight_node_transport(
                    "mac-mini", "headless_stream", manifest=mf, runner=ssh_installed,
                    fallback_state_dir=Path(iso_td), allow_live_probe=True,
                )
            self.assertTrue(pf_recheck["ok"])
            self.assertEqual(pf_recheck["source"], "live_ssh")
            self.assertEqual(len(ssh_installed.calls), 1)

        # 3. Cloud 4B fails fast when gemini-api is absent
        with patch("harness.fleet.capabilities.shutil.which", return_value=None):
            pf_cloud = preflight_node_transport("cloud:gemini-api", "cloud_4b", allow_live_probe=True)
        self.assertFalse(pf_cloud["ok"])
        self.assertEqual(pf_cloud["code"], "MISSING_GEMINI_API")

        # 4. MCP fleet_add + CLI fleet add + dispatch_task fail fast without creating board members or jobs
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            snap_file = root / "fleet_nodes.json"
            snap_file.write_text(json.dumps(snap), encoding="utf-8")
            db = FleetBoardDB(root / "board.db")
            fid = db.create_fleet(title="Preflight Test", repo_root=str(root))["fleet_id"]

            # CLI `agyis fleet add` with --snapshot fails fast before upsert_member
            cli_args = argparse.Namespace(
                node="mac-mini", name="worker-mac", role="worker", transport="headless_stream",
                workspace="inherit", workspace_path="", branch="", model="", effort="",
                brief="run tests", host_label="", channel=[], launch=True, wait=False,
                provision=None, from_origin=False, nested_swarm=False, manifest=None,
                repo=root, snapshot=snap_file, task_type="", exclude=[], json=True,
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = _cmd_board_add_or_kill(db, fid, {"repo_root": str(root)}, "add", cli_args)
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["code"], "MISSING_AGY_CLI")
            self.assertIsNone(db.get_member(fid, "worker-mac"))

            # CLI `agyis fleet add --no-launch` skips launch preflight and registers member cleanly
            cli_no_launch = argparse.Namespace(**{**vars(cli_args), "name": "worker-dry", "launch": False})
            buf_nl = io.StringIO()
            with patch("sys.stdout", buf_nl):
                rc_nl = _cmd_board_add_or_kill(db, fid, {"repo_root": str(root)}, "add", cli_no_launch)
            self.assertEqual(rc_nl, 0)
            self.assertIsNotNone(db.get_member(fid, "worker-dry"))

            # MCP fleet_add with live SSH preflight (isolated empty state dir) fails fast before member upsert
            mcp_empty = root / "mcp_empty_state"
            mcp_empty.mkdir()
            mcp_ssh = _FakeRemoteRunner("AGY_CLI=missing\nAGENTAPI=missing\nLS_COUNT=0\n")
            driver = FleetBoardDriver(db, anchor_port=18999, enable_peer_relay=False)
            ctx = FleetToolsContext(
                board_db=db, driver=driver, manifest=mf, state_dir=mcp_empty,
                ssh_runner=mcp_ssh, auto_launch=True,
            )
            srv = _DummyMCPServer(ctx, mcp_empty)
            with (
                patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(mcp_empty), "AGYIS_FLEET_NODES_FILE": ""}, clear=False),
                patch("harness.fleet.mcp_tools.is_feature_enabled", return_value=True),
                patch("harness.fleet.mcp_tools.evaluate_quota_gate") as mock_q,
            ):
                mock_q.return_value.allowed = True
                mock_q.return_value.recommended_effort = None
                mock_q.return_value.to_dict.return_value = {"allowed": True}
                res = dispatch_fleet_tool(
                    srv,
                    "fleet_add",
                    {"fleet_id": fid, "name": "w-mcp", "node": "mac-mini", "brief": "hello", "transport": "headless_stream"},
                    tool_error=lambda m: {"isError": True, "content": [{"type": "text", "text": m}]},
                )
            self.assertTrue(res["isError"])
            self.assertEqual(res["structuredContent"]["gate"], "capability_preflight")
            self.assertEqual(res["structuredContent"]["preflight"]["source"], "live_ssh")
            self.assertEqual(len(mcp_ssh.calls), 1)
            self.assertIsNone(db.get_member(fid, "w-mcp"))

            # Regression (P0): 3-arg FleetToolsContext.local_runner is cleanly adapted (no TypeError)
            local_calls: list[tuple] = []

            def _fake_local_3arg(cmd: str, input_text, timeout: float):  # type: ignore[no-untyped-def]
                local_calls.append((cmd, input_text, timeout))
                return subprocess.CompletedProcess(["sh"], 0, stdout="AGY_CLI=missing\nAGENTAPI=missing\nLS_COUNT=0\n", stderr="")

            ctx_loc = FleetToolsContext(
                board_db=db, driver=driver, manifest=mf, state_dir=mcp_empty,
                local_runner=_fake_local_3arg, auto_launch=True,
            )
            srv_loc = _DummyMCPServer(ctx_loc, mcp_empty)
            with (
                patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(mcp_empty), "AGYIS_FLEET_NODES_FILE": ""}, clear=False),
                patch("harness.fleet.mcp_tools.is_feature_enabled", return_value=True),
                patch("harness.fleet.mcp_tools.evaluate_quota_gate") as mock_q,
            ):
                mock_q.return_value.allowed = True
                mock_q.return_value.recommended_effort = None
                mock_q.return_value.to_dict.return_value = {"allowed": True}
                res_loc = dispatch_fleet_tool(
                    srv_loc,
                    "fleet_add",
                    {"fleet_id": fid, "name": "w-loc", "node": "desktop", "brief": "hello", "transport": "headless_stream"},
                    tool_error=lambda m: {"isError": True, "content": [{"type": "text", "text": m}]},
                )
            self.assertTrue(res_loc["isError"])
            self.assertEqual(res_loc["structuredContent"]["gate"], "capability_preflight")
            self.assertEqual(len(local_calls), 1)
            self.assertIsNone(db.get_member(fid, "w-loc"))

            # FleetBoardDriver.spawn_headless_stream_worker runs preflight by default on _REAL_POPEN and skips when skip_preflight=True
            with (
                patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(mcp_empty), "AGYIS_FLEET_NODES_FILE": ""}, clear=False),
                patch("harness.fleet.capabilities.find_agy_binary", return_value=None),
                patch("harness.fleet.capabilities.find_agentapi_binary", return_value=None),
            ):
                driver._popen = _REAL_POPEN
                with self.assertRaisesRegex(RuntimeError, "antigravity-cli"):
                    driver.spawn_headless_stream_worker(fid, "w-drv", "desktop", brief="hi", manifest=mf)

            # MCP fleet_add passes skip_preflight=True to spawn_headless_stream_worker (no duplicate probe)
            spawn_calls: list[dict] = []
            ctx_ok = FleetToolsContext(
                board_db=db, driver=driver, manifest=mf, state_dir=mcp_empty,
                ssh_runner=_FakeRemoteRunner("AGY_CLI=1.6.4\nAGENTAPI=available\nLS_COUNT=1\n"),
                auto_launch=True,
            )
            srv_ok = _DummyMCPServer(ctx_ok, mcp_empty)
            with (
                patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(mcp_empty), "AGYIS_FLEET_NODES_FILE": ""}, clear=False),
                patch("harness.fleet.mcp_tools.is_feature_enabled", return_value=True),
                patch("harness.fleet.mcp_tools.evaluate_quota_gate") as mock_q,
                patch.object(driver, "spawn_headless_stream_worker", side_effect=lambda *a, **kw: spawn_calls.append(kw)),
            ):
                mock_q.return_value.allowed = True
                mock_q.return_value.recommended_effort = None
                mock_q.return_value.to_dict.return_value = {"allowed": True}
                res_ok = dispatch_fleet_tool(
                    srv_ok,
                    "fleet_add",
                    {"fleet_id": fid, "name": "w-ok", "node": "mac-mini", "brief": "hello", "transport": "headless_stream"},
                    tool_error=lambda m: {"isError": True, "content": [{"type": "text", "text": m}]},
                )
            self.assertFalse(res_ok["isError"])
            self.assertEqual(len(spawn_calls), 1)
            self.assertTrue(spawn_calls[0].get("skip_preflight"))
            driver.close()

            # dispatch_task(cloud=True), mode="headless", and mode="auto"->headless fallback fail fast without creating jobs
            with patch("harness.fleet.capabilities.shutil.which", return_value=None):
                c_res = dispatch_task(None, prompt="test", cloud=True, repo_root=str(root))
            self.assertFalse(c_res["ok"])
            self.assertEqual(c_res["code"], "MISSING_GEMINI_API")

            from harness.fleet.jobs_db import FleetJobsDB
            jdb = FleetJobsDB(root / "jobs.db")
            with (
                patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(mcp_empty), "AGYIS_FLEET_NODES_FILE": ""}, clear=False),
                patch("harness.fleet.capabilities.find_agy_binary", return_value=None),
                patch("harness.fleet.capabilities.find_agentapi_binary", return_value=None),
                patch("harness.fleet.dispatch.evaluate_quota_gate") as mock_dq,
            ):
                mock_dq.return_value.allowed = True
                mock_dq.return_value.recommended_effort = None
                mock_dq.return_value.to_dict.return_value = {"allowed": True}
                h_res = dispatch_task("desktop", prompt="test", mode="headless", manifest=mf, db=jdb)
                self.assertFalse(h_res["ok"])
                self.assertTrue(h_res.get("blocked"))
                self.assertEqual(h_res.get("code"), "MISSING_AGY_CLI")

                # mode="auto" -> visible fails (NO_ACTIVE_LS) -> headless fallback also fails fast on missing agy
                with (
                    patch("harness.fleet.remote_steer.create_remote_visible_conversation", return_value={"ok": False, "error": "no sidecar"}),
                    patch(
                        "harness.fleet.dispatch._run_node_command",
                        return_value=subprocess.CompletedProcess(["sh"], 42, stdout="", stderr="NO_ACTIVE_LS\n"),
                    ),
                ):
                    a_res = dispatch_task("desktop", prompt="test", mode="auto", manifest=mf, db=jdb)
                self.assertFalse(a_res["ok"])
                self.assertTrue(a_res.get("blocked"))
                self.assertEqual(a_res.get("code"), "MISSING_AGY_CLI")

                # When local_runner IS injected (even though runner is None), auto->headless fallback does NOT run live host preflight
                lr_calls: list[str] = []

                def _auto_lr(cmd: str, inp, timeout: float):  # type: ignore[no-untyped-def]
                    lr_calls.append(cmd)
                    if len(lr_calls) == 1:
                        return subprocess.CompletedProcess(["sh"], 42, stdout="", stderr="NO_ACTIVE_LS\n")
                    return subprocess.CompletedProcess(["sh"], 0, stdout='{"conversation_id":"cid-lr-ok"}\n', stderr="")

                with patch("harness.fleet.remote_steer.create_remote_visible_conversation", return_value={"ok": False, "error": "no sidecar"}):
                    a_lr_res = dispatch_task("desktop", prompt="test", mode="auto", manifest=mf, db=jdb, local_runner=_auto_lr)
                self.assertTrue(a_lr_res["ok"])
                self.assertEqual(a_lr_res["effective_mode"], "headless")
                self.assertEqual(len(lr_calls), 2)
            self.assertEqual(len(jdb.list_jobs()), 1)

    def test_doctor_fleet_capabilities_desktop_only_and_optional_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            aa = _make_exec(home / ".gemini" / "antigravity" / "bin" / "agentapi")

            def _fake_which(name: str, path=None):  # type: ignore[no-untyped-def]
                return "/usr/bin/gpg" if name == "gpg" else None

            desktop_only_surfaces = {"desktop_bin": "/Applications/Antigravity.app/Contents/MacOS/Antigravity", "cli_bin": None, "ide_bin": None}
            with patch("harness.runtime.surface_checks.shutil.which", side_effect=_fake_which):
                # Without fleet.json: INFO with Desktop-only impact & --visible remediation
                caps_info = check_fleet_and_optional_capabilities(desktop_only_surfaces, home=home, env={"PATH": ""})
                self.assertEqual(caps_info["status"], "INFO")
                self.assertTrue(caps_info["desktop_only"])
                self.assertIn("headless_stream", caps_info["details"])
                self.assertIn("--visible", caps_info["remediation"])
                by_name = {b["name"]: b for b in caps_info["optional_binaries"]}
                self.assertTrue(by_name["agentapi"]["available"])
                self.assertEqual(by_name["agentapi"]["path"], str(aa))
                self.assertFalse(by_name["gemini-api"]["available"])
                self.assertFalse(by_name["litert-lm"]["available"])
                self.assertTrue(by_name["gpg"]["available"])

                # With fleet.json configured: escalates to WARNING
                fleet_cfg = home / ".config" / "agyis" / "fleet.json"
                fleet_cfg.parent.mkdir(parents=True, exist_ok=True)
                fleet_cfg.write_text('{"anchor":"mac-mini","nodes":[]}', encoding="utf-8")
                caps_warn = check_fleet_and_optional_capabilities(desktop_only_surfaces, home=home, env={"PATH": ""})
                self.assertEqual(caps_warn["status"], "WARNING")
                self.assertTrue(caps_warn["fleet_configured"])

                # When agy is installed: OK
                caps_ok = check_fleet_and_optional_capabilities(
                    {"desktop_bin": "/opt/Antigravity/antigravity", "cli_bin": "/usr/local/bin/agy", "ide_bin": None},
                    home=home,
                    env={"PATH": ""},
                )
                self.assertEqual(caps_ok["status"], "OK")
                self.assertEqual(caps_ok["supported_local_transports"], ["headless_stream", "visible"])

            # Doctor CLI report renders Fleet Readiness and Optional Runtimes
            sample_audit = {
                "os_family": "darwin",
                "hermetic_python_available": "/fake/py314",
                "antigravity_surfaces": desktop_only_surfaces,
                "fleet_capabilities": caps_warn,
                "tiers": {},
                "summary": {"ok": 5, "warning": 1, "outdated": 0, "missing": 0, "total_tools": 5},
            }
            out_buf = io.StringIO()
            with patch("sys.stdout", out_buf):
                print_cli_report(sample_audit)
            rendered = out_buf.getvalue()
            self.assertIn("Fleet Readiness:", rendered)
            self.assertIn("[WARN]", rendered)
            self.assertIn("Optional Runtimes:", rendered)
            self.assertIn("agentapi=ok", rendered)
            self.assertIn("gemini-api=missing", rendered)


if __name__ == "__main__":
    unittest.main()
