# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for cross-repo worktree isolation and root-commit guard."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.integration
from typing import Any, Callable, Dict, List, Optional

from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.sync_git import (
    _derive_sibling_repo_path,
    _is_local_git_repo,
    _read_local_root_commits,
    _repo_basename,
    _resolve_target_repo_root,
    cleanup_remote_worktree,
    fetch_remote_worker_branch,
    provision_remote_worktree,
    sync_node_git,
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


def _init_repo(repo: Path, filename: str, content: str, msg: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    (repo / filename).write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", msg)
    return _git(repo, "rev-list", "--max-parents=0", "HEAD").stdout.strip()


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


class TestSyncGitRepoIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolve_target_repo_root_precedence_and_sibling_derivation(self) -> None:
        anchor = self.root / "immortal"
        local_node = FleetNode(
            alias="workstation",
            ssh_host="localhost",
            role="anchor",
            repo_roots=("/home/dev/Dev/agyis-harness",),
            is_local=True,
        )
        # Explicit remote_repo always wins
        self.assertEqual(
            _resolve_target_repo_root(local_node, anchor, "/explicit/path"),
            "/explicit/path",
        )
        # Local node ALWAYS returns str(anchor_repo.resolve()), never repo_roots[0]
        self.assertEqual(
            _resolve_target_repo_root(local_node, anchor, None),
            str(anchor.resolve()),
        )

        # Remote node selects matching basename from repo_roots
        remote_multi = FleetNode(
            alias="laptop",
            ssh_host="dev@laptop.lan",
            role="worker",
            repo_roots=("~/Dev/agyis-harness", "~/Work/immortal/"),
            is_local=False,
        )
        self.assertEqual(
            _resolve_target_repo_root(remote_multi, anchor, None),
            "~/Work/immortal/",
        )

        # Remote node derives sibling <parent_of_first_repo_root>/<anchor_name>, preserving ~/
        remote_tilde = FleetNode(
            alias="deck",
            ssh_host="deck@steamdeck.lan",
            role="worker",
            repo_roots=("~/Dev/agyis-harness",),
            is_local=False,
        )
        self.assertEqual(_resolve_target_repo_root(remote_tilde, anchor, None), "~/Dev/immortal")

        remote_tilde_top = FleetNode(
            alias="deck2",
            ssh_host="deck@steamdeck.lan",
            role="worker",
            repo_roots=("~/agyis-harness",),
            is_local=False,
        )
        self.assertEqual(_resolve_target_repo_root(remote_tilde_top, anchor, None), "~/immortal")

        remote_abs = FleetNode(
            alias="gpu",
            ssh_host="dev@gpu.lan",
            role="compute",
            repo_roots=("/srv/repos/agyis-harness/",),
            is_local=False,
        )
        self.assertEqual(_resolve_target_repo_root(remote_abs, anchor, None), "/srv/repos/immortal")

        remote_empty = FleetNode(
            alias="bare",
            ssh_host="dev@bare.lan",
            role="worker",
            repo_roots=(),
            is_local=False,
        )
        self.assertEqual(_resolve_target_repo_root(remote_empty, anchor, None), str(anchor.resolve()))

    def test_repo_path_and_git_probe_boundaries(self) -> None:
        self.assertEqual(_repo_basename("~"), "")
        self.assertEqual(_repo_basename(""), "")
        self.assertEqual(_repo_basename("/"), "")
        self.assertEqual(_repo_basename("~/Dev/immortal/"), "immortal")

        self.assertEqual(_derive_sibling_repo_path("", "immortal"), "immortal")
        self.assertEqual(_derive_sibling_repo_path("/", "immortal"), "immortal")
        self.assertEqual(_derive_sibling_repo_path("~", "immortal"), "~/immortal")
        self.assertEqual(_derive_sibling_repo_path("/app", "immortal"), "/immortal")

        missing = self.root / "does_not_exist"
        self.assertIs(_is_local_git_repo(missing), False)
        self.assertEqual(_read_local_root_commits(missing, timeout=5), [])

        head_only = self.root / "head_only"
        head_only.mkdir()
        (head_only / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.assertIs(_is_local_git_repo(head_only), False)

        objects_only = self.root / "objects_only"
        (objects_only / "objects").mkdir(parents=True)
        self.assertIs(_is_local_git_repo(objects_only), False)

        bare_like = self.root / "bare_like"
        (bare_like / "objects").mkdir(parents=True)
        (bare_like / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.assertIs(_is_local_git_repo(bare_like), True)

    def test_local_node_with_unrelated_repo_root_provisions_in_anchor_leaving_other_untouched(self) -> None:
        unrelated = self.root / "agyis-harness"
        anchor = self.root / "immortal"
        _init_repo(unrelated, "harness.py", "HARNESS = True\n", "init harness")
        _init_repo(anchor, "immortal.py", "IMMORTAL = True\n", "init immortal")

        unrelated_refs_before = _git(unrelated, "for-each-ref").stdout

        local_node = FleetNode(
            alias="workstation",
            ssh_host="localhost",
            role="anchor",
            repo_roots=(str(unrelated),),
            is_local=True,
        )

        prov = provision_remote_worktree(local_node, anchor, "flt_iso", "w1")
        self.assertTrue(prov["ok"], f"provision failed: {prov}")
        self.assertEqual(prov["remote_repo"], str(anchor.resolve()))
        wt_path = Path(prov["worktree_path"])
        self.assertTrue(wt_path.is_dir())
        self.assertEqual(wt_path.parent.parent.resolve(), anchor.resolve())
        self.assertTrue((wt_path / "immortal.py").is_file())
        self.assertFalse((wt_path / "harness.py").exists())

        # Unrelated repo_roots[0] must be 100% untouched
        self.assertFalse((unrelated / ".worktrees").exists())
        self.assertEqual(_git(unrelated, "for-each-ref").stdout, unrelated_refs_before)
        self.assertEqual(_git(unrelated, "status", "--short").stdout, "")

        # Commit in worktree, fetch back to anchor, and cleanup — unrelated stays untouched throughout
        (wt_path / "change.py").write_text("X = 1\n", encoding="utf-8")
        _git(wt_path, "add", "change.py")
        _git(wt_path, "commit", "-m", "feat: isolated change")

        fetched = fetch_remote_worker_branch(local_node, anchor, "flt_iso", "w1")
        self.assertTrue(fetched["ok"], f"fetch failed: {fetched}")
        self.assertEqual(fetched["source_url"], str(anchor.resolve()))
        self.assertEqual(_git(unrelated, "for-each-ref").stdout, unrelated_refs_before)

        cleaned = cleanup_remote_worktree(local_node, anchor, "flt_iso", "w1")
        self.assertTrue(cleaned["ok"], f"cleanup failed: {cleaned}")
        self.assertEqual(cleaned["remote_repo"], str(anchor.resolve()))
        self.assertFalse(wt_path.exists())
        self.assertEqual(_git(unrelated, "for-each-ref").stdout, unrelated_refs_before)

    def test_remote_node_basename_match_and_sibling_derivation_across_sync_ops(self) -> None:
        anchor = self.root / "immortal"
        anchor_root_sha = _init_repo(anchor, "immortal.py", "IMMORTAL = 1\n", "init immortal")

        def _matching_ssh(_t: str, cmd: str) -> subprocess.CompletedProcess[str]:
            if "rev-list --max-parents=0 HEAD" in cmd:
                return subprocess.CompletedProcess(args=[], returncode=0, stdout=f"{anchor_root_sha}\n", stderr="")
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        # 1. Matching basename in repo_roots
        node_match = FleetNode(
            alias="laptop",
            ssh_host="dev@laptop.lan",
            role="worker",
            repo_roots=("~/Dev/agyis-harness", "~/Work/immortal"),
            is_local=False,
        )
        ssh_m = _RecordingSSHRunner(_matching_ssh)
        local_m: List[str] = []
        prov_m = provision_remote_worktree(
            node_match,
            anchor,
            "flt_m",
            "w1",
            ssh_runner=ssh_m,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (local_m.append(c) or subprocess.CompletedProcess([], 0, "", "")),
        )
        self.assertTrue(prov_m["ok"], prov_m)
        self.assertEqual(prov_m["remote_repo"], "~/Work/immortal")
        self.assertIn("ssh://dev@laptop.lan/~/Work/immortal", local_m[0])
        self.assertIn('"$HOME"/Work/immortal/.worktrees/fleet-flt_m-w1', ssh_m.calls[-1]["cmd"])

        # 2. Sibling derivation when no basename matches
        node_sib = FleetNode(
            alias="deck",
            ssh_host="deck@steamdeck.lan",
            role="worker",
            repo_roots=("~/Dev/agyis-harness",),
            is_local=False,
        )
        ssh_s = _RecordingSSHRunner(_matching_ssh)
        local_s: List[str] = []
        prov_s = provision_remote_worktree(
            node_sib,
            anchor,
            "flt_s",
            "w2",
            ssh_runner=ssh_s,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (local_s.append(c) or subprocess.CompletedProcess([], 0, "", "")),
        )
        self.assertTrue(prov_s["ok"], prov_s)
        self.assertEqual(prov_s["remote_repo"], "~/Dev/immortal")
        self.assertIn("ssh://deck@steamdeck.lan/~/Dev/immortal", local_s[0])
        self.assertIn('"$HOME"/Dev/immortal/.worktrees/fleet-flt_s-w2', ssh_s.calls[-1]["cmd"])

        fetch_s = fetch_remote_worker_branch(
            node_sib,
            anchor,
            "flt_s",
            "w2",
            local_runner=lambda c, _t: (local_s.append(c) or subprocess.CompletedProcess([], 0, "", "")),
        )
        self.assertTrue(fetch_s["ok"], fetch_s)
        self.assertEqual(fetch_s["source_url"], "ssh://deck@steamdeck.lan/~/Dev/immortal")

        clean_s = cleanup_remote_worktree(node_sib, anchor, "flt_s", "w2", ssh_runner=ssh_s)  # type: ignore[arg-type]
        self.assertTrue(clean_s["ok"], clean_s)
        self.assertEqual(clean_s["remote_repo"], "~/Dev/immortal")
        self.assertIn('rmdir "$HOME"/Dev/immortal/.worktrees', ssh_s.calls[-1]["cmd"])

        manifest = FleetManifest(anchor="local", nodes=[node_sib])
        sync_dry = sync_node_git("deck", manifest=manifest, anchor_repo=anchor, worktree="w2", dry_run=True)
        self.assertTrue(sync_dry["ok"], sync_dry)
        self.assertEqual(sync_dry["repo_root"], "~/Dev/immortal")
        self.assertEqual(sync_dry["worktree_path"], "~/Dev/immortal/.worktrees/w2")

    def test_cross_repo_identity_guard_fails_closed_for_explicit_unrelated_local_repo(self) -> None:
        anchor = self.root / "immortal"
        unrelated = self.root / "agyis-harness"
        _init_repo(anchor, "immortal.py", "A = 1\n", "init immortal")
        _init_repo(unrelated, "harness.py", "B = 2\n", "init harness")

        unrelated_refs_before = _git(unrelated, "for-each-ref").stdout
        exclude_path = unrelated / ".git" / "info" / "exclude"
        exclude_before = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""

        local_node = FleetNode(alias="local", ssh_host="localhost", role="anchor", is_local=True)

        # LAN push path fails closed
        res = provision_remote_worktree(local_node, anchor, "flt_bad", "w1", remote_repo=str(unrelated))
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], "repo_guard")
        self.assertIn("Cross-repo", res["error"])
        self.assertEqual(_git(unrelated, "for-each-ref").stdout, unrelated_refs_before)
        self.assertFalse((unrelated / ".worktrees").exists())
        exclude_after = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
        self.assertEqual(exclude_after, exclude_before)

        # from_origin=True path also fails closed before fetching
        res_orig = provision_remote_worktree(
            local_node, anchor, "flt_bad2", "w2", from_origin=True, remote_repo=str(unrelated)
        )
        self.assertFalse(res_orig["ok"])
        self.assertEqual(res_orig["stage"], "repo_guard")
        self.assertIn("Cross-repo", res_orig["error"])
        self.assertEqual(_git(unrelated, "for-each-ref").stdout, unrelated_refs_before)
        self.assertFalse((unrelated / ".worktrees").exists())

    def test_cross_repo_identity_guard_fails_closed_over_remote_ssh_without_pushing(self) -> None:
        anchor = self.root / "immortal"
        unrelated = self.root / "agyis-harness"
        anchor_sha = _init_repo(anchor, "immortal.py", "A = 1\n", "init immortal")
        unrelated_sha = _init_repo(unrelated, "harness.py", "B = 2\n", "init harness")
        self.assertNotEqual(anchor_sha, unrelated_sha)

        remote_node = FleetNode(
            alias="laptop",
            ssh_host="dev@laptop.lan",
            role="worker",
            repo_roots=("~/Dev/agyis-harness",),
            is_local=False,
        )

        # 1. Remote returns unrelated root SHA -> fail closed before git push
        push_calls: List[str] = []
        ssh_bad = _RecordingSSHRunner(
            lambda _t, cmd: subprocess.CompletedProcess(
                [], 0, stdout=f"{unrelated_sha}\n" if "rev-list" in cmd else "", stderr=""
            )
        )
        res_bad = provision_remote_worktree(
            remote_node,
            anchor,
            "flt_ssh_bad",
            "w1",
            remote_repo="~/Dev/agyis-harness",
            ssh_runner=ssh_bad,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (push_calls.append(c) or subprocess.CompletedProcess([], 0, "", "")),
        )
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["stage"], "repo_guard")
        self.assertIn("Cross-repo", res_bad["error"])
        self.assertEqual(push_calls, [])
        self.assertEqual(len(ssh_bad.calls), 1)

        # 2. Mocked ssh_runner returning empty stub skips gracefully without breaking unit mocks
        stub_pushes: List[str] = []
        ssh_stub = _RecordingSSHRunner()
        res_stub = provision_remote_worktree(
            remote_node,
            anchor,
            "flt_ssh_stub",
            "w1",
            ssh_runner=ssh_stub,  # type: ignore[arg-type]
            local_runner=lambda c, _t: (stub_pushes.append(c) or subprocess.CompletedProcess([], 0, "", "")),
        )
        self.assertTrue(res_stub["ok"], res_stub)
        self.assertEqual(len(stub_pushes), 1)


if __name__ == "__main__":
    unittest.main()
