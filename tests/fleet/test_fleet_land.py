# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for F5 LAN SSH worktree provisioning, fetching, cleanup, and Gate 2 landing."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.integration
from typing import Any, Callable, Dict, List, Optional, Sequence

from harness.cli import main as cli_main
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.harvest import land_fleet_worker, render_harvest_operator_ledger
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.sync_git import (
    _shell_path,
    cleanup_remote_worktree,
    fetch_remote_worker_branch,
    provision_remote_worktree,
)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Fleet Bot",
        "GIT_AUTHOR_EMAIL": "fleet@example.test",
        "GIT_COMMITTER_NAME": "Fleet Bot",
        "GIT_COMMITTER_EMAIL": "fleet@example.test",
    }
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env, check=True)


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")


class _RecordingSSHRunner:
    def __init__(self, handler: Optional[Callable[[str, str], subprocess.CompletedProcess[str]]] = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.handler = handler

    def run(
        self,
        target: str,
        remote_cmd: Optional[str] = None,
        port: Optional[int] = None,
        timeout: Optional[int] = None,
        capture_output: bool = True,
        text: bool = True,
        **_kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        cmd = remote_cmd or ""
        self.calls.append({"target": target, "port": port, "cmd": cmd})
        if self.handler is not None:
            return self.handler(target, cmd)
        return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")


class TestRemoteWorktreeAndLanding(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_provision_fetch_cleanup_remote_ssh_command_contracts(self) -> None:
        node = FleetNode(
            alias="gpu-node",
            ssh_host="dev@gpu-node.example.test",
            ssh_port=2222,
            role="compute",
            repo_roots=("/srv/app",),
        )
        local_cmds: List[str] = []
        ssh_runner = _RecordingSSHRunner()

        def _fake_local(cmd: str, _timeout: float) -> subprocess.CompletedProcess[str]:
            local_cmds.append(cmd)
            return subprocess.CompletedProcess(args=[cmd], returncode=0, stdout="", stderr="")

        # 1. Default LAN SSH push -> isolated worktree (never touches remote main/develop)
        prov = provision_remote_worktree(
            node,
            self.root / "app",
            "flt-42",
            "w-core",
            ssh_runner=ssh_runner,  # type: ignore[arg-type]
            local_runner=_fake_local,
        )
        self.assertTrue(prov["ok"])
        self.assertEqual(prov["worktree_path"], "/srv/app/.worktrees/fleet-flt-42-w-core")
        self.assertEqual(prov["branch_name"], "fleet/flt-42/w-core")
        self.assertEqual(prov["base_ref"], "refs/fleet/flt-42/base")
        self.assertEqual(len(local_cmds), 1)
        self.assertIn("push ssh://dev@gpu-node.example.test:2222/srv/app HEAD:refs/fleet/flt-42/base --force", local_cmds[0])
        self.assertEqual(len(ssh_runner.calls), 1)
        self.assertIn("rev-parse --git-path info/exclude", ssh_runner.calls[0]["cmd"])
        self.assertIn(".worktrees/", ssh_runner.calls[0]["cmd"])
        self.assertIn("worktree add /srv/app/.worktrees/fleet-flt-42-w-core -B fleet/flt-42/w-core refs/fleet/flt-42/base", ssh_runner.calls[0]["cmd"])
        self.assertNotIn("reset --hard", ssh_runner.calls[0]["cmd"])

        # 2. Opt-in from_origin=True fetches origin on remote instead of LAN push
        origin_ssh = _RecordingSSHRunner()
        origin_local_cmds: List[str] = []
        prov_orig = provision_remote_worktree(
            node,
            self.root / "app",
            "flt-42",
            "w-orig",
            base_ref="develop",
            from_origin=True,
            ssh_runner=origin_ssh,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (origin_local_cmds.append(c) or subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")),
        )
        self.assertTrue(prov_orig["ok"])
        self.assertTrue(prov_orig["from_origin"])
        self.assertEqual(origin_local_cmds, [])
        self.assertIn("fetch origin --prune", origin_ssh.calls[0]["cmd"])
        self.assertIn("origin/develop", origin_ssh.calls[1]["cmd"])

        # 3. Fetch remote worker branch back onto Anchor refs/remotes/fleet/<id>/<worker>
        fetched = fetch_remote_worker_branch(node, self.root / "app", "flt-42", "w-core", local_runner=_fake_local)
        self.assertTrue(fetched["ok"])
        self.assertEqual(fetched["local_ref"], "refs/remotes/fleet/flt-42/w-core")
        self.assertIn(
            "fetch ssh://dev@gpu-node.example.test:2222/srv/app +refs/heads/fleet/flt-42/w-core:refs/remotes/fleet/flt-42/w-core",
            local_cmds[-1],
        )

        # 4. Safe cleanup removes worktree, deletes throwaway branch, prunes base ref, removes empty .worktrees
        cleaned = cleanup_remote_worktree(
            node, self.root / "app", "flt-42", "w-core", ssh_runner=ssh_runner, prune_base_ref=True  # type: ignore[arg-type]
        )
        self.assertTrue(cleaned["ok"])
        self.assertTrue(cleaned["pruned"])
        self.assertTrue(cleaned["branch_deleted"])
        self.assertTrue(cleaned["base_ref_pruned"])
        last_ssh = ssh_runner.calls[-1]["cmd"]
        self.assertIn("worktree remove --force /srv/app/.worktrees/fleet-flt-42-w-core", last_ssh)
        self.assertIn("worktree prune", last_ssh)
        self.assertIn("branch -D fleet/flt-42/w-core", last_ssh)
        self.assertIn("update-ref -d refs/fleet/flt-42/base", last_ssh)
        self.assertIn("rmdir /srv/app/.worktrees", last_ssh)
        self.assertNotIn("reset --hard", last_ssh)

        # 5. Tilde (~/) remote_repo expands via "$HOME" in remote shell cmds and ssh://<host>/~/... in git URLs
        self.assertEqual(_shell_path("~"), '"$HOME"')
        self.assertEqual(_shell_path("~/dev/app"), '"$HOME"/dev/app')
        self.assertEqual(_shell_path("~/my repo"), '"$HOME"/\'my repo\'')
        self.assertEqual(_shell_path("/srv/app"), "/srv/app")
        tilde_node = FleetNode(alias="deck", ssh_host="deck@steamdeck.lan", role="worker", repo_roots=("~/dev/app",))
        tilde_ssh = _RecordingSSHRunner()
        tilde_local: List[str] = []
        prov_tilde = provision_remote_worktree(
            tilde_node,
            self.root / "app",
            "flt-tilde",
            "w1",
            ssh_runner=tilde_ssh,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (tilde_local.append(c) or subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")),
        )
        self.assertTrue(prov_tilde["ok"])
        self.assertIn("ssh://deck@steamdeck.lan/~/dev/app", tilde_local[0])
        self.assertIn('git -C "$HOME"/dev/app worktree add "$HOME"/dev/app/.worktrees/fleet-flt-tilde-w1', tilde_ssh.calls[0]["cmd"])
        cln_tilde = cleanup_remote_worktree(tilde_node, self.root / "app", "flt-tilde", "w1", ssh_runner=tilde_ssh)  # type: ignore[arg-type]
        self.assertTrue(cln_tilde["ok"])
        self.assertIn('rmdir "$HOME"/dev/app/.worktrees', tilde_ssh.calls[-1]["cmd"])

    def test_end_to_end_local_git_provision_fetch_land_gate2_and_cleanup(self) -> None:
        # Simulate Anchor and remote peer repo on local disk (zero network, real git plumbing!)
        anchor = self.root / "anchor"
        peer = self.root / "peer_node"
        _init_repo(anchor)
        _git(self.root, "clone", str(anchor), str(peer))

        # Dirty checked-out main on peer MUST remain untouched during provision & cleanup!
        (peer / "peer_dirty.txt").write_text("keep me safe\n", encoding="utf-8")

        # Anchor creates an unpushed local commit (offline LAN scenario)
        (anchor / "anchor_base.py").write_text("BASE = 1\n", encoding="utf-8")
        _git(anchor, "add", "anchor_base.py")
        _git(anchor, "commit", "-m", "anchor unpushed base")

        peer_node = FleetNode(
            alias="peer-box",
            ssh_host="localhost",
            role="worker",
            repo_roots=(str(peer),),
            is_local=True,
        )
        manifest = FleetManifest(anchor="anchor", nodes=[peer_node])

        # Provision isolated worktree from Anchor HEAD via LAN push (explicit peer repo simulates remote checkout)
        prov = provision_remote_worktree(peer_node, anchor, "flt_e2e", "w-auth", remote_repo=str(peer))
        self.assertTrue(prov["ok"], f"provision failed: {prov}")
        wt_path = Path(prov["worktree_path"])
        self.assertTrue(wt_path.is_dir())
        self.assertTrue((wt_path / "anchor_base.py").is_file())
        self.assertEqual((peer / "peer_dirty.txt").read_text(encoding="utf-8"), "keep me safe\n")
        self.assertFalse((peer / "anchor_base.py").exists())

        # Worker makes a commit inside its isolated worktree
        (wt_path / "feature.py").write_text("def ok() -> bool:\n    return True\n", encoding="utf-8")
        _git(wt_path, "add", "feature.py")
        _git(wt_path, "commit", "-m", "feat: worker feature")

        # Anchor has uncommitted local WIP that MUST stay untouched during Gate 2 landing
        (anchor / "anchor_wip.txt").write_text("anchor wip\n", encoding="utf-8")

        board_db = FleetBoardDB(self.root / "board.db")
        jobs_db = FleetJobsDB(self.root / "jobs.db")
        board_db.create_fleet("E2E Land", fleet_id="flt_e2e", repo_root=str(anchor))
        board_db.upsert_member(
            "flt_e2e",
            "w-auth",
            node_alias="peer-box",
            workspace_mode="share",
            workspace_path=str(wt_path),
            branch_name=prov["branch_name"],
            state="waiting",
            local=True,
        )

        gate_cwds: List[Path] = []

        def _passing_gate(cmd: Sequence[str], cwd: Path, _t: float) -> subprocess.CompletedProcess[str]:
            gate_cwds.append(cwd)
            assert (cwd / "feature.py").is_file()
            return subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout=json.dumps({"status": "PASS"}), stderr="")

        landed = land_fleet_worker(
            board_db,
            "flt_e2e",
            "w-auth",
            anchor,
            run_certify=True,
            manifest=manifest,
            worktree_base=self.root / "wt_harvest",
            jobs_db=jobs_db,
            gate_runner=_passing_gate,
        )
        self.assertTrue(landed["ok"], f"land failed: {landed}")
        self.assertTrue(landed["gate2_passed"])
        self.assertEqual(landed["source_kind"], "local_ref")
        self.assertTrue(landed["ledger_markdown"].startswith("# Operator Ledger — LAN Fleet Harvest "))
        self.assertNotIn("Cloud Harvest", landed["ledger_markdown"])
        self.assertTrue(Path(landed["ledger_path"]).read_text(encoding="utf-8").startswith("# Operator Ledger — LAN Fleet Harvest "))
        self.assertEqual(landed["fetched_ref"], "refs/remotes/fleet/flt_e2e/w-auth")
        self.assertEqual(len(gate_cwds), 3)
        self.assertNotEqual(gate_cwds[0].resolve(), anchor.resolve())
        self.assertFalse((anchor / "feature.py").exists())
        self.assertEqual((anchor / "anchor_wip.txt").read_text(encoding="utf-8"), "anchor wip\n")
        self.assertTrue(any("git merge --no-ff -S refs/remotes/fleet/flt_e2e/w-auth" in ln for ln in landed["gpg_merge_instructions"]))

        harvests = board_db.list_harvests("flt_e2e")
        self.assertEqual(len(harvests), 1)
        self.assertEqual(harvests[0]["status"], "landed")
        self.assertEqual(harvests[0]["gate2_verdict"], "PASS")

        fleet_ledger = Path(landed["fleet_ledger_path"])
        self.assertTrue(fleet_ledger.is_file())
        ledger_txt = fleet_ledger.read_text(encoding="utf-8")
        self.assertIn("w-auth", ledger_txt)
        self.assertIn("PASS", ledger_txt)

        # Cleanup remote worktree leaves peer dirty file intact
        cleaned = cleanup_remote_worktree(peer_node, anchor, "flt_e2e", "w-auth", remote_repo=str(peer))
        self.assertTrue(cleaned["ok"])
        self.assertTrue(cleaned["branch_deleted"])
        self.assertTrue(cleaned["base_ref_pruned"])
        self.assertFalse(wt_path.exists())
        self.assertFalse((peer / ".worktrees").exists())
        self.assertEqual((peer / "peer_dirty.txt").read_text(encoding="utf-8"), "keep me safe\n")

    def test_clean_peer_exclude_multi_worker_cleanup_and_lan_ledger(self) -> None:
        anchor = self.root / "anchor_clean"
        peer = self.root / "peer_clean"
        _init_repo(anchor)
        _git(self.root, "clone", str(anchor), str(peer))
        self.assertEqual(_git(peer, "status", "--short").stdout, "")

        peer_node = FleetNode(
            alias="peer-clean",
            ssh_host="localhost",
            role="worker",
            repo_roots=(str(peer),),
            is_local=True,
        )

        # Provision two workers for the same fleet; .worktrees/ added once to .git/info/exclude & status stays clean
        p1 = provision_remote_worktree(peer_node, anchor, "flt_multi", "w1", remote_repo=str(peer))
        p2 = provision_remote_worktree(peer_node, anchor, "flt_multi", "w2", remote_repo=str(peer))
        self.assertTrue(p1["ok"], f"p1 failed: {p1}")
        self.assertTrue(p2["ok"], f"p2 failed: {p2}")

        exclude_file = peer / ".git" / "info" / "exclude"
        exclude_lines = exclude_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(exclude_lines.count(".worktrees/"), 1)
        self.assertEqual(_git(peer, "status", "--short").stdout, "")

        def _ref_exists(ref: str) -> bool:
            proc = subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=peer, capture_output=True, text=True, check=False)
            return proc.returncode == 0

        self.assertTrue(_ref_exists("refs/heads/fleet/flt_multi/w1"))
        self.assertTrue(_ref_exists("refs/heads/fleet/flt_multi/w2"))
        self.assertTrue(_ref_exists("refs/fleet/flt_multi/base"))

        # Cleanup w1 while w2 still exists: deletes w1 branch, preserves shared base ref & .worktrees/
        c1 = cleanup_remote_worktree(peer_node, anchor, "flt_multi", "w1", remote_repo=str(peer))
        self.assertTrue(c1["ok"], f"c1 failed: {c1}")
        self.assertTrue(c1["pruned"])
        self.assertTrue(c1["branch_deleted"])
        self.assertFalse(c1["base_ref_pruned"])
        self.assertFalse(Path(p1["worktree_path"]).exists())
        self.assertTrue(Path(p2["worktree_path"]).exists())
        self.assertFalse(_ref_exists("refs/heads/fleet/flt_multi/w1"))
        self.assertTrue(_ref_exists("refs/heads/fleet/flt_multi/w2"))
        self.assertTrue(_ref_exists("refs/fleet/flt_multi/base"))
        self.assertTrue((peer / ".worktrees").is_dir())
        self.assertEqual(_git(peer, "status", "--short").stdout, "")

        # Cleanup w2 (last worker): deletes w2 branch, prunes base ref, removes empty .worktrees/, stays 0 dirty
        c2 = cleanup_remote_worktree(peer_node, anchor, "flt_multi", "w2", remote_repo=str(peer))
        self.assertTrue(c2["ok"], f"c2 failed: {c2}")
        self.assertTrue(c2["pruned"])
        self.assertTrue(c2["branch_deleted"])
        self.assertTrue(c2["base_ref_pruned"])
        self.assertFalse(Path(p2["worktree_path"]).exists())
        self.assertFalse((peer / ".worktrees").exists())
        self.assertFalse(_ref_exists("refs/heads/fleet/flt_multi/w2"))
        self.assertFalse(_ref_exists("refs/fleet/flt_multi/base"))
        self.assertEqual(_git(peer, "status", "--short").stdout, "")

        # delete_branch=False preserves the throwaway branch when requested
        p3 = provision_remote_worktree(peer_node, anchor, "flt_keepbr", "w3", remote_repo=str(peer))
        self.assertTrue(p3["ok"])
        c3 = cleanup_remote_worktree(peer_node, anchor, "flt_keepbr", "w3", delete_branch=False, remote_repo=str(peer))
        self.assertTrue(c3["ok"])
        self.assertFalse(c3["branch_deleted"])
        self.assertTrue(c3["base_ref_pruned"])
        self.assertTrue(_ref_exists("refs/heads/fleet/flt_keepbr/w3"))
        self.assertEqual(_git(peer, "status", "--short").stdout, "")

        # Direct render_harvest_operator_ledger title check for LAN vs Cloud
        base_rep = {
            "target": "refs/remotes/fleet/flt_multi/w1",
            "generated_at": "2026-12-26T00:00:00Z",
            "source_display": "refs/remotes/fleet/flt_multi/w1",
            "source_kind": "local_ref",
            "gate2_passed": True,
            "worktree_path": "/tmp/wt",
            "gates": [],
            "gpg_merge_instructions": [],
        }
        self.assertIn("# Operator Ledger — LAN Fleet Harvest `refs/remotes/fleet/flt_multi/w1`", render_harvest_operator_ledger(base_rep))
        cloud_rep = {**base_rep, "target": "#99", "source_kind": "pr", "source_display": "PR #99"}
        self.assertIn("# Operator Ledger — Cloud Harvest `#99`", render_harvest_operator_ledger(cloud_rep))

    def test_land_fleet_worker_ring4_tarball_and_gate2_failure(self) -> None:
        anchor = self.root / "anchor_cloud"
        _init_repo(anchor)
        tb = self.root / "cloud_out.tar.gz"
        src = self.root / "cloud_mod.py"
        src.write_text("CLOUD = 4\n", encoding="utf-8")
        with tarfile.open(tb, "w:gz") as tf:
            tf.add(src, arcname="cloud_mod.py")

        board_db = FleetBoardDB(self.root / "board_cloud.db")
        jobs_db = FleetJobsDB(self.root / "jobs_cloud.db")
        board_db.create_fleet("Cloud Land", fleet_id="flt_c4", repo_root=str(anchor))
        board_db.upsert_member("flt_c4", "cloud-w1", node_alias="cloud:gemini-api", transport="cloud_4b", state="waiting")

        # Failing Gate 2 records FAIL verdict + surfaces alert in board snapshot
        res = land_fleet_worker(
            board_db,
            "flt_c4",
            "cloud-w1",
            anchor,
            tarball=tb,
            worktree_base=self.root / "wt_c4",
            jobs_db=jobs_db,
            gate_runner=lambda cmd, _cwd, _t: subprocess.CompletedProcess(
                args=list(cmd),
                returncode=1 if "aff" in " ".join(cmd) else 0,
                stdout="{}",
                stderr="aff defect",
            ),
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["gate2_passed"])
        self.assertEqual(res["harvest_record"]["status"], "failed")
        self.assertEqual(res["harvest_record"]["gate2_verdict"], "FAIL")

        snap = board_db.build_board_snapshot("flt_c4")
        self.assertTrue(any(a["kind"] == "harvest_fail" for a in snap["alerts"]))

        # CLI `agyis fleet land` error handling for missing worker
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main([
                "fleet", "land", "no-such-worker", "--fleet", "flt_c4",
                "--workspace", str(anchor), "--db", str(board_db.db_path), "--json",
            ])
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(buf.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
