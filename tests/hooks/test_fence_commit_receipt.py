# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for tree-hash-bound async `agyis test` commit receipts.
"""

from __future__ import annotations

import argparse
import importlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.commands.test import _record_test_receipt_safe, _resolve_receipt_tier, cmd_test
from harness.hooks.fence_gates import evaluate_commit_gate
from harness.hooks.fence_state import (
    _MAX_TEST_RECEIPT_ENTRIES,
    _TEST_RECEIPTS_FILENAME,
    _resolve_git_repo_root,
    _run_git_bytes,
    compute_repo_tree_sig,
    load_valid_test_receipt,
    save_test_verification_receipt,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(1 + 1, 2)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def _base_dirty_state(modified: list[str] | None = None) -> dict:
    return {
        "conversation_id": "async-test-cid",
        "code_dirty": True,
        "verified_tier": None,
        "mutation_verified": False,
        "session_modified_files": list(modified or ["app.py"]),
    }


class TestFenceCommitReceipt(unittest.TestCase):
    """Hermetic tests for SHA-256 tree-sig commit verification receipts."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        self.repo = self.root / "repo"
        _init_repo(self.repo)

    def tearDown(self) -> None:
        for mod_name in ("test_app", "test_plain"):
            sys.modules.pop(mod_name, None)
        importlib.invalidate_caches()
        self._td.cleanup()

    def test_matching_tree_sig_fresh_receipt_allows_commit_when_session_tier_empty(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")

        # Without receipt and empty verified_tier, commit gate MUST deny.
        deny_before = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: async verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_before)
        self.assertEqual(deny_before["decision"], "deny")

        # Simulate backgrounded `agyis test` writing exit-0 full receipt.
        saved = save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved)
        self.assertEqual(saved["tier"], "full")
        self.assertEqual(saved["exit_code"], 0)
        self.assertEqual(saved["tree_sig"], compute_repo_tree_sig(self.repo))

        # File permissions must be 0600 on POSIX.
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        self.assertTrue(receipt_file.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(receipt_file.stat().st_mode), 0o600)

        # Fresh matching receipt allows commit even with verified_tier=None in session state.
        # Exact inclusive timestamp boundaries (age == 0.0 and age == max_age_s) are also valid.
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=saved["ts"]))
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=saved["ts"] + 600.0))
        allow_full = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: async verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_full)

        # Tier "pkg" also satisfies TIER_RANKS["pkg"].
        save_test_verification_receipt(self.repo, tier="pkg", exit_code=0, state_dir=self.state_dir)
        allow_pkg = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: pkg verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_pkg)

    def test_modifying_any_file_after_receipt_invalidates_tree_sig_and_denies(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")
        sig_before = compute_repo_tree_sig(self.repo)
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # Edit tracked file after test pass -> tree_sig changes -> DENY.
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 2\n", encoding="utf-8")
        self.assertNotEqual(compute_repo_tree_sig(self.repo), sig_before)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_tracked = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -a -m 'feat: edited after test'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_tracked)
        self.assertEqual(deny_tracked["decision"], "deny")

        # Edit untracked file after test pass -> tree_sig changes -> DENY.
        untracked = self.repo / "scratch_mod.py"
        untracked.write_text("VALUE = 1\n", encoding="utf-8")
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        untracked.write_text("VALUE = 2\n", encoding="utf-8")
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_untracked = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -a -m 'feat: edited untracked'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_untracked)
        self.assertEqual(deny_untracked["decision"], "deny")

    def test_expired_nonzero_or_diff_tier_receipt_denies_commit(self) -> None:
        (self.repo / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.repo / ".agyis" / "config.json").write_text("{}", encoding="utf-8")
        (self.repo / "app.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")
        sig = compute_repo_tree_sig(self.repo)
        self.assertIsNotNone(sig)
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        repo_key = str(self.repo.resolve())
        now = time.time()

        bad_entries = [
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 0, "ts": now - 601.0},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 0, "ts": now + 120.0},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": 1, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "full", "exit_code": False, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "diff", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": sig, "tier": "affected", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": "\u00e9" * 64, "tier": "full", "exit_code": 0, "ts": now},
            {"repo_root": repo_key, "tree_sig": "z" * 64, "tier": "full", "exit_code": 0, "ts": now},
        ]
        for entry in bad_entries:
            receipt_file.write_text(json.dumps({"version": 1, "entries": {repo_key: entry}}), encoding="utf-8")
            self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir, max_age_s=600.0, now=now))
            res = evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -m 'feat: should deny'",
                state_dir=self.state_dir,
            )
            self.assertIsNotNone(res, f"Expected deny for entry: {entry}")
            self.assertEqual(res["decision"], "deny")

    def test_staging_new_change_after_receipt_invalidates_tree_sig_and_denies(self) -> None:
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 9\n", encoding="utf-8")
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNone(
            evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -a -m 'feat: unstaged commit -a'",
                state_dir=self.state_dir,
            )
        )

        # Staging the change mutates index (`git diff --cached` & `git status`) -> invalidates tree_sig -> DENY.
        _git(self.repo, "add", "app.py")
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        deny_staged = evaluate_commit_gate(
            state=_base_dirty_state(),
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: newly staged'",
            state_dir=self.state_dir,
        )
        self.assertIsNotNone(deny_staged)
        self.assertEqual(deny_staged["decision"], "deny")

    def test_cmd_test_writes_and_clears_receipt_and_skips_dry_run_harmonize_diff_nongit(self) -> None:
        env = {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME

        # 1. Default full `cmd_test` exits 0 -> writes valid full receipt.
        full_args = argparse.Namespace(
            full=False, diff=False, affected=False, branch=None, pkg=None, files=None,
            dry_run=False, harmonize=False, mutation=False, json=True, allow_no_tests=False,
            verbose=False, no_buffer=False, start_dir=None,
        )
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc_full = cmd_test(full_args)
        self.assertEqual(rc_full, 0)
        loaded = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["tier"], "full")

        # 2. Failing full run clears stale receipt.
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
            encoding="utf-8",
        )
        sys.modules.pop("test_app", None)
        importlib.invalidate_caches()
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("sys.stdout", new_callable=io.StringIO):
            rc_fail = cmd_test(full_args)
        self.assertEqual(rc_fail, 1)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        data_after_fail = json.loads(receipt_file.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.repo.resolve()), data_after_fail["entries"])

        # Restore passing test.
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        sys.modules.pop("test_app", None)
        importlib.invalidate_caches()

        # 3. --dry-run, --harmonize, --diff, and --pkg + --branch MUST NOT write a receipt.
        for extra in ({"dry_run": True}, {"harmonize": True}, {"diff": True}, {"pkg": "core", "branch": "HEAD"}):
            skipped_args = argparse.Namespace(**{**vars(full_args), **extra})
            with patch.dict(os.environ, env, clear=False), \
                 patch("harness.commands.test.Path.cwd", return_value=self.repo), \
                 patch("harness.commands.test.run_harmonize_step", return_value=None), \
                 patch("harness.commands.test.run_diff_affected_step", return_value=0), \
                 patch("harness.commands.test.run_unittest_discovery", return_value=0), \
                 patch("sys.stdout", new_callable=io.StringIO):
                rc_skip = cmd_test(skipped_args)
            self.assertEqual(rc_skip, 0)
            self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))

        # 4. --pkg run exiting 0 writes tier="pkg" receipt.
        pkg_args = argparse.Namespace(**{**vars(full_args), "pkg": "core"})
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=self.repo), \
             patch("harness.commands.test.run_diff_affected_step", return_value=0):
            rc_pkg = cmd_test(pkg_args)
        self.assertEqual(rc_pkg, 0)
        loaded_pkg = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(loaded_pkg)
        self.assertEqual(loaded_pkg["tier"], "pkg")

        # 5. Non-git directory runs cleanly without crashing, logs debug skip, and writes no receipt.
        nongit = self.root / "plain_dir"
        (nongit / "tests").mkdir(parents=True)
        (nongit / "tests" / "test_plain.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, env, clear=False), \
             patch("harness.commands.test.Path.cwd", return_value=nongit), \
             patch("sys.stdout", new_callable=io.StringIO), \
             self.assertLogs("harness.commands.test", level="DEBUG") as cm:
            rc_ng = cmd_test(full_args)
        self.assertEqual(rc_ng, 0)
        self.assertIsNone(compute_repo_tree_sig(nongit))
        self.assertTrue(any("Skipped test verification receipt" in msg for msg in cm.output))

    def test_receipt_tier_and_git_helper_edge_cases(self) -> None:
        # Missing attributes on Namespace defaults to "full"; dry_run/harmonize/mutation/files/subdir return None.
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(), self.repo), "full")
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(dry_run=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(harmonize=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(mutation=True), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(files=["app.py"]), self.repo))
        self.assertIsNone(_resolve_receipt_tier(argparse.Namespace(start_dir=self.repo / "tests" / "sub"), self.repo))
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(start_dir=self.repo / "tests"), self.repo), "full")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core"), self.repo), "pkg")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", diff=True), self.repo), "diff")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", affected=True), self.repo), "affected")
        self.assertEqual(_resolve_receipt_tier(argparse.Namespace(pkg="core", branch="HEAD"), self.repo), "diff")

        # _record_test_receipt_safe returns None when is_real_run=False.
        self.assertIsNone(_record_test_receipt_safe(self.repo, tier="full", exit_code=0, is_real_run=False))

        # Invalid path, unborn HEAD (non-zero git exit), and subprocess OSError return strict None.
        self.assertIsNone(_resolve_git_repo_root("\x00invalid"))
        self.assertIsNone(_run_git_bytes(["rev-parse", "nonexistent-ref-xyz"], self.repo))
        with patch("harness.hooks.fence_state.subprocess.run", side_effect=OSError("git missing")):
            self.assertIsNone(_run_git_bytes(["rev-parse", "HEAD"], self.repo))

        # Existing verified_tier="pkg" without receipt still passes commit gate.
        allow_session_pkg = evaluate_commit_gate(
            state={**_base_dirty_state(), "verified_tier": "pkg"},
            effective_cwd=self.repo,
            cmd="git commit -m 'feat: session pkg verified'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(allow_session_pkg)

    def test_receipt_store_enforces_bounded_lru_16_entries(self) -> None:
        receipt_file = self.state_dir / _TEST_RECEIPTS_FILENAME
        base_ts = time.time() - 100.0
        seed = {
            f"/fake/repo_{i:02d}": {
                "repo_root": f"/fake/repo_{i:02d}",
                "tree_sig": "a" * 64,
                "tier": "full",
                "exit_code": 0,
                "ts": base_ts + i,
            }
            for i in range(20)
        }
        receipt_file.write_text(json.dumps({"version": 1, "entries": seed}), encoding="utf-8")

        saved = save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved)

        stored = json.loads(receipt_file.read_text(encoding="utf-8"))
        entries = stored["entries"]
        self.assertEqual(len(entries), _MAX_TEST_RECEIPT_ENTRIES)
        self.assertIn(str(self.repo.resolve()), entries)
        # Oldest 5 synthetic entries (00..04) must have been evicted.
        for i in range(5):
            self.assertNotIn(f"/fake/repo_{i:02d}", entries)

    def test_diff_scoped_receipt_saved_without_downgrade_and_accepted_non_onboarded(self) -> None:
        # Dirty the repo so evaluate_commit_gate sees session_has_code=True
        (self.repo / "app.py").write_text("def add(a, b):\n    return a + b + 42\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")

        # Saving a diff receipt works and is visible when min_tier="diff"
        saved_diff = save_test_verification_receipt(self.repo, tier="diff", exit_code=0, state_dir=self.state_dir)
        self.assertIsNotNone(saved_diff)
        self.assertIsNone(load_valid_test_receipt(self.repo, state_dir=self.state_dir))
        loaded_diff = load_valid_test_receipt(self.repo, state_dir=self.state_dir, min_tier="diff")
        self.assertIsNotNone(loaded_diff)
        self.assertEqual(loaded_diff["tier"], "diff")

        # Non-onboarded repo accepts fresh exit-0 diff receipt in evaluate_commit_gate
        err_buf = io.StringIO()
        with patch("sys.stderr", err_buf):
            allow = evaluate_commit_gate(
                state=_base_dirty_state(),
                effective_cwd=self.repo,
                cmd="git commit -m 'feat: non-onboarded diff receipt'",
                state_dir=self.state_dir,
            )
        self.assertIsNone(allow)
        self.assertIn("non-onboarded repo", err_buf.getvalue())

        # Saving a full receipt upgrades, and a subsequent diff receipt on same tree_sig must NOT downgrade it
        save_test_verification_receipt(self.repo, tier="full", exit_code=0, state_dir=self.state_dir)
        save_test_verification_receipt(self.repo, tier="diff", exit_code=0, state_dir=self.state_dir)
        after = load_valid_test_receipt(self.repo, state_dir=self.state_dir)
        self.assertIsNotNone(after)
        self.assertEqual(after["tier"], "full")


if __name__ == "__main__":
    unittest.main()
