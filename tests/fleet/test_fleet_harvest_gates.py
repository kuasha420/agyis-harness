# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic Flight 051 tests for diff-aware Gate 2 AFF, path normalization, HEAD-relative safety, and failure summaries."""

from __future__ import annotations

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
from typing import Sequence, Tuple

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.harvest import (
    _resolve_base_refs,
    compute_harvest_changed_files,
    evaluate_aff_gate_diff_aware,
    harvest_cloud_artifact,
    land_fleet_worker,
)
from harness.fleet.harvest_gates import normalize_repo_rel_path
from harness.fleet.jobs_db import FleetJobsDB
from harness.runtime.aff import audit_architectural_fitness
from harness.runtime.aff_models import MAX_FUNCTION_LINES
from harness.runtime.aff_test_fitness import audit_test_fitness


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Harvest Test Bot",
        "GIT_AUTHOR_EMAIL": "harvest-bot@example.test",
        "GIT_COMMITTER_NAME": "Harvest Test Bot",
        "GIT_COMMITTER_EMAIL": "harvest-bot@example.test",
    }
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )


def _make_tarball(dest: Path, entries: Sequence[Tuple[str, bytes, int]]) -> Path:
    with tarfile.open(dest, "w:gz") as tf:
        for name, data, perm in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = perm
            tf.addfile(info, io.BytesIO(data))
    return dest


def _ok_gate(cmd: Sequence[str], _cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=list(cmd),
        returncode=0,
        stdout=json.dumps({"status": "PASS", "verdict": "VICTORY CONFIRMED", "score": 100.0}),
        stderr="",
    )


def _make_long_py_func(func_name: str, body_lines: int = MAX_FUNCTION_LINES + 12) -> str:
    body = "\n".join(f"    total += {i}" for i in range(body_lines))
    return f"def {func_name}() -> int:\n    total = 0\n{body}\n    return total\n"


def _real_aff_gate_runner(cmd: Sequence[str], cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
    """Run real in-process AFF + test_fitness engine (zero subprocess startup overhead)."""
    if "aff" in cmd:
        report = audit_architectural_fitness(workspace_root=cwd, strict_no_baseline=True)
        test_fitness = audit_test_fitness(workspace_root=cwd)
        payload = report.to_dict()
        payload["test_fitness"] = test_fitness
        has_bad = any(
            d.severity in ("CRITICAL", "MAJOR")
            for d in (report.boundary_defects + report.cycle_defects + report.smell_defects)
        )
        tests_failed = int(test_fitness.get("hard_rejections_count", 0)) > 0
        rc = 1 if (report.status == "FAIL" or has_bad or tests_failed) else 0
        return subprocess.CompletedProcess(args=list(cmd), returncode=rc, stdout=json.dumps(payload), stderr="")
    return _ok_gate(cmd, cwd, _timeout)


class TestDiffAwareAffHarvest(unittest.TestCase):
    """Hermetic Flight 051 regression tests for diff-aware Gate 2 AFF and concise failure summaries."""

    _tmpl_tmp: tempfile.TemporaryDirectory[str]
    _rust_repo: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpl_tmp = tempfile.TemporaryDirectory()
        cls._rust_repo = Path(cls._tmpl_tmp.name) / "rust_immortal"
        cls._rust_repo.mkdir(parents=True)
        _git(cls._rust_repo, "init", "-b", "main")
        (cls._rust_repo / "Cargo.toml").write_text('[package]\nname = "immortal"\nversion = "0.1.0"\n', encoding="utf-8")
        (cls._rust_repo / "src").mkdir()
        (cls._rust_repo / "src" / "lib.rs").write_text("pub fn answer() -> u32 { 42 }\n", encoding="utf-8")
        (cls._rust_repo / "scripts").mkdir()
        (cls._rust_repo / "scripts" / "legacy.py").write_text(_make_long_py_func("legacy_scaffold"), encoding="utf-8")
        _git(cls._rust_repo, "add", "Cargo.toml", "src/lib.rs", "scripts/legacy.py")
        _git(cls._rust_repo, "commit", "-m", "initial rust repo with untouched legacy python debt")

        # Second commit on main so Anchor HEAD~1 resolves deterministically
        (cls._rust_repo / "README.md").write_text("# immortal\n", encoding="utf-8")
        _git(cls._rust_repo, "add", "README.md")
        _git(cls._rust_repo, "commit", "-m", "docs: add readme")

        # Clean Rust worker branch (never touches scripts/legacy.py)
        _git(cls._rust_repo, "checkout", "-b", "cloud/rust-clean")
        (cls._rust_repo / "src" / "engine.rs").write_text("pub fn tick(x: u32) -> u32 { x + 1 }\n", encoding="utf-8")
        _git(cls._rust_repo, "add", "src/engine.rs")
        _git(cls._rust_repo, "commit", "-m", "feat(engine): add clean rust tick")
        clean_sha = _git(cls._rust_repo, "rev-parse", "HEAD").stdout.strip()
        _git(cls._rust_repo, "update-ref", "refs/remotes/fleet/flt_rust/w-clean", clean_sha)
        _git(cls._rust_repo, "checkout", "main")

        # Worker branch that touches scripts/legacy.py (must fail strict AFF!)
        _git(cls._rust_repo, "checkout", "-b", "cloud/rust-touch-legacy")
        (cls._rust_repo / "scripts" / "legacy.py").write_text(
            _make_long_py_func("legacy_scaffold") + "# touched by worker\n",
            encoding="utf-8",
        )
        _git(cls._rust_repo, "add", "scripts/legacy.py")
        _git(cls._rust_repo, "commit", "-m", "chore: touch legacy script")
        bad_sha = _git(cls._rust_repo, "rev-parse", "HEAD").stdout.strip()
        _git(cls._rust_repo, "update-ref", "refs/remotes/fleet/flt_rust/w-bad", bad_sha)
        _git(cls._rust_repo, "checkout", "main")

        # 2-commit worker branch: commit 1 introduces scripts/bad_c1.py, commit 2 adds clean src/ok_c2.rs
        _git(cls._rust_repo, "checkout", "-b", "cloud/worker-2c")
        (cls._rust_repo / "scripts" / "bad_c1.py").write_text(_make_long_py_func("bad_c1_fn"), encoding="utf-8")
        _git(cls._rust_repo, "add", "scripts/bad_c1.py")
        _git(cls._rust_repo, "commit", "-m", "feat: commit 1 with bad python")
        (cls._rust_repo / "src" / "ok_c2.rs").write_text("pub fn ok_c2() -> u32 { 7 }\n", encoding="utf-8")
        _git(cls._rust_repo, "add", "src/ok_c2.rs")
        _git(cls._rust_repo, "commit", "-m", "feat: commit 2 clean rust")
        _git(cls._rust_repo, "checkout", "main")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpl_tmp.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = FleetJobsDB(self.root / "jobs.db")
        self.wt_base = self.root / "wt_pool"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_diff_aware_aff_passes_clean_rust_worker_over_untouched_legacy_debt(self) -> None:
        # 1. Branch harvest on Rust repo with pre-existing scripts/legacy.py AFF defect
        ledger_br = self.root / "ledger_clean.md"
        rep = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="main",
            ledger_out=ledger_br,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep["ok"], f"Clean Rust diff should pass diff-aware AFF: {rep}")
        self.assertTrue(rep["gate2_passed"])
        self.assertEqual(rep["gate2_verdict"], "PASS")
        self.assertEqual(rep["failure_summary"], "")
        aff_gate = next(g for g in rep["gates"] if g["gate"] == "audit_aff")
        self.assertTrue(aff_gate["passed"])
        self.assertEqual(aff_gate["status"], "pass_diff_clean")
        self.assertEqual(aff_gate["preexisting_defects_count"], 1)
        self.assertEqual(aff_gate["introduced_defects_count"], 0)
        self.assertEqual(aff_gate["preexisting_defects"][0]["file"], "scripts/legacy.py")
        self.assertEqual(aff_gate["preexisting_defects"][0]["kind"], "FUNCTION_COMPLEXITY")
        self.assertIn(
            "diff-clean (1 pre-existing repo defect(s) in untouched base files: scripts/legacy.py:1)",
            aff_gate["note"],
        )
        md = ledger_br.read_text(encoding="utf-8")
        self.assertIn("| `audit_aff` | `PASS_DIFF_CLEAN` |", md)
        self.assertIn("## Pre-Existing Repo AFF Debt (Untouched Base Files)", md)
        self.assertIn("`scripts/legacy.py:1` `FUNCTION_COMPLEXITY`", md)
        self.assertNotIn("Gate 2 Summary", md)
        self.assertNotIn("**HOLD**", md)

        # 2. Tarball and patch harvests adding clean Rust code also pass as pass_diff_clean
        clean_tb = _make_tarball(self.root / "clean_rust.tar.gz", [("src/metrics.rs", b"pub fn ok() -> bool { true }\n", 0o644)])
        rep_tb = harvest_cloud_artifact(
            "tb_rust_clean",
            workspace_root=self._rust_repo,
            tarball=clean_tb,
            ledger_out=self.root / "ledger_tb.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep_tb["ok"])
        tb_aff = next(g for g in rep_tb["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(tb_aff["status"], "pass_diff_clean")

        clean_patch = self.root / "clean_rust.patch"
        clean_patch.write_text(
            "diff --git a/src/net.rs b/src/net.rs\nnew file mode 100644\n"
            "--- /dev/null\n+++ b/src/net.rs\n@@ -0,0 +1 @@\n+pub fn port() -> u16 { 8080 }\n",
            encoding="utf-8",
        )
        rep_patch = harvest_cloud_artifact(
            "patch_rust_clean",
            workspace_root=self._rust_repo,
            tarball=clean_patch,
            ledger_out=self.root / "ledger_patch.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(rep_patch["ok"])
        patch_aff = next(g for g in rep_patch["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(patch_aff["status"], "pass_diff_clean")

        # 3. LAN land_fleet_worker on clean Rust worker branch also passes with pass_diff_clean
        board_db = FleetBoardDB(self.root / "board.db")
        board_db.create_fleet("Rust Flight 051", fleet_id="flt_rust", repo_root=str(self._rust_repo))
        board_db.upsert_member("flt_rust", "w-clean", node_alias="local", branch_name="fleet/flt_rust/w-clean", state="waiting", local=True)
        landed = land_fleet_worker(
            board_db,
            "flt_rust",
            "w-clean",
            self._rust_repo,
            base_branch="main",
            skip_fetch=True,
            ledger_out=self.root / "ledger_land_clean.md",
            worktree_base=self.wt_base,
            jobs_db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertTrue(landed["ok"])
        self.assertTrue(landed["gate2_passed"])
        self.assertEqual(landed["failure_summary"], "")

    def test_diff_aware_aff_blocks_introduced_or_touched_defects_with_failure_summary(self) -> None:
        # 1. Worker touching pre-existing scripts/legacy.py via land_fleet_worker (-> harvest_cloud_artifact) MUST fail Gate 2
        ledger_touch = self.root / "ledger_touch.md"
        board_db = FleetBoardDB(self.root / "board_fail.db")
        board_db.create_fleet("Rust Fail", fleet_id="flt_rust", repo_root=str(self._rust_repo))
        board_db.upsert_member("flt_rust", "w-bad", node_alias="local", branch_name="fleet/flt_rust/w-bad", state="waiting", local=True)
        rep_touch = land_fleet_worker(
            board_db,
            "flt_rust",
            "w-bad",
            self._rust_repo,
            base_branch="main",
            skip_fetch=True,
            ledger_out=ledger_touch,
            worktree_base=self.wt_base,
            jobs_db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_touch["ok"])
        self.assertFalse(rep_touch["gate2_passed"])
        self.assertEqual(rep_touch["gate2_verdict"], "FAIL")
        self.assertEqual(rep_touch["failure_summary"], "audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY")
        self.assertIn("audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY", rep_touch["error"])
        touch_aff = next(g for g in rep_touch["gates"] if g["gate"] == "audit_aff")
        self.assertFalse(touch_aff["passed"])
        self.assertEqual(touch_aff["introduced_defects_count"], 1)
        touch_md = ledger_touch.read_text(encoding="utf-8")
        self.assertIn("- **Gate 2 Summary**: audit_aff: scripts/legacy.py:1 FUNCTION_COMPLEXITY", touch_md)
        self.assertIn("| `audit_aff` | `FAIL` | `1` | scripts/legacy.py:1 FUNCTION_COMPLEXITY |", touch_md)
        self.assertIn("**HOLD**", touch_md)

        # 2. Worker tarball introducing a brand-new defect preserves preexisting count AND blocks on new defect
        bad_tb = _make_tarball(
            self.root / "bad_new.tar.gz",
            [("scripts/new_bloat.py", _make_long_py_func("too_big").encode("utf-8"), 0o644)],
        )
        rep_new = harvest_cloud_artifact(
            "tb_new_bloat",
            workspace_root=self._rust_repo,
            tarball=bad_tb,
            ledger_out=self.root / "ledger_new_bloat.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_new["ok"])
        self.assertEqual(rep_new["failure_summary"], "audit_aff: scripts/new_bloat.py:1 FUNCTION_COMPLEXITY")
        new_aff = next(g for g in rep_new["gates"] if g["gate"] == "audit_aff")
        self.assertEqual(new_aff["introduced_defects_count"], 1)
        self.assertEqual(new_aff["preexisting_defects_count"], 1)

        # 3. HEAD-relative base_branch ('@', 'HEAD~1') resolves in Anchor workspace (cannot bypass 2-commit worker defect!)
        for rel_base in ("@", "HEAD~1"):
            rep_rel = harvest_cloud_artifact(
                "cloud/worker-2c",
                workspace_root=self._rust_repo,
                base_branch=rel_base,
                ledger_out=self.root / f"ledger_rel_{rel_base.replace('~', '_')}.md",
                worktree_base=self.wt_base,
                db=self.db,
                gate_runner=_real_aff_gate_runner,
            )
            self.assertFalse(rep_rel["ok"], f"base_branch={rel_base!r} must NOT allow bad_c1.py to bypass Gate 2")
            self.assertEqual(rep_rel["failure_summary"], "audit_aff: scripts/bad_c1.py:1 FUNCTION_COMPLEXITY")

        # 4. Direct defect partitioning for cycle_defects, boundary_defects, double-slash wt_dir prefix, and test_fitness
        fake_wt = self.root / "fake_wt"
        fake_wt.mkdir()
        self.assertEqual(normalize_repo_rel_path(f"{fake_wt}//harness/foo.py", fake_wt), "harness/foo.py")
        self.assertEqual(normalize_repo_rel_path(f"{fake_wt}///harness//sub//foo.py", fake_wt), "harness/sub/foo.py")

        double_slash_row = {
            "gate": "audit_aff", "passed": False, "returncode": 1,
            "summary": {
                "boundary_defects": [],
                "cycle_defects": [],
                "smell_defects": [{"file": f"{fake_wt}//harness/foo.py", "line_number": 42, "smell_type": "FUNCTION_COMPLEXITY", "severity": "MAJOR"}],
                "test_fitness": {"hard_rejections_count": 0, "hard_rejections": []},
            },
        }
        res_ds = evaluate_aff_gate_diff_aware(double_slash_row, fake_wt, frozenset({"harness/foo.py"}))
        self.assertFalse(res_ds["passed"])
        self.assertEqual(res_ds["error"], "harness/foo.py:42 FUNCTION_COMPLEXITY")

        cycle_row = {
            "gate": "audit_aff", "passed": False, "returncode": 1,
            "summary": {
                "boundary_defects": [],
                "cycle_defects": [{"cycle_path": ["pkg.alpha", "pkg.beta", "pkg.alpha"], "severity": "CRITICAL"}],
                "smell_defects": [],
                "test_fitness": {"hard_rejections_count": 0, "hard_rejections": []},
            },
        }
        res_cyc_hit = evaluate_aff_gate_diff_aware(dict(cycle_row), fake_wt, frozenset({"pkg/beta.py"}))
        self.assertFalse(res_cyc_hit["passed"])
        self.assertEqual(res_cyc_hit["error"], "pkg/beta.py:1 DEPENDENCY_CYCLE")
        res_cyc_clean = evaluate_aff_gate_diff_aware(dict(cycle_row), fake_wt, frozenset({"src/lib.rs"}))
        self.assertTrue(res_cyc_clean["passed"])
        self.assertEqual(res_cyc_clean["status"], "pass_diff_clean")

        tf_row = {
            "gate": "audit_aff", "passed": False, "returncode": 1,
            "summary": {
                "boundary_defects": [{"source_file": "harness/base.py", "line_number": 9, "rule_name": "LAYER_DIRECTION", "severity": "CRITICAL"}],
                "cycle_defects": [],
                "smell_defects": [],
                "test_fitness": {
                    "hard_rejections_count": 1,
                    "hard_rejections": [{"file": str(fake_wt / "tests" / "test_worker.py"), "line_number": 14, "rule_id": "SM001", "severity": "hard_rejection"}],
                },
            },
        }
        res_tf_hit = evaluate_aff_gate_diff_aware(dict(tf_row), fake_wt, frozenset({"tests/test_worker.py"}))
        self.assertFalse(res_tf_hit["passed"])
        self.assertEqual(res_tf_hit["error"], "tests/test_worker.py:14 SM001")
        self.assertEqual(res_tf_hit["preexisting_defects_count"], 1)
        res_tf_clean = evaluate_aff_gate_diff_aware(dict(tf_row), fake_wt, frozenset({"src/lib.rs"}))
        self.assertTrue(res_tf_clean["passed"])
        self.assertEqual(res_tf_clean["preexisting_defects_count"], 2)

    def test_diff_aware_aff_fails_closed_on_unparseable_crash_or_unknown_diff(self) -> None:
        # 1. Unparseable traceback / crash stdout from audit_aff -> FAIL CLOSED
        ledger_crash = self.root / "ledger_crash.md"
        rep_crash = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="main",
            ledger_out=ledger_crash,
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=lambda cmd, cwd, t: (
                subprocess.CompletedProcess(
                    args=list(cmd), returncode=2, stdout="Traceback (most recent call last):\nRuntimeError: aff crashed", stderr="boom",
                )
                if "aff" in cmd
                else _ok_gate(cmd, cwd, t)
            ),
        )
        self.assertFalse(rep_crash["ok"])
        self.assertFalse(rep_crash["gate2_passed"])
        self.assertEqual(rep_crash["gate2_verdict"], "FAIL")
        self.assertIn("audit_aff:", rep_crash["failure_summary"])
        self.assertIn("without valid AFF JSON", rep_crash["failure_summary"])
        self.assertIn("- **Gate 2 Summary**:", ledger_crash.read_text(encoding="utf-8"))

        # 2. Missing/invalid base_branch -> changed_files cannot be determined -> FAIL CLOSED
        rep_no_base = harvest_cloud_artifact(
            "cloud/rust-clean",
            workspace_root=self._rust_repo,
            base_branch="nonexistent-base-ref",
            ledger_out=self.root / "ledger_bad_base.md",
            worktree_base=self.wt_base,
            db=self.db,
            gate_runner=_real_aff_gate_runner,
        )
        self.assertFalse(rep_no_base["ok"])
        self.assertFalse(rep_no_base["gate2_passed"])
        self.assertIn("fail-closed", rep_no_base["failure_summary"])

        # 3. Option/range injection rejected by _resolve_base_refs, plus unsafe direct refs rejected by compute_harvest_changed_files
        for rejected_base in ("--cached", "-p", "main..HEAD", "nonexistent-base-ref"):
            self.assertEqual(_resolve_base_refs(self._rust_repo, rejected_base)[1], "")
        for unsafe_ref in ("HEAD", "head", "HEAD~1", "HEAD^", "HEAD@{0}", "@", "@~1", "@^", "@{0}", "@{u}", "-p", "--all", "main..HEAD"):
            self.assertIsNone(
                compute_harvest_changed_files(self._rust_repo, "branch", unsafe_ref),
                f"Expected fail-closed None for unsafe direct base_branch={unsafe_ref!r}",
            )
        res_empty = evaluate_aff_gate_diff_aware(
            {"gate": "audit_aff", "passed": False, "returncode": 1, "summary": {}, "stderr": "boom"},
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_empty["passed"])
        res_zero = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {"boundary_defects": [], "cycle_defects": [], "smell_defects": [], "test_fitness": {"hard_rejections_count": 0, "hard_rejections": []}},
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_zero["passed"])
        self.assertIn("0 reported defects", res_zero["error"])
        res_trunc = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {"boundary_defects": [], "cycle_defects": [], "smell_defects": [], "test_fitness": {"hard_rejections_count": 2, "hard_rejections": []}},
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_trunc["passed"])
        res_tf_status_fail = evaluate_aff_gate_diff_aware(
            {
                "gate": "audit_aff", "passed": False, "returncode": 1,
                "summary": {
                    "boundary_defects": [], "cycle_defects": [],
                    "smell_defects": [{"file": "scripts/legacy.py", "line_number": 1, "smell_type": "FUNCTION_COMPLEXITY", "severity": "MAJOR"}],
                    "test_fitness": {"status": "FAIL", "hard_rejections_count": 0, "hard_rejections": []},
                },
            },
            self._rust_repo,
            frozenset({"src/engine.rs"}),
        )
        self.assertFalse(res_tf_status_fail["passed"])


if __name__ == "__main__":
    unittest.main()
