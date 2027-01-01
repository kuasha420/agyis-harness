# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for AFF v2 complexity ratchet, dynamic import boundaries, and baseline packaging."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.runtime.aff import (
    DEFAULT_AFF_BASELINE_REL_PATH,
    MAX_FUNCTION_CC,
    MAX_FUNCTION_LINES,
    WARN_FUNCTION_LINES,
    _AFF_CACHE_VERSION,
    _collect_pkg_facts,
    _discover_workspace_files,
    audit_architectural_fitness,
)
from harness.runtime.aff_baseline import load_aff_baseline, update_aff_baseline
from harness.runtime.aff_extract import _compute_cyclomatic_complexity
from harness.runtime.aff_test_fitness import (
    _FILE_STAT_DIGEST_CACHE,
    _FILE_STAT_DIGEST_LOCK,
    _extract_test_file_facts,
)

import pytest

pytestmark = pytest.mark.unit


def _make_long_function(name: str, body_lines: int) -> str:
    body = "\n".join(f"    x += {i}" for i in range(body_lines))
    return f"def {name}(x: int) -> int:\n{body}\n    return x\n"


def _make_high_cc_function(name: str, branches: int) -> str:
    conds = "\n".join(f"    if x == {i}:\n        return {i}" for i in range(branches))
    return f"def {name}(x: int) -> int:\n{conds}\n    return -1\n"


class TestAffV2Ratchet(unittest.TestCase):
    """Tests for AFF v2 function complexity ratchet, dynamic imports, and baseline hygiene."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._state_tmp = tempfile.TemporaryDirectory()
        self._env_patch = patch.dict(
            os.environ, {"AGYIS_HARNESS_STATE_DIR": self._state_tmp.name}, clear=False
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._state_tmp.cleanup()
        self._tmp.cleanup()

    def test_v2_constants_and_cache_version(self) -> None:
        self.assertEqual(_AFF_CACHE_VERSION, 2)
        self.assertEqual(WARN_FUNCTION_LINES, 200)
        self.assertEqual(MAX_FUNCTION_LINES, 300)
        self.assertEqual(MAX_FUNCTION_CC, 50)
        self.assertEqual(DEFAULT_AFF_BASELINE_REL_PATH, ".agyis/aff_baseline.json")

        src = (
            "def sample(x, items):\n"
            "    if x and items:\n"
            "        for item in items:\n"
            "            match item:\n"
            "                case 1:\n"
            "                    return 1\n"
            "                case _:\n"
            "                    return 0\n"
            "    return -1\n"
        )
        fn_node = ast.parse(src).body[0]
        self.assertEqual(_compute_cyclomatic_complexity(fn_node), 5)

        missing_path = self.root / "does_not_exist_test.py"
        ret_path, ret_dg, ret_facts = _extract_test_file_facts(missing_path)
        self.assertEqual(ret_path, missing_path)
        self.assertEqual(ret_dg, "")
        self.assertEqual(ret_facts["tests"], 0)

        py_test = self.root / "test_sample_real.py"
        py_test.write_text("def test_real():\n    assert 1 == 1\n", encoding="utf-8")
        _, _, py_facts = _extract_test_file_facts(py_test)
        self.assertEqual(py_facts["tests"], 1)
        self.assertGreaterEqual(py_facts["assertions"], 1)

        with self.subTest("stat_digest_cache_populated_after_extract"):
            with _FILE_STAT_DIGEST_LOCK:
                _FILE_STAT_DIGEST_CACHE.clear()
            cached_test = self.root / "test_cached_stat.py"
            cached_test.write_text("def test_ok():\n    assert 2 + 2 == 4\n", encoding="utf-8")
            old_ts = time.time() - 5.0
            os.utime(cached_test, (old_ts, old_ts))
            _, ret_digest, cached_facts = _extract_test_file_facts(cached_test)
            self.assertEqual(cached_facts["tests"], 1)
            self.assertTrue(ret_digest)
            with _FILE_STAT_DIGEST_LOCK:
                entry = _FILE_STAT_DIGEST_CACHE.get(str(cached_test))
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(entry[4], ret_digest)

        with self.subTest("discover_scans_dot_agents_commands_tests_and_skips_ignored"):
            from harness.runtime.aff_test_fitness import audit_test_fitness

            sub_ws = self.root / "dot_ws"
            (sub_ws / ".agents" / "commands" / "tests").mkdir(parents=True)
            (sub_ws / ".agents" / "commands" / "tests" / "test_ext.py").write_text("def test_a():\n    assert 1 == 1\n", encoding="utf-8")
            (sub_ws / ".agents" / "artifacts").mkdir(parents=True)
            (sub_ws / ".agents" / "artifacts" / "test_skip.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")
            (sub_ws / "node_modules" / "pkg").mkdir(parents=True)
            (sub_ws / "node_modules" / "pkg" / "test_skip.py").write_text("def test_c():\n    assert True\n", encoding="utf-8")
            tf_rep = audit_test_fitness(sub_ws)
            self.assertEqual(tf_rep["scanned_files"], 1)
            self.assertEqual(tf_rep["scanned_tests"], 1)

    def test_unbaselined_loc_and_cc_violations_fail(self) -> None:
        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "big.py").write_text(_make_long_function("too_long", 305), encoding="utf-8")
        (pkg / "warn.py").write_text(_make_long_function("advisory_long", 205), encoding="utf-8")
        (pkg / "branchy.py").write_text(_make_high_cc_function("too_branchy", 52), encoding="utf-8")

        report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(report.status, "FAIL")
        self.assertLess(report.score, 100.0)
        major_cx = [
            s for s in report.smell_defects
            if s.smell_type == "FUNCTION_COMPLEXITY" and s.severity == "MAJOR"
        ]
        warn_cx = [
            s for s in report.smell_defects
            if s.smell_type == "FUNCTION_COMPLEXITY" and s.severity == "WARNING"
        ]
        self.assertEqual(len(major_cx), 2)
        self.assertEqual(len(warn_cx), 1)
        self.assertIn("advisory_long", warn_cx[0].description)

    def test_baseline_grandfathering_regression_and_strict_mode(self) -> None:
        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        mod_path = pkg / "legacy.py"
        mod_path.write_text(_make_long_function("legacy_fn", 305), encoding="utf-8")

        baseline_path = self.root / DEFAULT_AFF_BASELINE_REL_PATH
        py_files, _ = _discover_workspace_files(pkg)
        facts = _collect_pkg_facts(py_files, workspace_root=self.root)
        init_res = update_aff_baseline(self.root, py_files, facts, baseline_path)
        self.assertTrue(init_res["ok"])
        self.assertEqual(init_res["mode"], "initialized")
        self.assertEqual(init_res["after"], 1)

        # Baselined passes with 100.0/100 and 1 grandfathered
        ok_report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(ok_report.status, "PASS")
        self.assertEqual(ok_report.score, 100.0)
        self.assertEqual(ok_report.grandfathered_count, 1)
        self.assertEqual(ok_report.stale_baseline_count, 0)

        # Strict mode fails even when baselined
        strict_report = audit_architectural_fitness(
            workspace_root=self.root, target_pkg="harness", strict_no_baseline=True
        )
        self.assertEqual(strict_report.status, "FAIL")
        self.assertEqual(strict_report.grandfathered_count, 0)
        self.assertTrue(any(s.smell_type == "FUNCTION_COMPLEXITY" for s in strict_report.smell_defects))

        # Regression above baseline fails with COMPLEXITY_REGRESSION
        mod_path.write_text(_make_long_function("legacy_fn", 315), encoding="utf-8")
        reg_report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(reg_report.status, "FAIL")
        self.assertTrue(any(s.smell_type == "COMPLEXITY_REGRESSION" for s in reg_report.smell_defects))

    def test_corrupt_baseline_fails_closed(self) -> None:
        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "legacy.py").write_text(_make_long_function("legacy_fn", 305), encoding="utf-8")

        baseline_path = self.root / DEFAULT_AFF_BASELINE_REL_PATH
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text("{corrupt json", encoding="utf-8")

        loaded = load_aff_baseline(baseline_path)
        self.assertEqual(loaded, {})
        report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(report.status, "FAIL")

        non_dict_baseline = self.root / ".agyis" / "non_dict_baseline.json"
        non_dict_baseline.write_text(
            json.dumps({"schema_version": 2, "entries": {"harness/x.py::fn": "not-a-dict"}}),
            encoding="utf-8",
        )
        non_dict_loaded = load_aff_baseline(non_dict_baseline)
        self.assertEqual(non_dict_loaded, {})
        self.assertNotIn("harness/x.py::fn", non_dict_loaded)

    def test_update_aff_baseline_one_way_shrink_and_reject(self) -> None:
        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        f1 = pkg / "m1.py"
        f2 = pkg / "m2.py"
        f1.write_text(_make_long_function("fn_one", 320), encoding="utf-8")
        f2.write_text(_make_long_function("fn_two", 310), encoding="utf-8")

        baseline_path = self.root / DEFAULT_AFF_BASELINE_REL_PATH
        py_files, _ = _discover_workspace_files(pkg)
        init_res = update_aff_baseline(
            self.root, py_files, _collect_pkg_facts(py_files, workspace_root=self.root), baseline_path
        )
        self.assertTrue(init_res["ok"])
        self.assertEqual(init_res["after"], 2)

        # Reject adding a new unbaselined violation without mutating baseline file
        f3 = pkg / "m3.py"
        f3.write_text(_make_long_function("fn_three", 305), encoding="utf-8")
        before_bytes = baseline_path.read_bytes()
        py_files_3, _ = _discover_workspace_files(pkg)
        rej_new = update_aff_baseline(
            self.root, py_files_3, _collect_pkg_facts(py_files_3, workspace_root=self.root), baseline_path
        )
        self.assertFalse(rej_new["ok"])
        self.assertEqual(baseline_path.read_bytes(), before_bytes)
        f3.unlink()

        # Reject raising ceiling on existing function
        f1.write_text(_make_long_function("fn_one", 330), encoding="utf-8")
        py_files_reg, _ = _discover_workspace_files(pkg)
        rej_reg = update_aff_baseline(
            self.root, py_files_reg, _collect_pkg_facts(py_files_reg, workspace_root=self.root), baseline_path
        )
        self.assertFalse(rej_reg["ok"])
        self.assertEqual(baseline_path.read_bytes(), before_bytes)

        # Shrink: tighten fn_one to 305 and resolve fn_two below 300
        f1.write_text(_make_long_function("fn_one", 305), encoding="utf-8")
        f2.write_text(_make_long_function("fn_two", 10), encoding="utf-8")
        py_files_shrunk, _ = _discover_workspace_files(pkg)
        shrunk_res = update_aff_baseline(
            self.root, py_files_shrunk, _collect_pkg_facts(py_files_shrunk, workspace_root=self.root), baseline_path
        )
        self.assertTrue(shrunk_res["ok"])
        self.assertEqual(shrunk_res["mode"], "shrunk")
        self.assertEqual(shrunk_res["before"], 2)
        self.assertEqual(shrunk_res["after"], 1)
        self.assertEqual(shrunk_res["removed"], 1)
        self.assertEqual(shrunk_res["tightened"], 1)

        loaded = load_aff_baseline(baseline_path)
        self.assertIsNotNone(loaded)
        self.assertEqual(list(loaded.keys()), ["harness/m1.py::fn_one"])
        self.assertLess(loaded["harness/m1.py::fn_one"]["loc"], 320)

    def test_dynamic_imports_trigger_boundary_without_false_cycles(self) -> None:
        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "a.py").write_text(
            "import importlib\n"
            "import importlib.util\n"
            "def run(name: str):\n"
            "    importlib.import_module('pipeline.extract_transcripts')\n"
            "    __import__('pipeline.foo')\n"
            "    importlib.util.find_spec('pipeline.bar')\n"
            "    importlib.import_module(f'pipeline.{name}')\n"
            "    importlib.import_module('harness.b')\n",
            encoding="utf-8",
        )
        (pkg / "b.py").write_text(
            "import importlib\n"
            "def helper():\n"
            "    return importlib.import_module('harness.a')\n",
            encoding="utf-8",
        )

        report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(report.cycle_defects, [])
        self.assertEqual(len(report.boundary_defects), 4)
        self.assertTrue(all(d.rule_name == "BIFURCATION_INVARIANT" for d in report.boundary_defects))
        imported = {d.imported_module for d in report.boundary_defects}
        self.assertIn("pipeline.extract_transcripts", imported)
        self.assertIn("pipeline.foo", imported)
        self.assertIn("pipeline.bar", imported)
        self.assertIn("pipeline.", imported)

    def test_repo_baseline_location_and_wheel_exclusion(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        baseline_file = repo_root / DEFAULT_AFF_BASELINE_REL_PATH
        self.assertTrue(baseline_file.is_file())
        self.assertFalse((repo_root / "harness" / "aff_baseline.json").exists())
        payload = json.loads(baseline_file.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 2)

        pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('packages = ["harness"]', pyproject)
        self.assertNotIn(".agyis", pyproject)

    def test_duplicate_qualname_preserves_max_loc_and_cc(self) -> None:
        """P2-RT-7: Duplicate qualname in a module preserves max(loc) and max(cc)."""
        from harness.runtime.aff_baseline import _collect_current_function_map

        pkg = self.root / "harness"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        long_branch = _make_long_function("dup_fn", 305)
        high_cc = _make_high_cc_function("dup_fn", 52)
        (pkg / "dup.py").write_text(f"{long_branch}\n{high_cc}\n", encoding="utf-8")
        py_files, _ = _discover_workspace_files(pkg)
        facts = _collect_pkg_facts(py_files, workspace_root=self.root)
        func_map = _collect_current_function_map(self.root, py_files, facts)
        entry = func_map["harness/dup.py::dup_fn"]
        self.assertGreater(entry[3], MAX_FUNCTION_LINES)
        self.assertGreater(entry[4], MAX_FUNCTION_CC)

        report = audit_architectural_fitness(workspace_root=self.root, target_pkg="harness")
        self.assertEqual(report.status, "FAIL")
        self.assertTrue(
            any(s.smell_type == "FUNCTION_COMPLEXITY" and "dup_fn" in s.description for s in report.smell_defects)
        )


if __name__ == "__main__":
    unittest.main()
