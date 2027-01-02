# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for fleet manifest (0600 permissions, virtual targets) and WAL jobs.db."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from harness.cli import main as cli_main
from harness.fleet.jobs_db import (
    VALID_HARVEST_VERDICTS,
    FleetJobsDB,
    is_terminal_status,
    load_jobs_schema_sql,
    resolve_jobs_db_path,
)
from harness.fleet.manifest import (
    FleetManifest,
    FleetManifestError,
    FleetNode,
    VirtualTarget,
    init_manifest,
    load_manifest,
    manifest_from_dict,
    parse_node_spec,
    resolve_manifest_path,
    save_manifest,
)
from harness.policy.models import AgyisPolicy, FleetPolicy
import pytest

pytestmark = pytest.mark.unit


class TestFleetManifest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._orig_manifest_env = os.environ.get("AGYIS_FLEET_MANIFEST")
        os.environ.pop("AGYIS_FLEET_MANIFEST", None)

    def tearDown(self) -> None:
        if self._orig_manifest_env is None:
            os.environ.pop("AGYIS_FLEET_MANIFEST", None)
        else:
            os.environ["AGYIS_FLEET_MANIFEST"] = self._orig_manifest_env
        self.tmp.cleanup()

    def test_init_manifest_enforces_0600_and_virtual_targets(self) -> None:
        target = self.root / "cfg" / "fleet.json"
        saved_path, manifest = init_manifest(
            manifest_path=target,
            anchor_alias="anchor-box",
            repo_roots=[str(self.root / "repo")],
            node_specs=[
                "gpu-worker=dev@gpu.example.test:compute:cuda,ram_64gb",
                "handheld-1=dev@deck.example.test:handheld:vulkan",
            ],
            include_virtual=True,
        )
        self.assertEqual(saved_path, target.resolve())
        self.assertTrue(target.is_file())
        if os.name == "posix":
            file_mode = stat.S_IMODE(target.stat().st_mode)
            self.assertEqual(file_mode, 0o600)

        reloaded = load_manifest(target)
        self.assertEqual(reloaded.anchor, "anchor-box")
        self.assertEqual(len(reloaded.nodes), 3)
        gpu = reloaded.get_node("gpu-worker")
        self.assertIsNotNone(gpu)
        assert gpu is not None
        self.assertEqual(gpu.ssh_host, "dev@gpu.example.test")
        self.assertEqual(gpu.role, "compute")
        self.assertEqual(gpu.hardware_tags, ("cuda", "ram_64gb"))

        v_ids = {vt.target_id for vt in reloaded.virtual_targets}
        self.assertEqual(
            v_ids,
            {"cloud:remote-agent", "cloud:gemini-api", "storage:rclone", "compute:colab-mcp"},
        )

    def test_init_manifest_refuses_overwrite_without_flag(self) -> None:
        target = self.root / "fleet.json"
        init_manifest(manifest_path=target, anchor_alias="anchor-1")
        with self.assertRaises(FileExistsError):
            init_manifest(manifest_path=target, anchor_alias="anchor-2", overwrite=False)
        _, replaced = init_manifest(manifest_path=target, anchor_alias="anchor-2", overwrite=True)
        self.assertEqual(replaced.anchor, "anchor-2")

    def test_manifest_path_resolution_precedence(self) -> None:
        policy_path = str(self.root / "from_policy.json")
        env_path = str(self.root / "from_env.json")
        explicit_path = self.root / "from_arg.json"
        policy = AgyisPolicy(fleet=FleetPolicy(manifest_path=policy_path))

        self.assertEqual(resolve_manifest_path(policy=policy), Path(policy_path).resolve())
        os.environ["AGYIS_FLEET_MANIFEST"] = env_path
        self.assertEqual(resolve_manifest_path(policy=policy), Path(env_path).resolve())
        self.assertEqual(
            resolve_manifest_path(explicit_path, policy=policy),
            explicit_path.resolve(),
        )

    def test_manifest_validation_rejects_invalid_entries(self) -> None:
        with self.assertRaises(FleetManifestError):
            parse_node_spec("missing-equals")
        with self.assertRaises(FleetManifestError):
            manifest_from_dict(
                {
                    "schema_version": 1,
                    "nodes": [
                        {"alias": "dup", "ssh_host": "a.example.test"},
                        {"alias": "dup", "ssh_host": "b.example.test"},
                    ],
                }
            )
        with self.assertRaises(FleetManifestError):
            manifest_from_dict(
                {
                    "schema_version": 1,
                    "nodes": [{"alias": "badport", "ssh_host": "a.example.test", "agentapi_port": 70000}],
                }
            )
        with self.assertRaises(FleetManifestError):
            manifest_from_dict(
                {
                    "schema_version": 1,
                    "virtual_targets": [{"target_id": "invalid-no-colon", "kind": "cloud"}],
                }
            )

    def test_save_manifest_roundtrip_and_cli_init(self) -> None:
        target = self.root / "cli_fleet.json"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(
                [
                    "fleet",
                    "init",
                    "--manifest",
                    str(target),
                    "--anchor",
                    "local-anchor",
                    "--node",
                    "build-1=ci@build.example.test:worker:ram_64gb",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "0600")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

        mf = FleetManifest(
            anchor="local-anchor",
            nodes=[FleetNode(alias="local-anchor", ssh_host="localhost", role="anchor", is_local=True)],
            virtual_targets=[
                VirtualTarget(
                    target_id="compute:colab-mcp",
                    kind="compute",
                    surface="colab-mcp",
                    capabilities=("gpu", "tpu"),
                    enabled=True,
                )
            ],
        )
        saved = save_manifest(mf, self.root / "saved.json")
        loaded = load_manifest(saved)
        self.assertEqual(loaded.get_virtual_target("compute:colab-mcp").enabled, True)  # type: ignore[union-attr]


class TestFleetJobsDB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._orig_db_env = os.environ.get("AGYIS_FLEET_JOBS_DB")
        os.environ.pop("AGYIS_FLEET_JOBS_DB", None)

    def tearDown(self) -> None:
        if self._orig_db_env is None:
            os.environ.pop("AGYIS_FLEET_JOBS_DB", None)
        else:
            os.environ["AGYIS_FLEET_JOBS_DB"] = self._orig_db_env
        self.tmp.cleanup()

    def test_externalized_schema_loads_and_enables_wal(self) -> None:
        sql = load_jobs_schema_sql()
        self.assertIn("CREATE TABLE IF NOT EXISTS fleet_jobs", sql)
        self.assertIn("parent_group_id", sql)
        self.assertIn("environment_id", sql)

        db_file = self.root / "fleet" / "jobs.db"
        os.environ["AGYIS_FLEET_JOBS_DB"] = str(db_file)
        self.assertEqual(resolve_jobs_db_path(), db_file.resolve())

        db = FleetJobsDB()
        with contextlib.closing(sqlite3.connect(db.db_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")

    def test_job_lifecycle_group_barrier_and_filters(self) -> None:
        db = FleetJobsDB(self.root / "jobs.db")
        j1 = db.create_job(
            ring="ring3",
            target="worker-1",
            mode="headless",
            status="running",
            prompt_summary="Run unit suite on worker-1",
            parent_group_id="grp_alpha",
            result={"phase": "start"},
        )
        j2 = db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity-preview-09-2026",
            mode="cloud_4b",
            status="running",
            prompt_summary="Run overnight cloud audit",
            parent_group_id="grp_alpha",
            environment_id="env_warm_001",
            token_budget=150000,
        )
        self.assertTrue(j1["job_id"].startswith("flt_"))
        self.assertEqual(j2["token_budget"], 150000)
        self.assertFalse(db.get_group_summary("grp_alpha")["all_terminal"])

        updated_1 = db.update_job(j1["job_id"], status="completed", result={"ok": True})
        updated_2 = db.update_job(
            j2["job_id"],
            status="completed",
            branch_or_pr="cloud/audit-fix",
            tokens_used=42000,
            result={"pr": 99},
        )
        assert updated_1 is not None and updated_2 is not None
        self.assertEqual(updated_1["result"], {"ok": True})
        self.assertEqual(updated_2["branch_or_pr"], "cloud/audit-fix")
        self.assertEqual(updated_2["tokens_used"], 42000)

        summary = db.get_group_summary("grp_alpha")
        self.assertTrue(summary["all_terminal"])
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["counts"].get("completed"), 2)
        self.assertEqual(summary["tokens_used"], 42000)

        cloud_only = db.list_jobs(ring="ring4b")
        self.assertEqual([j["job_id"] for j in cloud_only], [j2["job_id"]])
        self.assertTrue(is_terminal_status("completed"))
        self.assertFalse(is_terminal_status("running"))

        with self.assertRaises(ValueError):
            db.create_job(ring="ring9", target="x", mode="headless")


class TestFleetJobsDBHarvestPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobs.db"
        self.db = FleetJobsDB(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_record_harvest_verdict_pass_and_fail_persists_cleanly(self) -> None:
        self.assertEqual(VALID_HARVEST_VERDICTS, frozenset({"PASS", "FAIL"}))
        job = self.db.create_job(
            ring="ring4b",
            target="cloud:gemini-api:antigravity",
            mode="cloud_4b",
            status="running",
            branch_or_pr="cloud/fix-1",
            result={"remote_job_id": "rem_123", "extra": 42},
        )

        updated_pass = self.db.record_harvest_verdict(
            job["job_id"],
            gate2_verdict="pass",
            ledger_path=self.root / "ledger_pass.md",
            harvested_at="2026-12-26T19:00:00Z",
        )
        assert updated_pass is not None
        self.assertEqual(updated_pass["status"], "completed")
        self.assertEqual(updated_pass["result"]["remote_job_id"], "rem_123")
        self.assertEqual(updated_pass["result"]["extra"], 42)
        h_pass = updated_pass["result"]["harvest"]
        self.assertEqual(h_pass["gate2_verdict"], "PASS")
        self.assertTrue(h_pass["gate2_passed"])
        self.assertEqual(h_pass["ledger_path"], str(self.root / "ledger_pass.md"))
        self.assertEqual(h_pass["harvested_at"], "2026-12-26T19:00:00Z")
        self.assertNotIn("error", h_pass)

        # Re-open from disk to prove WAL persistence
        reopened = FleetJobsDB(self.db_path)
        fetched = reopened.get_job(job["job_id"])
        assert fetched is not None
        self.assertEqual(fetched["result"]["harvest"]["gate2_verdict"], "PASS")

        # Record FAIL with error message
        updated_fail = reopened.record_harvest_verdict(
            job["job_id"],
            gate2_verdict="FAIL",
            ledger_path=self.root / "ledger_fail.md",
            error="Cleanroom blocked: TRACKED_ENV_SECRET:.env",
        )
        assert updated_fail is not None
        self.assertEqual(updated_fail["status"], "failed")
        h_fail = updated_fail["result"]["harvest"]
        self.assertEqual(h_fail["gate2_verdict"], "FAIL")
        self.assertFalse(h_fail["gate2_passed"])
        self.assertEqual(h_fail["ledger_path"], str(self.root / "ledger_fail.md"))
        self.assertTrue(bool(h_fail["harvested_at"]))
        self.assertIn("TRACKED_ENV_SECRET", h_fail["error"])

    def test_record_harvest_verdict_validation_and_unknown_job(self) -> None:
        self.assertIsNone(self.db.record_harvest_verdict("flt_missing", gate2_verdict="PASS"))
        with self.assertRaises(ValueError):
            self.db.record_harvest_verdict("flt_missing", gate2_verdict="MAYBE")


if __name__ == "__main__":
    unittest.main()
