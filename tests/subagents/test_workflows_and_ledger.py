# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Issue #91 run_workflow templates and barrier ledger."""

from __future__ import annotations

import argparse
import ast
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import pytest

from harness.commands.workflow import cmd_workflow
from harness.workflows import (
    MANIFEST_REL_PATH,
    SCHEMA_VERSION,
    create_manifest,
    evaluate_barrier,
    list_workflows,
    load_manifest,
    load_workflow_source,
    manifest_path,
    render_workflow,
    save_manifest_atomic,
    update_task_status,
    validate_disjoint_ownership,
    validate_manifest,
    validate_task_dag,
)

pytestmark = pytest.mark.unit


def _sample_phases() -> list[dict]:
    return [
        {
            "name": "Phase 1",
            "barrier": "all_pass",
            "tasks": [
                {
                    "task_id": "t_a",
                    "role": "Investigator A",
                    "depends_on": [],
                    "owned_files": ["harness/a.py"],
                },
                {
                    "task_id": "t_b",
                    "role": "Investigator B",
                    "depends_on": [],
                    "owned_files": ["harness/b.py"],
                },
            ],
        },
        {
            "name": "Phase 2",
            "barrier": "all_pass",
            "tasks": [
                {
                    "task_id": "t_synth",
                    "role": "Synthesizer",
                    "depends_on": ["t_a", "t_b"],
                    "owned_files": ["harness/c.py"],
                },
            ],
        },
    ]


class TestWorkflowTemplatesAndCatalog(unittest.TestCase):
    """Validates externalized .py.tmpl assets, AST compilation, and renderer."""

    def test_assets_use_tmpl_extension_only(self) -> None:
        assets_dir = Path(__file__).resolve().parents[2] / "harness" / "workflows" / "assets"
        py_files = sorted(p.name for p in assets_dir.glob("*.py"))
        tmpl_files = sorted(p.name for p in assets_dir.glob("*.py.tmpl"))
        self.assertEqual(py_files, ["__init__.py"])
        self.assertEqual(
            tmpl_files,
            [
                "boost_tournament.py.tmpl",
                "cleanroom_4vec_audit.py.tmpl",
                "re_triage_fanout.py.tmpl",
            ],
        )

    def test_all_templates_compile_with_top_level_await(self) -> None:
        workflows = list_workflows()
        self.assertEqual(len(workflows), 3)
        for wf in workflows:
            name = wf["name"]
            src = load_workflow_source(name)
            code = compile(src, f"{name}.py", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            self.assertIsNotNone(code)
            with self.assertRaises(SyntaxError):
                compile(src, f"{name}.py", "exec")

            tree = ast.parse(src, filename=f"{name}.py", type_comments=False)
            imported = {
                alias.name.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            } | {
                (node.module or "").split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
            }
            self.assertEqual(imported, {"json"}, f"Unexpected imports in {name}: {imported}")

    def test_template_role_and_workspace_contracts(self) -> None:
        re_src = load_workflow_source("re_triage_fanout")
        self.assertIn('type_name="self"', re_src)
        self.assertIn('workspace="inherit"', re_src)
        self.assertIn('model="flash"', re_src)
        self.assertIn('phase("RE Triage Fan-Out")', re_src)

        audit_src = load_workflow_source("cleanroom_4vec_audit")
        self.assertIn("[AGYIS-ROLE: auditor]", audit_src)
        self.assertIn('workspace="inherit"', audit_src)
        for vector in ("spec_fidelity", "behavior_parity", "cleanroom_membrane", "anti_synthetic_tests"):
            self.assertIn(f'"{vector}"', audit_src)

        boost_src = load_workflow_source("boost_tournament")
        self.assertIn('workspace="share"', boost_src)
        self.assertIn("unified_diff", boost_src)
        self.assertIn("test_exit_code", boost_src)
        self.assertIn("[AGYIS-ROLE: reviewer]", boost_src)

    def test_render_workflow_in_memory_and_to_disk_and_symlink_reject(self) -> None:
        mem = render_workflow("re_triage_fanout")
        self.assertFalse(mem["written"])
        self.assertIn("re_triage_fanout", mem["source"])

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out" / "triage.py"
            disk = render_workflow("re_triage_fanout", out_path=out)
            self.assertTrue(disk["written"])
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_text(encoding="utf-8"), mem["source"])

            victim = Path(tmp) / "victim.py"
            victim.write_text("# keep\n", encoding="utf-8")
            link = Path(tmp) / "link.py"
            link.symlink_to(victim)
            with self.assertRaises(OSError):
                render_workflow("boost_tournament", out_path=link)
            self.assertEqual(victim.read_text(encoding="utf-8"), "# keep\n")

        with self.assertRaises(KeyError):
            load_workflow_source("does_not_exist")


class TestBarrierLedgerAndValidation(unittest.TestCase):
    """Validates atomic manifest persistence, barriers, DAG, and disjoint ownership."""

    def test_create_update_and_barrier_progression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            created = create_manifest(
                ws,
                workflow_id="wf_001",
                template="re_triage_fanout",
                phases=_sample_phases(),
                root_conversation_id="conv-root",
            )
            self.assertEqual(created["schema_version"], SCHEMA_VERSION)
            self.assertTrue(manifest_path(ws).is_file())
            self.assertEqual(manifest_path(ws), ws / MANIFEST_REL_PATH)
            self.assertEqual(evaluate_barrier(created["phases"][0]), "waiting")

            m1 = update_task_status(ws, "t_a", "running", conversation_id="conv-a")
            self.assertEqual(m1["status"], "running")
            self.assertEqual(m1["phases"][0]["status"], "running")
            self.assertEqual(evaluate_barrier(m1["phases"][0]), "waiting")

            update_task_status(ws, "t_a", "completed", artifact_path="scratch/a.json")
            m2 = update_task_status(ws, "t_b", "skipped")
            self.assertEqual(evaluate_barrier(m2["phases"][0]), "passed")
            self.assertEqual(m2["phases"][0]["status"], "completed")
            self.assertEqual(m2["status"], "running")

            m3 = update_task_status(ws, "t_synth", "completed")
            self.assertEqual(m3["status"], "completed")
            self.assertEqual(load_manifest(ws)["phases"][0]["tasks"][0]["artifact_path"], "scratch/a.json")

            m4 = update_task_status(ws, "t_b", "failed", error="timeout")
            self.assertEqual(evaluate_barrier(m4["phases"][0]), "failed")
            self.assertEqual(m4["phases"][0]["status"], "failed")
            self.assertEqual(m4["status"], "failed")

            with self.assertRaises(KeyError):
                update_task_status(ws, "nonexistent", "completed")
            with self.assertRaises(ValueError):
                update_task_status(ws, "t_a", "bogus")

    def test_save_manifest_rejects_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            target = ws / "outside.json"
            target.write_text('{"untouched": true}\n', encoding="utf-8")
            mp = manifest_path(ws)
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.symlink_to(target)
            with self.assertRaises(OSError):
                save_manifest_atomic(ws, {"schema_version": 1, "status": "pending", "phases": []})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"untouched": True})

    def test_dag_validation_rejects_cycles_duplicates_and_dangling(self) -> None:
        valid = {"schema_version": 1, "status": "pending", "phases": _sample_phases()}
        ok, errs = validate_task_dag(valid)
        self.assertTrue(ok, errs)

        cyclic = {
            "phases": [
                {
                    "name": "Cycle",
                    "tasks": [
                        {"task_id": "a", "depends_on": ["b"]},
                        {"task_id": "b", "depends_on": ["c"]},
                        {"task_id": "c", "depends_on": ["a"]},
                    ],
                }
            ]
        }
        ok, errs = validate_task_dag(cyclic)
        self.assertFalse(ok)
        self.assertTrue(any("cycle" in e for e in errs))

        self_cycle = {"phases": [{"name": "Self", "tasks": [{"task_id": "a", "depends_on": ["a"]}]}]}
        ok, errs = validate_task_dag(self_cycle)
        self.assertFalse(ok)
        self.assertTrue(any("cycle" in e for e in errs))

        dangling = {"phases": [{"name": "D", "tasks": [{"task_id": "a", "depends_on": ["missing"]}]}]}
        ok, errs = validate_task_dag(dangling)
        self.assertFalse(ok)
        self.assertTrue(any("dangling" in e for e in errs))

        dup = {
            "phases": [
                {"name": "P1", "tasks": [{"task_id": "same", "depends_on": []}]},
                {"name": "P2", "tasks": [{"task_id": "same", "depends_on": []}]},
            ]
        }
        ok, errs = validate_task_dag(dup)
        self.assertFalse(ok)
        self.assertTrue(any("duplicate" in e for e in errs))

    def test_disjoint_ownership_validation(self) -> None:
        disjoint = {
            "name": "Parallel",
            "tasks": [
                {"task_id": "t1", "owned_files": ["./harness/a.py", "harness/a.py"]},
                {"task_id": "t2", "owned_files": ["harness/b.py"]},
            ],
        }
        ok, errs = validate_disjoint_ownership(disjoint)
        self.assertTrue(ok, errs)

        overlapping = {
            "name": "Parallel",
            "tasks": [
                {"task_id": "t1", "owned_files": ["./harness/sub/../shared.py"]},
                {"task_id": "t2", "owned_files": ["harness/shared.py"]},
            ],
        }
        ok, errs = validate_disjoint_ownership(overlapping)
        self.assertFalse(ok)
        self.assertTrue(any("overlapping" in e and "harness/shared.py" in e for e in errs))

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                create_manifest(Path(tmp), "wf_bad", "re_triage_fanout", [overlapping])

    def test_validate_manifest_full_check(self) -> None:
        bad = {"schema_version": 99, "status": "weird", "phases": []}
        ok, errs = validate_manifest(bad)
        self.assertFalse(ok)
        self.assertEqual(len(errs), 2)


class TestWorkflowCliCommand(unittest.TestCase):
    """Validates cmd_workflow dispatch for list, render, status, and validate-manifest."""

    def _run_cli(self, **kwargs) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_workflow(argparse.Namespace(**kwargs))
        return rc, buf.getvalue()

    def test_list_and_render_cli(self) -> None:
        rc, out = self._run_cli(workflow_command="list", json=True)
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["count"], 3)

        rc, out = self._run_cli(workflow_command="list", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("cleanroom_4vec_audit", out)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "audit.py"
            rc, out = self._run_cli(
                workflow_command="render",
                name="cleanroom_4vec_audit",
                out=str(dest),
                json=True,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(dest.is_file())
            self.assertTrue(json.loads(out)["written"])

        rc, out = self._run_cli(workflow_command="render", name="nope", out=None, json=True)
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["ok"])

    def test_status_and_validate_manifest_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            rc, out = self._run_cli(workflow_command="status", workspace=str(ws), json=True)
            self.assertEqual(rc, 1)
            self.assertFalse(json.loads(out)["exists"])

            create_manifest(ws, "wf_cli", "boost_tournament", _sample_phases())
            rc, out = self._run_cli(workflow_command="status", workspace=str(ws), json=True)
            self.assertEqual(rc, 0)
            st = json.loads(out)
            self.assertEqual(st["workflow_id"], "wf_cli")
            self.assertEqual(st["phases"][0]["barrier"], "waiting")

            rc, out = self._run_cli(
                workflow_command="validate-manifest",
                path=None,
                workspace=str(ws),
                json=True,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out)["valid"])

            bad_file = ws / "bad_manifest.json"
            bad_file.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "status": "pending",
                        "phases": [
                            {
                                "name": "Bad",
                                "tasks": [
                                    {"task_id": "x", "depends_on": ["y"], "owned_files": ["a.py"]},
                                    {"task_id": "y", "depends_on": ["x"], "owned_files": ["a.py"]},
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            rc, out = self._run_cli(
                workflow_command="validate-manifest",
                path=str(bad_file),
                workspace=str(ws),
                json=True,
            )
            self.assertEqual(rc, 1)
            payload = json.loads(out)
            self.assertFalse(payload["valid"])
            self.assertGreaterEqual(len(payload["errors"]), 2)


if __name__ == "__main__":
    unittest.main()
