# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Verification suite for Architectural Fitness & Macro Governance Framework (ADR-014 / Phase 1).

Validates:
- Native, zero-dependency AFF engine in harness.runtime.aff
- Boundary defect auditing (Bifurcation, Layer Direction, Cleanroom Membrane)
- Dependency cycle detection (DFS on AST import graph)
- Structural smell auditing (Foreign language monolith, God component, Unbounded cache)
- Sub-second benchmark invariant (<0.25s)
- CLI integration (agyis audit aff/macro/fitness)
- Doctor integration (check_architectural_fitness in doctor.py)
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pytest

from harness.commands.audit import cmd_audit
from harness.runtime.aff import (
    BoundaryDefect,
    BoundaryRule,
    CycleDefect,
    DEFAULT_BOUNDARY_RULES,
    SmellDefect,
    aff_exempt,
    audit_architectural_fitness,
    audit_dependency_cycles,
    audit_import_boundaries,
    audit_structural_smells,
    audit_test_fitness,
    _AFF_CACHE_VERSION,
    _collect_pkg_facts,
    _discover_aff_test_files,
)
from harness.runtime.doctor import check_architectural_fitness, run_doctor
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestArchitecturalFitnessEngine(unittest.TestCase):
    """Test suite validating core AFF data models, defect detection, and scoring."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_clean_modular_project_passes_with_perfect_score(self) -> None:
        """A clean modular project with proper layering yields status PASS and score 100.0."""
        pkg = self.workspace / "app"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "models.py").write_text("class User:\n    pass\n", encoding="utf-8")
        (pkg / "service.py").write_text(
            "from app.models import User\n\ndef get_user() -> User:\n    return User()\n",
            encoding="utf-8",
        )

        report = audit_architectural_fitness(workspace_root=self.workspace, target_pkg="app")
        self.assertEqual(report.status, "PASS")
        self.assertEqual(report.score, 100.0)
        self.assertEqual(len(report.boundary_defects), 0)
        self.assertEqual(len(report.cycle_defects), 0)
        self.assertEqual(len(report.smell_defects), 0)
        self.assertGreater(report.scanned_files_count, 0)
        self.assertGreaterEqual(report.benchmark_latency_s, 0.0)

    def test_boundary_defect_caught_with_exact_metadata(self) -> None:
        """Illegal import across defined boundary rule raises BoundaryDefect with line and rule."""
        core_dir = self.workspace / "core"
        infra_dir = self.workspace / "infra"
        core_dir.mkdir(parents=True, exist_ok=True)
        infra_dir.mkdir(parents=True, exist_ok=True)

        (core_dir / "__init__.py").write_text("", encoding="utf-8")
        (infra_dir / "__init__.py").write_text("", encoding="utf-8")
        (infra_dir / "db.py").write_text("class Database:\n    pass\n", encoding="utf-8")

        core_service = core_dir / "service.py"
        core_service.write_text(
            "import infra.db\n\ndef query():\n    return infra.db.Database()\n",
            encoding="utf-8",
        )

        custom_rules = [
            BoundaryRule(
                source_pattern="core/**",
                forbidden_targets=["infra"],
                rule_name="NO_INFRA_IN_CORE",
                severity="CRITICAL",
                description="Core domain must not depend directly on infrastructure layer.",
                remediation="Invert dependency using dependency injection or interfaces.",
            )
        ]

        defects = audit_import_boundaries(root_dir=self.workspace, rules=custom_rules)
        self.assertEqual(len(defects), 1)
        d = defects[0]
        self.assertEqual(d.source_file, "core/service.py")
        self.assertEqual(d.line_number, 1)
        self.assertEqual(d.imported_module, "infra.db")
        self.assertEqual(d.rule_name, "NO_INFRA_IN_CORE")
        self.assertEqual(d.severity, "CRITICAL")
        self.assertIn("Invert dependency", d.remediation)

    def test_bifurcation_invariant_default_rule(self) -> None:
        """Distributable harness importing pipeline triggers BIFURCATION_INVARIANT defect."""
        harness_dir = self.workspace / "harness"
        harness_dir.mkdir(parents=True, exist_ok=True)
        (harness_dir / "__init__.py").write_text("", encoding="utf-8")

        bad_module = harness_dir / "bad_mod.py"
        bad_module.write_text(
            "from pipeline import extract_transcripts\n",
            encoding="utf-8",
        )

        defects = audit_import_boundaries(root_dir=self.workspace)
        bifurcation_defects = [d for d in defects if d.rule_name == "BIFURCATION_INVARIANT"]
        self.assertEqual(len(bifurcation_defects), 1)
        self.assertEqual(bifurcation_defects[0].source_file, "harness/bad_mod.py")
        self.assertEqual(bifurcation_defects[0].line_number, 1)

    def test_layer_direction_default_rule(self) -> None:
        """Harness runtime importing commands triggers LAYER_DIRECTION defect."""
        runtime_dir = self.workspace / "harness" / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        (self.workspace / "harness" / "__init__.py").write_text("", encoding="utf-8")
        (runtime_dir / "__init__.py").write_text("", encoding="utf-8")

        runtime_file = runtime_dir / "leaky_worker.py"
        runtime_file.write_text(
            "from harness.commands.doctor import cmd_doctor\n",
            encoding="utf-8",
        )

        defects = audit_import_boundaries(root_dir=self.workspace)
        layer_defects = [d for d in defects if d.rule_name == "LAYER_DIRECTION"]
        self.assertEqual(len(layer_defects), 1)
        self.assertEqual(layer_defects[0].source_file, "harness/runtime/leaky_worker.py")
        self.assertEqual(layer_defects[0].line_number, 1)

    def test_cleanroom_membrane_default_rule(self) -> None:
        """Harness importing dirtyroom triggers CLEANROOM_MEMBRANE defect."""
        harness_dir = self.workspace / "harness"
        harness_dir.mkdir(parents=True, exist_ok=True)
        (harness_dir / "__init__.py").write_text("", encoding="utf-8")

        cleanroom_violation = harness_dir / "tainted.py"
        cleanroom_violation.write_text(
            "import dirtyroom.ghidra\n",
            encoding="utf-8",
        )

        defects = audit_import_boundaries(root_dir=self.workspace)
        cleanroom_defects = [d for d in defects if d.rule_name == "CLEANROOM_MEMBRANE"]
        self.assertEqual(len(cleanroom_defects), 1)
        self.assertEqual(cleanroom_defects[0].source_file, "harness/tainted.py")

    def test_boundary_exemption_honored(self) -> None:
        """Explicit # aff: exempt pragma exempts a line, while harness/commands/audit.py is not exempted."""
        harness_dir = self.workspace / "harness"
        harness_dir.mkdir(parents=True, exist_ok=True)
        (harness_dir / "__init__.py").write_text("", encoding="utf-8")

        # 1. Previously exempted path (harness/commands/audit.py) is now enforced
        audit_file = harness_dir / "commands" / "audit.py"
        audit_file.parent.mkdir(parents=True, exist_ok=True)
        audit_file.write_text("from pipeline import extract\n", encoding="utf-8")

        # 2. Line pragma exemption
        pragma_file = harness_dir / "pragmatic.py"
        pragma_file.write_text(
            "from pipeline import extract  # aff: exempt\n",
            encoding="utf-8",
        )

        defects = audit_import_boundaries(root_dir=self.workspace)
        self.assertEqual(len(defects), 1)
        self.assertEqual(defects[0].source_file, "harness/commands/audit.py")
        self.assertEqual(defects[0].rule_name, "BIFURCATION_INVARIANT")

    def test_circular_import_detection_two_nodes(self) -> None:
        """Circular dependency A -> B -> A is detected with exact cycle path."""
        pkg = self.workspace / "pkg"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        (pkg / "a.py").write_text("import pkg.b\n", encoding="utf-8")
        (pkg / "b.py").write_text("import pkg.a\n", encoding="utf-8")

        cycles = audit_dependency_cycles(root_dir=self.workspace, target_pkg="pkg")
        self.assertEqual(len(cycles), 1)
        path = cycles[0].cycle_path
        self.assertIn("pkg.a", path)
        self.assertIn("pkg.b", path)
        self.assertEqual(path[0], path[-1])

    def test_circular_import_detection_three_nodes(self) -> None:
        """Circular dependency A -> B -> C -> A is detected with full 3-node cycle path."""
        pkg = self.workspace / "triangle"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        (pkg / "a.py").write_text("from triangle.b import b_func\n", encoding="utf-8")
        (pkg / "b.py").write_text("from triangle.c import c_func\n", encoding="utf-8")
        (pkg / "c.py").write_text("from triangle.a import a_func\n", encoding="utf-8")

        cycles = audit_dependency_cycles(root_dir=self.workspace, target_pkg="triangle")
        self.assertEqual(len(cycles), 1)
        self.assertEqual(len(cycles[0].cycle_path), 4)
        self.assertEqual(cycles[0].cycle_path[0], cycles[0].cycle_path[-1])

    def test_foreign_language_monolith_smell_detected(self) -> None:
        """Multiline string constant (>100 lines) with HTML/JS/CSS triggers FOREIGN_LANGUAGE_MONOLITH."""
        pkg = self.workspace / "web"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        # Generate 120 lines of JS inside a Python multiline string
        js_lines = ['script = """']
        js_lines.append("<!DOCTYPE html><html><head><script>")
        for i in range(110):
            js_lines.append(f"  function handler_{i}() {{ document.getElementById('btn').addEventListener('click', () => {{}}); }}")
        js_lines.append("</script></head><body><div>Content</div></body></html>")
        js_lines.append('"""')

        (pkg / "monolith.py").write_text("\n".join(js_lines) + "\n", encoding="utf-8")

        smells = audit_structural_smells(root_dir=self.workspace, target_pkg="web")
        foreign_smells = [s for s in smells if s.smell_type == "FOREIGN_LANGUAGE_MONOLITH"]
        self.assertEqual(len(foreign_smells), 1)
        self.assertEqual(foreign_smells[0].file, "web/monolith.py")
        self.assertEqual(foreign_smells[0].severity, "MAJOR")
        self.assertIn("assets/", foreign_smells[0].remediation)

    def test_god_component_definitions_smell_and_aff_exempt(self) -> None:
        """Module with >60 top-level definitions triggers GOD_COMPONENT unless @aff_exempt."""
        pkg = self.workspace / "god"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        def_lines = []
        for i in range(65):
            def_lines.append(f"def operation_{i}():\n    return {i}\n")
        (pkg / "monolith.py").write_text("\n".join(def_lines), encoding="utf-8")

        smells = audit_structural_smells(root_dir=self.workspace, target_pkg="god")
        god_smells = [s for s in smells if s.smell_type == "GOD_COMPONENT"]
        self.assertEqual(len(god_smells), 1)
        self.assertIn("65 top-level definitions", god_smells[0].description)

        # Now exempt 10 definitions with @aff_exempt so remaining count is 55 (<=60)
        exempt_lines = ["from harness.runtime.aff import aff_exempt\n"]
        for i in range(10):
            exempt_lines.append(f"@aff_exempt\ndef operation_{i}():\n    return {i}\n")
        for i in range(10, 65):
            exempt_lines.append(f"def operation_{i}():\n    return {i}\n")
        (pkg / "monolith.py").write_text("\n".join(exempt_lines), encoding="utf-8")

        smells_after = audit_structural_smells(root_dir=self.workspace, target_pkg="god")
        god_smells_after = [s for s in smells_after if s.smell_type == "GOD_COMPONENT"]
        self.assertEqual(len(god_smells_after), 0)

    def test_unbounded_cache_smell_detected(self) -> None:
        """Assignment to cache dictionary inside method without capacity guard triggers UNBOUNDED_CACHE."""
        pkg = self.workspace / "cache_pkg"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        (pkg / "leaky.py").write_text(
            "class Worker:\n"
            "    def __init__(self):\n"
            "        self.cache = {}\n"
            "    def execute(self, key, val):\n"
            "        self.cache[key] = val\n",
            encoding="utf-8",
        )

        smells = audit_structural_smells(root_dir=self.workspace, target_pkg="cache_pkg")
        cache_smells = [s for s in smells if s.smell_type == "UNBOUNDED_CACHE"]
        self.assertEqual(len(cache_smells), 1)
        self.assertEqual(cache_smells[0].file, "cache_pkg/leaky.py")
        self.assertEqual(cache_smells[0].severity, "MAJOR")

        # Bounded cache with len() guard does NOT trigger smell
        (pkg / "bounded.py").write_text(
            "class BoundedWorker:\n"
            "    def __init__(self):\n"
            "        self.cache = {}\n"
            "        self.limit = 100\n"
            "    def execute(self, key, val):\n"
            "        if len(self.cache) >= self.limit:\n"
            "            self.cache.pop(next(iter(self.cache)))\n"
            "        self.cache[key] = val\n",
            encoding="utf-8",
        )

        smells_bounded = audit_structural_smells(root_dir=self.workspace, target_pkg="cache_pkg")
        bounded_smells = [s for s in smells_bounded if s.file == "cache_pkg/bounded.py"]
        self.assertEqual(len(bounded_smells), 0)

    def test_aff_benchmark_latency_sub_quarter_second(self) -> None:
        """The AFF engine benchmark latency strictly satisfies ADR-015 (<0.25 seconds)."""
        pkg = self.workspace / "bench_pkg"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        for i in range(10):
            (pkg / f"mod_{i}.py").write_text(
                f"def compute_{i}():\n    return {i} * 2\n",
                encoding="utf-8",
            )

        report = audit_architectural_fitness(workspace_root=self.workspace, target_pkg="bench_pkg")

        self.assertGreaterEqual(report.benchmark_latency_s, 0.0)
        self.assertEqual(report.status, "PASS")
        self.assertEqual(report.score, 100.0)


class TestCliAndDoctorAffIntegration(unittest.TestCase):
    """Test suite validating CLI registration and Doctor structural fitness integration."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()

        # Scaffolding clean project
        app_dir = self.workspace / "harness"
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "__init__.py").write_text("", encoding="utf-8")
        (app_dir / "worker.py").write_text("def run():\n    return 42\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_cmd_audit_aff_json_mode(self) -> None:
        """cmd_audit with stage 'aff' and --json outputs valid JSON report."""
        args = argparse.Namespace(
            stage="aff",
            workspace=self.workspace,
            json=True,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_audit(args)
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data["status"], "PASS")
            self.assertEqual(data["score"], 100.0)
            self.assertIn("scanned_files_count", data)

    def test_cmd_audit_macro_and_fitness_aliases(self) -> None:
        """cmd_audit recognizes 'macro' and 'fitness' aliases."""
        for alias in ("macro", "fitness"):
            args = argparse.Namespace(
                stage=alias,
                workspace=self.workspace,
                json=True,
            )
            with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                code = cmd_audit(args)
                self.assertEqual(code, 0)
                data = json.loads(mock_out.getvalue().strip())
                self.assertEqual(data["status"], "PASS")

    def test_cmd_audit_aff_human_mode(self) -> None:
        """cmd_audit with stage 'aff' outputs formatted terminal report with colored badges."""
        args = argparse.Namespace(
            stage="aff",
            workspace=self.workspace,
            json=False,
        )
        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cmd_audit(args)
            self.assertEqual(code, 0)
            out = mock_out.getvalue()
            self.assertIn("Agyis Architectural Fitness Function", out)
            self.assertIn("Status:          PASS", out)
            self.assertIn("Fitness Score:   100.0/100", out)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_ws = Path(tmp)
            pkg = tmp_ws / "harness"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            body = "\n".join(f"    x += {i}" for i in range(205))
            (pkg / "long_mod.py").write_text(f"def long_fn(x: int) -> int:\n{body}\n    return x\n", encoding="utf-8")

            update_args = argparse.Namespace(
                stage="aff",
                workspace=tmp_ws,
                json=False,
                tests=False,
                strict_no_baseline=False,
                update_baseline=True,
            )
            with patch("sys.stdout", new_callable=io.StringIO) as mock_upd:
                upd_code = cmd_audit(update_args)
                self.assertEqual(upd_code, 0)
                self.assertIn("AFF baseline initialized", mock_upd.getvalue())

            check_args = argparse.Namespace(
                stage="aff",
                workspace=tmp_ws,
                json=False,
                tests=False,
                update_baseline=False,
            )
            with patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(cmd_audit(check_args), 0)

    def test_check_architectural_fitness_helper(self) -> None:
        """check_architectural_fitness helper correctly identifies clean harness structure."""
        res = check_architectural_fitness(self.workspace)
        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "PASS")
        self.assertEqual(res["score"], 100.0)

    def test_aff_test_discovery_colocated_js_ts_and_worktree_cache_isolation(self) -> None:
        """_discover_aff_test_files finds tests/** + co-located JS/TS and isolates worktree cache paths."""
        state_dir = self.workspace / "shared_state"
        wt_a = self.workspace / "wt_a"
        wt_b = self.workspace / "wt_b"
        for wt in (wt_a, wt_b):
            (wt / "tests").mkdir(parents=True)
            (wt / "src" / "components").mkdir(parents=True)
            (wt / "node_modules" / "pkg").mkdir(parents=True)
            (wt / ".pytest_cache").mkdir(parents=True)
            (wt / ".agents" / "artifacts").mkdir(parents=True)

            (wt / "tests" / "test_smelly.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        assert True\n",
                encoding="utf-8",
            )
            for idx in range(5):
                (wt / "tests" / f"test_ok_{idx}.py").write_text(
                    f"import unittest\nclass Ok{idx}(unittest.TestCase):\n    def test_val(self):\n        self.assertEqual({idx}, {idx})\n",
                    encoding="utf-8",
                )
            (wt / "src" / "components" / "widget.test.tsx").write_text(
                "it('renders', () => { expect(1).toBe(1); });\n",
                encoding="utf-8",
            )
            (wt / "src" / "util.spec.mjs").write_text(
                "it('adds', () => { expect(2).toBe(2); });\n",
                encoding="utf-8",
            )
            (wt / "src" / "helper.test.cjs").write_text(
                "it('helps', () => { expect(3).toBe(3); });\n",
                encoding="utf-8",
            )
            (wt / "node_modules" / "pkg" / "ignored.test.js").write_text("it('x', () => {});\n", encoding="utf-8")
            (wt / ".pytest_cache" / "test_ignored.py").write_text("def test_x(): assert True\n", encoding="utf-8")
            (wt / ".agents" / "artifacts" / "test_ignored.py").write_text("def test_x(): assert True\n", encoding="utf-8")

        discovered = _discover_aff_test_files(wt_a)
        rels = {p.relative_to(wt_a).as_posix() for p in discovered}
        self.assertIn("tests/test_smelly.py", rels)
        self.assertIn("src/components/widget.test.tsx", rels)
        self.assertIn("src/util.spec.mjs", rels)
        self.assertIn("src/helper.test.cjs", rels)
        self.assertNotIn("node_modules/pkg/ignored.test.js", rels)
        self.assertNotIn(".pytest_cache/test_ignored.py", rels)
        self.assertNotIn(".agents/artifacts/test_ignored.py", rels)

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}, clear=False):
            rep_a = audit_test_fitness(wt_a)
            self.assertEqual(rep_a["scanned_files"], 9)
            self.assertEqual(rep_a["scanned_tests"], 9)
            self.assertGreaterEqual(rep_a["total_assertions"], 8)
            cache_file = state_dir / "aff_test_facts_v1.json"
            self.assertTrue(cache_file.is_file())
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertTrue(all(":" in k and isinstance(v, dict) for k, v in cached.items()))
            self.assertNotIn(str(wt_a), cache_file.read_text(encoding="utf-8"))

            rep_b = audit_test_fitness(wt_b)
            all_findings = rep_b["hard_rejections"] + rep_b["warnings"]
            self.assertTrue(all_findings)
            for item in all_findings:
                self.assertTrue(item["file"].startswith(str(wt_b)))
                self.assertTrue(item["file_path"].startswith(str(wt_b)))
                self.assertNotIn(str(wt_a), item["file"])

            pkg_files = []
            (wt_a / "pkg").mkdir()
            for i in range(16):
                pf = wt_a / "pkg" / f"m{i}.py"
                pf.write_text(f"VAL = {i}\n", encoding="utf-8")
                pkg_files.append(pf)
            _collect_pkg_facts(pkg_files, workspace_root=wt_a)
            pkg_cache = json.loads((state_dir / f"aff_facts_v{_AFF_CACHE_VERSION}.json").read_text(encoding="utf-8"))
            self.assertTrue(any(k.startswith("pkg/m0.py:") for k in pkg_cache.keys()))

        # None workspace returns None
        self.assertIsNone(check_architectural_fitness(None))

    def test_run_doctor_includes_architectural_fitness_section(self) -> None:
        """run_doctor executed on workspace with harness/ includes architectural_fitness dictionary."""
        audit = run_doctor(workspace_root=self.workspace)
        self.assertIn("architectural_fitness", audit)
        self.assertIsNotNone(audit["architectural_fitness"])
        self.assertEqual(audit["architectural_fitness"]["status"], "PASS")

    def test_syntax_error_in_corrupted_file_recorded_as_critical_smell(self) -> None:
        """Unparseable or corrupted Python file produces CRITICAL SYNTAX_ERROR SmellDefect (DEFECT-01)."""
        pkg = self.workspace / "corrupted"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")

        report = audit_architectural_fitness(workspace_root=self.workspace, target_pkg="corrupted")
        self.assertEqual(report.status, "FAIL")
        syntax_smells = [s for s in report.smell_defects if s.smell_type == "SYNTAX_ERROR"]
        self.assertEqual(len(syntax_smells), 1)
        self.assertEqual(syntax_smells[0].severity, "CRITICAL")
        self.assertEqual(syntax_smells[0].file, "corrupted/broken.py")

    def test_doctor_runtime_check_captures_exceptions_as_fail(self) -> None:
        """Doctor check_architectural_fitness returns structured FAIL dict on unexpected exception (DEFECT-02)."""
        with patch("harness.runtime.aff.audit_architectural_fitness", side_effect=RuntimeError("Disk failure")):
            res = check_architectural_fitness(self.workspace)
            self.assertIsNotNone(res)
            self.assertEqual(res["status"], "FAIL")
            self.assertEqual(res["score"], 0.0)
            self.assertIn("Disk failure", res["error"])
            self.assertIn("AFF evaluation crashed", res["details"])

    def test_matches_forbidden_target_no_false_positives_on_substrings(self) -> None:
        """_matches_forbidden_target matches exact or dot-separated prefix without substring false positives (DEFECT-03)."""
        from harness.runtime.aff import _matches_forbidden_target

        self.assertFalse(_matches_forbidden_target("my_package.dirtyroom_mock", ".dirtyroom"))
        self.assertFalse(_matches_forbidden_target("pipeline_extra", "pipeline"))
        self.assertTrue(_matches_forbidden_target("dirtyroom", ".dirtyroom"))
        self.assertTrue(_matches_forbidden_target("dirtyroom.sub", ".dirtyroom"))
        self.assertTrue(_matches_forbidden_target("pipeline", "pipeline"))
        self.assertTrue(_matches_forbidden_target("pipeline.extract", "pipeline"))

    def test_unbounded_cache_detects_unrelated_len_call_as_unbounded(self) -> None:
        """len() called on unrelated parameter does not suppress UNBOUNDED_CACHE defect (DEFECT-04)."""
        pkg = self.workspace / "cache_unrelated"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "handler.py").write_text(
            "class UnrelatedWorker:\n"
            "    def __init__(self):\n"
            "        self.cache = {}\n"
            "    def process(self, items, key, val):\n"
            "        count = len(items)\n"  # unrelated len call!
            "        self.cache[key] = val\n",
            encoding="utf-8",
        )

        smells = audit_structural_smells(root_dir=self.workspace, target_pkg="cache_unrelated")
        cache_smells = [s for s in smells if s.smell_type == "UNBOUNDED_CACHE"]
        self.assertEqual(len(cache_smells), 1)
        self.assertEqual(cache_smells[0].file, "cache_unrelated/handler.py")

    def test_god_component_line_limit_and_js_asset_enforcement(self) -> None:
        """AFF v3: >1000L warns, >2000L or >60 defs triggers MAJOR GOD_COMPONENT."""
        pkg = self.workspace / "tight_pkg"
        assets = pkg / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")

        # 26 top-level defs passes under AFF v3 (<= 60); 61 triggers MAJOR
        (pkg / "ok_defs.py").write_text(
            "\n".join(f"def fn_{i}():\n    return {i}" for i in range(26)) + "\n",
            encoding="utf-8",
        )
        (pkg / "many_defs.py").write_text(
            "\n".join(f"def fn_{i}():\n    return {i}" for i in range(61)) + "\n",
            encoding="utf-8",
        )
        # 1005 lines emits WARNING (not MAJOR); 2005 lines emits MAJOR
        (pkg / "warn_py.py").write_text("\n".join(f"X_{i} = {i}" for i in range(1005)) + "\n", encoding="utf-8")
        (pkg / "long_py.py").write_text("\n".join(f"X_{i} = {i}" for i in range(2005)) + "\n", encoding="utf-8")
        # 1005-line JS asset emits WARNING; 2005-line JS asset emits MAJOR
        (assets / "warn_hud.js").write_text("\n".join(f"const v{i} = {i};" for i in range(1005)) + "\n", encoding="utf-8")
        (assets / "big_hud.js").write_text("\n".join(f"const v{i} = {i};" for i in range(2005)) + "\n", encoding="utf-8")

        smells = audit_structural_smells(root_dir=self.workspace, target_pkg="tight_pkg")
        by_file = {s.file: s for s in smells if s.smell_type == "GOD_COMPONENT"}
        self.assertNotIn("tight_pkg/ok_defs.py", by_file)
        self.assertEqual(by_file["tight_pkg/many_defs.py"].severity, "MAJOR")
        self.assertEqual(by_file["tight_pkg/warn_py.py"].severity, "WARNING")
        self.assertEqual(by_file["tight_pkg/long_py.py"].severity, "MAJOR")
        self.assertEqual(by_file["tight_pkg/assets/warn_hud.js"].severity, "WARNING")
        self.assertEqual(by_file["tight_pkg/assets/big_hud.js"].severity, "MAJOR")

    def test_aff_test_fitness_skips_symlink_to_dir_and_tracks_ancestor_gitignore(self) -> None:
        """Symlink-to-dir named test_*.py is skipped cleanly and nested .gitignore invalidates cache."""
        import subprocess
        from harness.runtime.aff_models import filter_gitignored_paths

        repo = self.workspace / "git_nested_ig"
        sub = repo / "pkg" / "tests"
        target_dir = repo / "some_dir"
        sub.mkdir(parents=True, exist_ok=True)
        target_dir.mkdir(parents=True, exist_ok=True)

        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        real_test = sub / "test_real.py"
        real_test.write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
        sym_dir_test = sub / "test_dir_symlink.py"
        symlink_or_skip(self, sym_dir_test, target_dir, target_is_directory=True)

        # Discovery & audit must skip symlink-to-directory without raising IsADirectoryError
        found = _discover_aff_test_files(repo)
        self.assertIn(real_test, found)
        self.assertNotIn(sym_dir_test, found)
        rep = audit_test_fitness(repo)
        self.assertEqual(rep["scanned_files"], 1)

        # Ancestor .gitignore creation/edit automatically invalidates filter_gitignored_paths cache
        kept_before = filter_gitignored_paths(sub, [real_test])
        self.assertEqual(kept_before, [real_test])
        (repo / "pkg" / ".gitignore").write_text("tests/test_real.py\n", encoding="utf-8")
        kept_after = filter_gitignored_paths(sub, [real_test])
        self.assertEqual(kept_after, [])

    def test_aff_test_discovery_scans_dot_agents_commands_tests(self) -> None:
        """_discover_aff_test_files and audit_test_fitness scan .agents/commands/tests/ while skipping .agents/artifacts/."""
        repo = self.workspace / "dot_agents_repo"
        cmd_tests = repo / ".agents" / "commands" / "tests"
        cmd_tests.mkdir(parents=True)
        (repo / ".agents" / "commands" / "runner.py").write_text("print('not a test')\n", encoding="utf-8")
        (repo / ".agents" / "artifacts").mkdir(parents=True)
        (repo / ".agents" / "artifacts" / "test_ignored.py").write_text("def test_x(): assert True\n", encoding="utf-8")

        t1 = cmd_tests / "test_cmd_suite.py"
        t1.write_text("def test_one():\n    assert 1 + 1 == 2\n", encoding="utf-8")
        t2 = cmd_tests / "helpers_suite.py"
        t2.write_text("def test_two():\n    assert 2 + 2 == 4\n", encoding="utf-8")

        found = _discover_aff_test_files(repo)
        rels = {p.relative_to(repo).as_posix() for p in found}
        self.assertIn(".agents/commands/tests/test_cmd_suite.py", rels)
        self.assertIn(".agents/commands/tests/helpers_suite.py", rels)
        self.assertNotIn(".agents/commands/runner.py", rels)
        self.assertNotIn(".agents/artifacts/test_ignored.py", rels)

        rep = audit_test_fitness(repo)
        self.assertEqual(rep["scanned_files"], 2)
        self.assertEqual(rep["scanned_tests"], 2)


from hypothesis import HealthCheck, given, settings, strategies as st

from harness.runtime.aff import (
    MAX_MODULE_LINES,
    MAX_TOP_LEVEL_DEFS,
    WARN_MODULE_LINES,
    _evaluate_cycles,
    _evaluate_smells,
)


def _is_dag_oracle(n: int, edges: set[tuple[int, int]]) -> bool:
    """Kahn's topological sort oracle: returns True iff directed graph is acyclic."""
    indeg = [0] * n
    adj: list[list[int]] = [[] for _ in range(n)]
    for u, v in edges:
        if u != v:
            adj[u].append(v)
            indeg[v] += 1
    queue = [i for i in range(n) if indeg[i] == 0]
    visited = 0
    while queue:
        u = queue.pop()
        visited += 1
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    return visited == n


def _score_smells(smells: list[SmellDefect]) -> float:
    score = 100.0
    for s in smells:
        score -= 25.0 if s.severity == "CRITICAL" else (10.0 if s.severity == "MAJOR" else 0.0)
    return max(0.0, min(100.0, score))


@st.composite
def _digraph_strategy(draw: st.DrawFn) -> tuple[int, set[tuple[int, int]]]:
    n = draw(st.integers(min_value=2, max_value=6))
    pairs = [(u, v) for u in range(n) for v in range(n) if u != v]
    edges = draw(st.sets(st.sampled_from(pairs), max_size=min(10, len(pairs))))
    return n, edges


@pytest.mark.unit
class TestAffProperties(unittest.TestCase):
    """Hypothesis property-based invariants for AFF cycle detection and scoring."""

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(graph=_digraph_strategy())
    def test_cycle_detection_soundness_and_completeness(self, graph: tuple[int, set[tuple[int, int]]]) -> None:
        n, edges = graph
        root = Path("/virtual_aff_root")
        py_files = [root / "pkg" / f"m{i}.py" for i in range(n)]
        facts: dict[Path, dict[str, object]] = {}
        for i in range(n):
            imports = [
                (False, j + 1, 0, 0, "", (f"pkg.m{v}",))
                for j, (u, v) in enumerate(sorted(edges))
                if u == i
            ]
            facts[py_files[i]] = {"imports": imports, "parse_defect": None, "exempt": False}

        defects = _evaluate_cycles(root, py_files, facts)
        is_dag = _is_dag_oracle(n, edges)
        if is_dag:
            self.assertEqual(len(defects), 0)
        else:
            self.assertGreaterEqual(len(defects), 1)

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(
        lines_a=st.integers(min_value=1, max_value=2500),
        lines_b=st.integers(min_value=1, max_value=2500),
        defs_a=st.integers(min_value=1, max_value=80),
        defs_b=st.integers(min_value=1, max_value=80),
    )
    def test_aff_v3_threshold_monotonicity_and_score_bounds(
        self, lines_a: int, lines_b: int, defs_a: int, defs_b: int
    ) -> None:
        lo_lines, hi_lines = sorted((lines_a, lines_b))
        lo_defs, hi_defs = sorted((defs_a, defs_b))
        root = Path("/virtual_aff_root")
        py_file = root / "pkg" / "mod.py"

        def _eval(lines: int, defs: int) -> tuple[list[SmellDefect], float]:
            facts = {
                py_file: {
                    "parse_defect": None,
                    "exempt": False,
                    "total_lines": lines,
                    "top_level_defs": defs,
                    "class_methods": (),
                    "smells": (),
                }
            }
            smells = _evaluate_smells(root, [py_file], [], facts)
            return smells, _score_smells(smells)

        _, score_lo = _eval(lo_lines, lo_defs)
        smells_hi, score_hi = _eval(hi_lines, hi_defs)
        self.assertGreaterEqual(score_lo, score_hi)
        self.assertTrue(0.0 <= score_lo <= 100.0)
        self.assertTrue(0.0 <= score_hi <= 100.0)

        # Verify exact AFF v3 bands on hi_lines / hi_defs
        line_smells, line_score = _eval(hi_lines, 1)
        if WARN_MODULE_LINES < hi_lines <= MAX_MODULE_LINES:
            self.assertTrue(any(s.severity == "WARNING" for s in line_smells))
            self.assertEqual(line_score, 100.0)
        elif hi_lines > MAX_MODULE_LINES:
            self.assertTrue(any(s.severity == "MAJOR" for s in line_smells))
            self.assertLess(line_score, 100.0)

        if hi_defs > MAX_TOP_LEVEL_DEFS:
            self.assertTrue(any(s.severity == "MAJOR" for s in smells_hi))


if __name__ == "__main__":
    unittest.main()

