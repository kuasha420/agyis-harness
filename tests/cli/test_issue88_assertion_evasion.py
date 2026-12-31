# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic verification suite for Issue #88:
- SM006 ASSERTION_EVASION unified diff detection (deletions, threshold widenings,
  .skip/@unittest.skip additions, commented-out assertions, SUT correspondence, pragmas)
- `agyis verify --anti-synthetic` CLI integration (JSON & human, exit codes)
- `agyis doctor --anti-synthetic` SM006 surfacing
- `agyis audit aff --tests` MDI & sub-50ms warm benchmark
- `completion_fence_hook` stop and commit gate enforcement for SM006
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.test_smells.assertion_evasion import (
    audit_workspace_assertion_evasion,
    scan_diff_for_assertion_evasion,
)
from harness.test_smells.smell_models import SmellSeverity, SmellType
from harness.hooks import completion_fence_hook
from harness.runtime.aff import audit_test_fitness
from tests._ci_timing import ci_budget


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = cli_main(argv, prog="agyis")
    return rc, out_buf.getvalue(), err_buf.getvalue()


from tests.helpers.git import init_git_repo as _init_git_repo


class TestAssertionEvasionDetection(unittest.TestCase):
    """Tests SM006 ASSERTION_EVASION diff scanning heuristics."""

    def test_assertion_deletion_without_sut_edit_rejected(self) -> None:
        diff = "\n".join([
            "diff --git a/tests/test_math.py b/tests/test_math.py",
            "--- a/tests/test_math.py",
            "+++ b/tests/test_math.py",
            "@@ -5,4 +5,3 @@ def test_add():",
            "     res = add(2, 3)",
            "-    self.assertEqual(res, 5)",
            "+    pass",
        ])
        smells = scan_diff_for_assertion_evasion(diff)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, SmellType.ASSERTION_EVASION.value)
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)
        self.assertEqual(smells[0].metrics["evasion_kind"], "assertion_deletion")

    def test_trivial_replacement_counts_as_deletion(self) -> None:
        diff = "\n".join([
            "diff --git a/tests/app.test.ts b/tests/app.test.ts",
            "--- a/tests/app.test.ts",
            "+++ b/tests/app.test.ts",
            "@@ -10,2 +10,2 @@ it('checks', () => {",
            "-  expect(res.total).toBe(42);",
            "+  expect(true).toBe(true);",
        ])
        smells = scan_diff_for_assertion_evasion(diff)
        self.assertEqual(len(smells), 1)
        self.assertEqual(smells[0].rule_id, "SM006")
        self.assertEqual(smells[0].severity, SmellSeverity.HARD_REJECTION.value)

    def test_threshold_widening_and_matcher_relaxation_rejected(self) -> None:
        diffs = [
            "\n".join([
                "diff --git a/tests/test_perf.py b/tests/test_perf.py",
                "--- a/tests/test_perf.py",
                "+++ b/tests/test_perf.py",
                "@@ -4,1 +4,1 @@ def test_latency():",
                "-    assert latency < 0.5",
                "+    assert latency < 5.0",
            ]),
            "\n".join([
                "diff --git a/tests/ui.test.ts b/tests/ui.test.ts",
                "--- a/tests/ui.test.ts",
                "+++ b/tests/ui.test.ts",
                "@@ -8,1 +8,1 @@ it('matches', () => {",
                "-  expect(out).toStrictEqual({ id: 1 });",
                "+  expect(out).toEqual({ id: 1 });",
            ]),
            "\n".join([
                "diff --git a/tests/test_err.py b/tests/test_err.py",
                "--- a/tests/test_err.py",
                "+++ b/tests/test_err.py",
                "@@ -3,1 +3,1 @@ def test_err():",
                "-    with self.assertRaises(ValueError):",
                "+    with self.assertRaises(Exception):",
            ]),
        ]
        for d in diffs:
            smells = scan_diff_for_assertion_evasion(d)
            self.assertEqual(len(smells), 1, f"Expected SM006 for diff:\n{d}")
            self.assertEqual(smells[0].metrics["evasion_kind"], "threshold_relaxation")

    def test_skip_addition_and_commented_out_assertions_rejected(self) -> None:
        diff_skip = "\n".join([
            "diff --git a/tests/test_api.py b/tests/test_api.py",
            "--- a/tests/test_api.py",
            "+++ b/tests/test_api.py",
            "@@ -1,2 +1,3 @@",
            "+@unittest.skip('flaky')",
            " def test_endpoint():",
            "     assert True",
        ])
        diff_js_skip = "\n".join([
            "diff --git a/tests/api.test.ts b/tests/api.test.ts",
            "--- a/tests/api.test.ts",
            "+++ b/tests/api.test.ts",
            "@@ -2,2 +2,2 @@",
            "-it('works', () => {",
            "+it.skip('works', () => {",
        ])
        diff_comment = "\n".join([
            "diff --git a/tests/test_api.py b/tests/test_api.py",
            "--- a/tests/test_api.py",
            "+++ b/tests/test_api.py",
            "@@ -6,2 +6,2 @@ def test_endpoint():",
            "-    self.assertEqual(resp.status, 200)",
            "+    # self.assertEqual(resp.status, 200)",
        ])
        self.assertEqual(scan_diff_for_assertion_evasion(diff_skip)[0].metrics["evasion_kind"], "skip_addition")
        self.assertEqual(scan_diff_for_assertion_evasion(diff_js_skip)[0].metrics["evasion_kind"], "skip_addition")
        self.assertEqual(scan_diff_for_assertion_evasion(diff_comment)[0].metrics["evasion_kind"], "commented_assertion")

    def test_sut_edit_and_pragma_allow_legitimate_refactoring(self) -> None:
        diff_with_sut = "\n".join([
            "diff --git a/harness/core.py b/harness/core.py",
            "--- a/harness/core.py",
            "+++ b/harness/core.py",
            "@@ -1,1 +1,1 @@",
            "-def f(): return 1",
            "+def f(): return 2",
            "diff --git a/tests/test_core.py b/tests/test_core.py",
            "--- a/tests/test_core.py",
            "+++ b/tests/test_core.py",
            "@@ -3,1 +3,1 @@ def test_f():",
            "-    assert f() == 1",
            "+    assert f() > 0",
        ])
        self.assertEqual(scan_diff_for_assertion_evasion(diff_with_sut), [])

        diff_with_pragma = "\n".join([
            "diff --git a/tests/test_core.py b/tests/test_core.py",
            "--- a/tests/test_core.py",
            "+++ b/tests/test_core.py",
            "@@ -1,3 +1,4 @@",
            "+# agyis: no-smell SM006 intentional waiver",
            "+@unittest.skip('requires hardware')",
            " def test_hw():",
            "     pass",
        ])
        self.assertEqual(scan_diff_for_assertion_evasion(diff_with_pragma), [])

    def test_cross_hunk_move_and_file_split_refactors_allowed_while_real_evasion_rejected(self) -> None:
        # 1. Cross-hunk reorganization in the SAME modified test file (0 false positives)
        diff_cross_hunk_ok = "\n".join([
            "diff --git a/tests/test_reorg.py b/tests/test_reorg.py",
            "--- a/tests/test_reorg.py",
            "+++ b/tests/test_reorg.py",
            "@@ -10,4 +10,2 @@ class T(unittest.TestCase):",
            "-        self.assertEqual(calc(1, 2), 3)",
            "-        self.assertEqual(calc(2, 3), 5)",
            "+        self._check_calc()",
            "@@ -30,1 +28,4 @@ class T(unittest.TestCase):",
            "+    def _check_calc(self):",
            "+        self.assertEqual(calc(1, 2), 3)",
            "+        self.assertEqual(calc(2, 3), 5)",
        ])
        self.assertEqual(scan_diff_for_assertion_evasion(diff_cross_hunk_ok), [])

        # 2. Trivializing into assert True in hunk 1 is STILL rejected even if hunk 2 adds assertions
        diff_trivial_cross_hunk = "\n".join([
            "diff --git a/tests/test_reorg.py b/tests/test_reorg.py",
            "--- a/tests/test_reorg.py",
            "+++ b/tests/test_reorg.py",
            "@@ -10,2 +10,2 @@ def test_a():",
            "-    assert calc(1, 2) == 3",
            "+    assert True",
            "@@ -30,1 +30,2 @@ def test_b():",
            "+    assert calc(2, 3) == 5",
        ])
        smells_triv = scan_diff_for_assertion_evasion(diff_trivial_cross_hunk)
        self.assertEqual(len(smells_triv), 1)
        self.assertEqual(smells_triv[0].severity, SmellSeverity.HARD_REJECTION.value)
        self.assertEqual(smells_triv[0].metrics["evasion_kind"], "assertion_deletion")

        # 3. Genuine net assertion loss across hunks is STILL rejected
        diff_net_loss = "\n".join([
            "diff --git a/tests/test_reorg.py b/tests/test_reorg.py",
            "--- a/tests/test_reorg.py",
            "+++ b/tests/test_reorg.py",
            "@@ -10,3 +10,1 @@ def test_a():",
            "-    assert calc(1, 2) == 3",
            "-    assert calc(2, 3) == 5",
            "@@ -30,1 +28,2 @@ def test_b():",
            "+    assert calc(2, 3) == 5",
        ])
        smells_loss = scan_diff_for_assertion_evasion(diff_net_loss)
        self.assertEqual(len(smells_loss), 1)
        self.assertEqual(smells_loss[0].metrics["evasion_kind"], "assertion_deletion")

        # 4. Whole-file split (+++ /dev/null balanced by new split files) -> 0 false positives
        diff_split_ok = "\n".join([
            "diff --git a/tests/test_gui.py b/tests/test_gui.py",
            "deleted file mode 100644",
            "--- a/tests/test_gui.py",
            "+++ /dev/null",
            "@@ -1,4 +0,0 @@",
            "-def test_one():",
            "-    assert render(1) == 'a'",
            "-def test_two():",
            "-    assert render(2) == 'b'",
            "diff --git a/tests/test_gui_one.py b/tests/test_gui_one.py",
            "new file mode 100644",
            "--- /dev/null",
            "+++ b/tests/test_gui_one.py",
            "@@ -0,0 +1,2 @@",
            "+def test_one():",
            "+    assert render(1) == 'a'",
            "diff --git a/tests/test_gui_two.py b/tests/test_gui_two.py",
            "new file mode 100644",
            "--- /dev/null",
            "+++ b/tests/test_gui_two.py",
            "@@ -0,0 +1,2 @@",
            "+def test_two():",
            "+    assert render(2) == 'b'",
        ])
        self.assertEqual(scan_diff_for_assertion_evasion(diff_split_ok), [])

        # 5. Whole-file deletion with fewer replacement assertions is STILL rejected
        diff_split_under = "\n".join([
            "diff --git a/tests/test_gui.py b/tests/test_gui.py",
            "deleted file mode 100644",
            "--- a/tests/test_gui.py",
            "+++ /dev/null",
            "@@ -1,4 +0,0 @@",
            "-def test_one():",
            "-    assert render(1) == 'a'",
            "-def test_two():",
            "-    assert render(2) == 'b'",
            "diff --git a/tests/test_gui_one.py b/tests/test_gui_one.py",
            "new file mode 100644",
            "--- /dev/null",
            "+++ b/tests/test_gui_one.py",
            "@@ -0,0 +1,2 @@",
            "+def test_one():",
            "+    assert render(1) == 'a'",
        ])
        smells_under = scan_diff_for_assertion_evasion(diff_split_under)
        self.assertEqual(len(smells_under), 1)
        self.assertEqual(smells_under[0].metrics["evasion_kind"], "assertion_deletion")

        # 6. Whole-file split that injects @unittest.skip in new file STILL catches skip_addition
        diff_split_skip = diff_split_ok + "\n+@unittest.skip('flaky')\n+def test_three():\n+    assert True\n"
        smells_skip = scan_diff_for_assertion_evasion(diff_split_skip)
        self.assertTrue(any(s.metrics["evasion_kind"] == "skip_addition" for s in smells_skip))


class TestVerifyAuditAffAndFenceIntegration(unittest.TestCase):
    """Tests `verify --anti-synthetic`, `audit aff --tests`, and `completion_fence_hook` SM006."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name).resolve()
        self.state_dir = self.ws / "state"
        self.state_dir.mkdir()

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_verify_anti_synthetic_and_doctor_surface_sm006(self) -> None:
        _init_git_repo(self.ws)
        (self.ws / "src").mkdir()
        (self.ws / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.ws / "tests").mkdir()
        tf = self.ws / "tests" / "test_calc.py"
        tf.write_text(
            "import unittest\nfrom src.calc import add\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=self.ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, check=True, stdout=subprocess.DEVNULL)

        rc_ok, out_ok, _ = _run_cli(["verify", "--anti-synthetic", "-w", str(self.ws), "--json"])
        self.assertEqual(rc_ok, 0)
        self.assertEqual(json.loads(out_ok)["status"], "verified")

        # Evade assertion without touching src/calc.py
        tf.write_text(
            "import unittest\nfrom src.calc import add\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        # self.assertEqual(add(1, 2), 3)\n        pass\n",
            encoding="utf-8",
        )
        rc_bad, out_bad, _ = _run_cli(["verify", "--anti-synthetic", "-w", str(self.ws), "--json"])
        self.assertEqual(rc_bad, 1)
        payload = json.loads(out_bad)
        self.assertEqual(payload["status"], "failed")
        self.assertTrue(any(hr["rule_id"] == "SM006" for hr in payload["hard_rejections"]))

        # audit_workspace_assertion_evasion direct check
        ev = audit_workspace_assertion_evasion(workspace_root=self.ws)
        self.assertTrue(any(s.rule_id == "SM006" for s in ev))

    def test_audit_aff_tests_json_and_human_table_with_mdi(self) -> None:
        (self.ws / "pkg").mkdir()
        (self.ws / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.ws / "tests").mkdir()
        (self.ws / "tests" / "test_sample.py").write_text(
            "import unittest\nfrom unittest.mock import MagicMock\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        m = MagicMock()\n"
            "        m.run.return_value = 42\n"
            "        self.assertEqual(m.run(), 42)\n",
            encoding="utf-8",
        )
        rc, out_json, _ = _run_cli(["audit", "aff", "--tests", "-w", str(self.ws), "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out_json)
        self.assertIn("test_fitness", data)
        self.assertEqual(data["test_fitness"]["scanned_files"], 1)
        self.assertGreater(data["test_fitness"]["mdi"], 0.0)

        rc_txt, out_txt, _ = _run_cli(["audit", "aff", "--tests", "-w", str(self.ws)])
        self.assertEqual(rc_txt, 0)
        self.assertIn("ANTI-SYNTHETIC TEST FITNESS & MDI", out_txt)
        self.assertIn("tests/test_sample.py", out_txt)

        # Warm benchmark on harness tests/ must be well under 50ms on POSIX when cache is warm (measured ~93ms-2.7s on Windows NTFS)
        repo_root = Path(__file__).resolve().parents[2]
        _ = audit_test_fitness(workspace_root=repo_root)
        warm = audit_test_fitness(workspace_root=repo_root)
        warm_budget = ci_budget(50.0, win_multiplier=70.0)
        self.assertLess(warm["benchmark_latency_ms"], warm_budget)

    def test_audit_test_fitness_cache_invalidates_on_rapid_same_length_edit_and_gitignore_change(self) -> None:
        _init_git_repo(self.ws)
        tests_dir = self.ws / "tests"
        tests_dir.mkdir(parents=True)
        for idx in range(8):
            (tests_dir / f"test_ok_{idx}.py").write_text(
                f"import unittest\nclass Ok{idx}(unittest.TestCase):\n"
                f"    def test_v(self):\n        self.assertEqual(len(str({idx} + 10)), 2)\n",
                encoding="utf-8",
            )
        target = tests_dir / "test_target.py"
        clean_src = "def test_x():\n    assert len('ab') == 2\n"
        smelly_src = "def test_x():\n    assert True          \n"
        self.assertEqual(len(clean_src.encode("utf-8")), len(smelly_src.encode("utf-8")))
        target.write_text(clean_src, encoding="utf-8")

        # Age initial fixture mtimes past the 50ms racy-mtime guard so rep_warm hits cache deterministically
        past_ts = time.time() - 2.0
        for p in (
            self.ws / ".gitignore",
            self.ws / ".git" / "info" / "exclude",
            tests_dir,
            target,
            *(tests_dir / f"test_ok_{idx}.py" for idx in range(8)),
        ):
            if p.exists():
                os.utime(p, (past_ts, past_ts))

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}, clear=False):
            rep1 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep1["scanned_files"], 9)
            self.assertEqual(rep1["hard_rejections_count"], 0)
            self.assertEqual(rep1["status"], "PASS")

            # Warm hit with no changes must skip spawning `git check-ignore`
            with patch("harness.runtime.aff_models.subprocess.run", side_effect=AssertionError("git should be cached")):
                rep_warm = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep_warm["scanned_files"], 9)
            self.assertEqual(rep_warm["status"], "PASS")

            # Rapid same-length overwrite must invalidate via 50ms racy-mtime guard
            target.write_text(smelly_src, encoding="utf-8")
            rep2 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep2["scanned_files"], 9)
            self.assertGreater(rep2["hard_rejections_count"], 0)
            self.assertEqual(rep2["status"], "FAIL")

            # Root .gitignore update must invalidate gitignore cache
            (self.ws / ".gitignore").write_text("tests/test_ok_0.py\n", encoding="utf-8")
            rep3 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep3["scanned_files"], 8)

            # Rapid same-length root .gitignore rewrite must also invalidate
            (self.ws / ".gitignore").write_text("tests/test_ok_1.py\n", encoding="utf-8")
            rep4 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep4["scanned_files"], 8)

            # Nested .gitignore addition must invalidate gitignore cache
            sub_dir = tests_dir / "sub"
            sub_dir.mkdir()
            (sub_dir / "test_nested.py").write_text("def test_n():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            rep5 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep5["scanned_files"], 9)

            (sub_dir / ".gitignore").write_text("test_nested.py\n", encoding="utf-8")
            rep6 = audit_test_fitness(workspace_root=self.ws)
            self.assertEqual(rep6["scanned_files"], 8)

    def test_completion_fence_blocks_sm006_evasion_on_stop_and_commit(self) -> None:
        _init_git_repo(self.ws)
        (self.ws / "tests").mkdir()
        tf = self.ws / "tests" / "test_evade.py"
        tf.write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_val(self):\n        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=self.ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, check=True, stdout=subprocess.DEVNULL)

        # Evade assertion and mark test passed
        tf.write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_val(self):\n        pass\n",
            encoding="utf-8",
        )
        conv_id = "conv-sm006-fence"
        completion_fence_hook.record_edit(str(tf), conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws)
        completion_fence_hook.record_verification(success=True, tier="full", conv_id=conv_id, state_dir=self.state_dir)

        res_stop = completion_fence_hook._evaluate_stop_with_evasion(
            conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws,
        )
        self.assertEqual(res_stop["decision"], "continue")
        self.assertIn("SM006", res_stop["reason"])

        res_commit = completion_fence_hook._handle_pre_tool_commit_gate(
            "git commit -m test", {}, conv_id=conv_id, state_dir=self.state_dir, cwd=self.ws,
        )
        self.assertIsNotNone(res_commit)
        self.assertEqual(res_commit["decision"], "deny")
        self.assertIn("SM006", res_commit["reason"])

    def test_workspace_audit_allows_test_only_file_split_in_git_repo(self) -> None:
        _init_git_repo(self.ws)
        (self.ws / "tests").mkdir()
        orig = self.ws / "tests" / "test_mono.py"
        orig.write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n"
            "    def test_alpha(self):\n        self.assertEqual(1 + 1, 2)\n"
            "    def test_beta(self):\n        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=self.ws, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.ws, check=True, stdout=subprocess.DEVNULL)

        # Simulate test-only split: delete original file, create two split files (unstaged first)
        orig.unlink()
        part_a = self.ws / "tests" / "test_mono_alpha.py"
        part_b = self.ws / "tests" / "test_mono_beta.py"
        part_a.write_text(
            "import unittest\n\nclass TA(unittest.TestCase):\n"
            "    def test_alpha(self):\n        self.assertEqual(1 + 1, 2)\n",
            encoding="utf-8",
        )
        part_b.write_text(
            "import unittest\n\nclass TB(unittest.TestCase):\n"
            "    def test_beta(self):\n        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )

        ev_unstaged = audit_workspace_assertion_evasion(workspace_root=self.ws)
        self.assertEqual(ev_unstaged, [])

        # Also verify after staging (git add -A)
        subprocess.run(["git", "add", "-A"], cwd=self.ws, check=True)
        ev_staged = audit_workspace_assertion_evasion(workspace_root=self.ws)
        self.assertEqual(ev_staged, [])


if __name__ == "__main__":
    unittest.main()
