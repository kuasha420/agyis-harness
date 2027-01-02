# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for RC2 P0-1 (local node aliases) and P0-2 (safe_cwd resilience)."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, List
import unittest
from unittest.mock import patch

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import FleetBoardDriver
from harness.fleet.manifest import LOCAL_NODE_ALIASES, FleetManifest, FleetNode
from harness.fleet.mcp_tools import FleetToolsContext, dispatch_fleet_tool
import pytest

pytestmark = pytest.mark.unit
from harness.fleet.sync_git import _resolve_fleet_node, cleanup_remote_worktree
from harness.gui import watchtower_data
from harness.utils.paths import safe_cwd


def _tool_error(msg: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": msg}], "structuredContent": {"ok": False, "error": msg}, "isError": True}


def _fake_usage_ok(_cmd: Any, _timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        [], 0, stdout=json.dumps({"pools": [{"pool": "gemini", "remaining_pct": 85.0}]}), stderr=""
    )


def _fake_shell_ok(calls: List[str]) -> Any:
    def _run(cmd: str, _timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")

    return _run


class _FakeServer:
    def __init__(self, state_dir: Path, ctx: FleetToolsContext, workspace_root: Any = None) -> None:
        self.state_dir = state_dir
        self.workspace_root = workspace_root
        self._fleet_context = ctx
        self._fleet_auto_launch = False

    def _build_result(self, text: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": False}


class TestLocalNodeAliases(unittest.TestCase):
    """P0-1: Sentinel aliases resolve cleanly to the manifest's local/anchor node."""

    def test_get_node_resolves_sentinel_aliases_to_is_local(self) -> None:
        anchor = FleetNode(alias="workstation-a", ssh_host="localhost", role="anchor", is_local=True)
        remote = FleetNode(alias="worker-b", ssh_host="worker-b.lan", role="worker", is_local=False)
        manifest = FleetManifest(anchor="workstation-a", nodes=[remote, anchor])

        for alias in ("local", "LOCAL", "localhost", "LocalHost", "anchor", "ANCHOR", "coordinator"):
            self.assertEqual(manifest.get_node(alias), anchor, f"Failed for {alias!r}")
        self.assertIsNone(manifest.get_node("nonexistent"))

    def test_get_node_literal_match_wins_and_fallbacks_work(self) -> None:
        literal = FleetNode(alias="local", ssh_host="literal.lan", role="worker", is_local=False)
        is_loc = FleetNode(alias="host-1", ssh_host="localhost", role="worker", is_local=True)
        manifest_lit = FleetManifest(anchor="host-1", nodes=[is_loc, literal])
        self.assertEqual(manifest_lit.get_node("local"), literal)
        self.assertEqual(manifest_lit.get_node("localhost"), is_loc)

        by_anchor = FleetNode(alias="primary", ssh_host="localhost", role="worker", is_local=False)
        manifest_anchor = FleetManifest(anchor="primary", nodes=[by_anchor])
        self.assertEqual(manifest_anchor.get_node("local"), by_anchor)

        by_role = FleetNode(alias="node-a", ssh_host="localhost", role="anchor", is_local=False)
        manifest_role = FleetManifest(anchor="", nodes=[by_role])
        self.assertEqual(manifest_role.get_node("coordinator"), by_role)

    def test_resolve_fleet_node_and_cleanup_remote_worktree_accept_local(self) -> None:
        calls: List[str] = []
        anchor = FleetNode(alias="my-anchor", ssh_host="localhost", role="anchor", is_local=True, repo_roots=("/repo",))
        manifest = FleetManifest(anchor="my-anchor", nodes=[anchor])

        self.assertEqual(_resolve_fleet_node("local", manifest=manifest), anchor)
        self.assertEqual(_resolve_fleet_node("Coordinator", manifest=manifest), anchor)

        # Even if a fake manifest does not override get_node(), fallback still resolves sentinel aliases.
        fake_manifest = SimpleNamespace(anchor="my-anchor", nodes=[anchor], get_node=lambda _a: None)
        self.assertEqual(_resolve_fleet_node("local", manifest=fake_manifest), anchor)  # type: ignore[arg-type]

        res = cleanup_remote_worktree(
            "local",
            Path("/repo"),
            "flt-1",
            "dev",
            manifest=manifest,
            local_runner=_fake_shell_ok(calls),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["node"], "my-anchor")
        if sys.platform == "win32":
            import base64
            prefix = "powershell -NoProfile -NonInteractive -EncodedCommand "
            self.assertTrue(calls and calls[0].startswith(prefix))
            decoded = base64.b64decode(calls[0][len(prefix):].strip()).decode("utf-16le")
            self.assertIn("worktree remove", decoded)
        else:
            self.assertTrue(calls and "worktree remove" in calls[0])
        self.assertTrue(LOCAL_NODE_ALIASES >= {"local", "localhost", "anchor", "coordinator"})

    def test_fleet_add_local_share_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_dir = tmp_path / "state"
            repo_dir = tmp_path / "repo"
            repo_dir.mkdir(parents=True)
            calls: List[str] = []
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                db = FleetBoardDB(state_dir / "board.db")
                driver = FleetBoardDriver(db, auto_start_broker=False)
                anchor = FleetNode(alias="anchor-box", ssh_host="localhost", role="anchor", is_local=True, repo_roots=(str(repo_dir),))
                ctx = FleetToolsContext(
                    board_db=db,
                    driver=driver,
                    manifest=FleetManifest(anchor="anchor-box", nodes=[anchor]),
                    state_dir=state_dir,
                    usage_runner=_fake_usage_ok,
                    shell_runner=_fake_shell_ok(calls),
                    auto_launch=False,
                    allow_remote_http=False,
                )
                srv = _FakeServer(state_dir, ctx, workspace_root=repo_dir)
                init_res = dispatch_fleet_tool(srv, "fleet_init_session", {"title": "rc2", "workspace_root": str(repo_dir)}, tool_error=_tool_error)
                self.assertFalse(init_res["isError"], init_res)
                fid = init_res["structuredContent"]["fleet_id"]

                add_res = dispatch_fleet_tool(
                    srv,
                    "fleet_add",
                    {"fleet_id": fid, "name": "builder", "node": "local", "workspace": "share", "brief": "build it"},
                    tool_error=_tool_error,
                )
                self.assertFalse(add_res["isError"], add_res)
                self.assertTrue(add_res["structuredContent"]["ok"])
                member = add_res["structuredContent"]["members"][0]
                self.assertEqual(member["workspace_mode"], "share")
                self.assertTrue(member["worktree_path"] if "worktree_path" in member else member["workspace_path"])
                self.assertTrue(calls)

                for alias, wname in (("coordinator", "coord-w"), ("LOCAL", "local-w")):
                    res = dispatch_fleet_tool(
                        srv,
                        "fleet_add",
                        {"fleet_id": fid, "name": wname, "node": alias, "brief": "check local"},
                        tool_error=_tool_error,
                    )
                    self.assertFalse(res["isError"], res)
                    self.assertTrue(res["structuredContent"]["members"][0]["local"], f"Expected local=True for {alias!r}")


class TestSafeCwdResilience(unittest.TestCase):
    """P0-2: Deleted CWD (FileNotFoundError/OSError) never crashes MCP tools, watchtower, or watcher."""

    def test_safe_cwd_falls_back_to_home_or_explicit(self) -> None:
        custom = Path("/tmp/fallback-dir")
        with patch("harness.utils.paths.Path.cwd", side_effect=FileNotFoundError(2, "No such file or directory")):
            self.assertEqual(safe_cwd(), Path.home())
            self.assertEqual(safe_cwd(fallback=custom), custom)
        with patch("harness.utils.paths.Path.cwd", side_effect=OSError(2, "gone")):
            self.assertEqual(safe_cwd(), Path.home())

    def test_mcp_tools_survive_deleted_cwd_and_prefer_fleet_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_dir = tmp_path / "state"
            repo_dir = tmp_path / "repo"
            repo_dir.mkdir(parents=True)
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                db = FleetBoardDB(state_dir / "board.db")
                driver = FleetBoardDriver(db, auto_start_broker=False)
                fleet = db.create_fleet(title="cwd-test", repo_root=str(repo_dir))
                fid = fleet["fleet_id"]
                db.upsert_member(fid, "worker-1", node_alias="anchor", role="worker", transport="local", workspace_mode="inherit", local=True)
                db.post_message(fid, "coordinator", "@worker-1 hello")

                ctx = FleetToolsContext(
                    board_db=db,
                    driver=driver,
                    manifest=FleetManifest(anchor="anchor-box", nodes=[FleetNode(alias="anchor-box", ssh_host="localhost", role="anchor", is_local=True)]),
                    state_dir=state_dir,
                    usage_runner=_fake_usage_ok,
                    auto_launch=False,
                    allow_remote_http=False,
                )
                srv = _FakeServer(state_dir, ctx, workspace_root=None)
                with patch("harness.utils.paths.Path.cwd", side_effect=FileNotFoundError(2, "No such file or directory")):
                    read_res = dispatch_fleet_tool(srv, "fleet_read", {"fleet_id": fid}, tool_error=_tool_error)
                    self.assertFalse(read_res["isError"], read_res)
                    self.assertEqual(read_res["structuredContent"]["count"], 1)

                    status_res = dispatch_fleet_tool(srv, "fleet_status", {"fleet_id": fid}, tool_error=_tool_error)
                    self.assertFalse(status_res["isError"], status_res)
                    self.assertEqual(status_res["structuredContent"]["fleet_id"], fid)

                    kill_res = dispatch_fleet_tool(srv, "fleet_kill", {"fleet_id": fid, "name": "worker-1"}, tool_error=_tool_error)
                    self.assertFalse(kill_res["isError"], kill_res)
                    self.assertTrue(kill_res["structuredContent"]["ok"])

    def test_watchtower_data_survives_deleted_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            brain.mkdir()
            with patch("harness.utils.paths.Path.cwd", side_effect=FileNotFoundError(2, "No such file or directory")):
                dag = watchtower_data.load_fleet_and_dag_snapshot(workspace_root=None, brain_dir=brain)
                self.assertIn("dag", dag)
                ob = watchtower_data.load_obligation_coverage(workspace_root=None)
                self.assertFalse(ob["available"])
                pol = watchtower_data.load_policy_and_automations(workspace_root=None)
                self.assertIn("policy_available", pol)

    def test_subswarm_watcher_is_standalone_and_guards_getcwd(self) -> None:
        watcher_path = Path(__file__).resolve().parents[2] / "harness" / "fleet" / "assets" / "subswarm_watcher.py"
        src = watcher_path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                self.assertFalse(node.module.startswith("harness"), f"Unexpected harness import: {node.module}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith("harness"), f"Unexpected harness import: {alias.name}")
        self.assertIn("except OSError:", src)
        self.assertIn('os.path.expanduser("~")', src)


if __name__ == "__main__":
    unittest.main()
