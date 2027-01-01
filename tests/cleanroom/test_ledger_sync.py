# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for declarative cleanroom ledger promotion (`agyis verify --sync`).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.cleanroom.ledger_sync import sync_obligation_ledger
from harness.cleanroom.obligation import validate_obligation_ledger
from harness.cli import build_parser, main as cli_main
from harness.hooks.completion_fence_hook import is_manifest_verified

import pytest

pytestmark = pytest.mark.unit


class TestLedgerSync(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name) / "ws"
        self.workspace.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _write_spec(self, rel_path: str, content: str) -> Path:
        path = self.workspace / "docs" / "specs" / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _write_fixture(self, rel_path: str, content: str, base_dir: Path | None = None) -> Path:
        root = base_dir if base_dir is not None else (self.workspace / "tests" / "fixtures")
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _create_overlay_db(self, rows: list[tuple[str, str, str, str]]) -> Path:
        db_path = self.workspace / ".dirtyroom" / "symbols" / "dirtyroom.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE unknowns (
                    id TEXT PRIMARY KEY,
                    binary_name TEXT,
                    va INTEGER,
                    question TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    resolution TEXT,
                    evidence_ref TEXT,
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.executemany(
                "INSERT INTO unknowns (id, binary_name, va, question, status, resolution, evidence_ref, updated_at) "
                "VALUES (?, 'sample_target', 0, ?, ?, ?, '', '2026-12-20T00:00:00Z')",
                rows,
            )
            conn.commit()
        finally:
            conn.close()
        return db_path

    def test_sync_clean_specs_fixtures_and_resolved_overlay_unknowns(self) -> None:
        self._write_spec(
            "packet_framing.md",
            "# Packet Framing Specification\n\nobligation_id: proto.packet.framing\n\nDefines frame header layout.\n",
        )
        self._write_spec(
            "session_state.md",
            "# Session State Machine\n\nDefines cleanroom session transitions.\n",
        )
        self._write_fixture("packet_framing_golden.json", '{"frame": [1, 2, 3]}\n')
        self._create_overlay_db(
            [
                (
                    "unk-res-1",
                    "Header checksum in target.exe at 0x140042a10 from /home/alice/work?",
                    "resolved",
                    "Confirmed CRC32 via .dirtyroom/cache/report.txt for target.exe.",
                ),
                (
                    "unk-open-1",
                    "Still investigating retry backoff?",
                    "open",
                    None,
                ),
            ]
        )

        res = sync_obligation_ledger(self.workspace)
        self.assertTrue(res["success"], res)
        self.assertEqual(res["status"], "synced")
        self.assertTrue(res["written"])
        self.assertEqual(res["specs_count"], 2)
        self.assertEqual(res["fixtures_count"], 1)
        self.assertEqual(res["resolved_unknowns_count"], 1)
        self.assertEqual(res["obligations_count"], 2)

        out_path = Path(res["out_path"])
        self.assertTrue(out_path.is_file())
        ok, errors = validate_obligation_ledger(out_path)
        self.assertTrue(ok, errors)
        self.assertEqual(errors, [])
        self.assertTrue(is_manifest_verified(self.workspace))

        raw_json = out_path.read_text(encoding="utf-8")
        self.assertNotIn("$schema", raw_json)
        self.assertNotIn(".dirtyroom", raw_json.lower())
        self.assertNotIn("/home/alice/", raw_json)
        self.assertNotIn("target.exe", raw_json.lower())
        self.assertNotIn("0x140042a10", raw_json.lower())
        self.assertNotIn("retry backoff", raw_json)

        data = json.loads(raw_json)
        self.assertEqual(set(data.keys()), {"evidence_bundle", "reviewed_obligations", "manifest"})
        self.assertEqual(
            set(data["evidence_bundle"].keys()),
            {"artifacts", "captures", "environments", "providers", "records", "scenarios", "unknowns"},
        )
        self.assertEqual(set(data["manifest"].keys()), {"bindings", "contradictions"})
        self.assertEqual(len(data["reviewed_obligations"]), 2)
        for ob in data["reviewed_obligations"]:
            self.assertEqual(len(ob), 18)
        for binding in data["manifest"]["bindings"]:
            self.assertEqual(len(binding), 6)
            self.assertEqual(binding["verifier"]["status"], "pass")

        proto_ob = next(o for o in data["reviewed_obligations"] if o["obligation_id"] == "proto.packet.framing")
        self.assertEqual(proto_ob["application_layer"], "protocol")
        proto_binding = next(b for b in data["manifest"]["bindings"] if b["obligation_id"] == "proto.packet.framing")
        self.assertEqual(proto_binding["fixtures"][0]["fixture_id"], "fix.packet_framing_golden")

        fixture_records = [
            r for r in data["evidence_bundle"]["records"] if r["authority"] == "controlled-replay" and r["predicate_type"] == "golden-fixture"
        ]
        self.assertEqual(len(fixture_records), 1)
        self.assertEqual(proto_binding["fixtures"][0]["evidence_ids"], [fixture_records[0]["evidence_id"]])

        session_ob = next(o for o in data["reviewed_obligations"] if o["obligation_id"] == "spec.session_state")
        self.assertEqual(session_ob["application_layer"], "application")

        unknowns = data["evidence_bundle"]["unknowns"]
        self.assertEqual(len(unknowns), 1)
        self.assertEqual(unknowns[0]["revision"], 1)
        self.assertIsNone(unknowns[0]["previous_revision_digest"])
        self.assertEqual(len(unknowns[0]["revision_digest"]), 64)
        self.assertEqual(unknowns[0]["status"], "resolved")
        self.assertEqual(unknowns[0]["resolution"]["disposition"], "verified")

    def test_sync_overlay_without_unknowns_table_succeeds(self) -> None:
        self._write_spec("contract.md", "# Clean Contract\n")
        db_path = self.workspace / ".dirtyroom" / "symbols" / "dirtyroom.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT)")
        conn.commit()
        conn.close()

        res = sync_obligation_ledger(self.workspace)
        self.assertTrue(res["success"], res)
        self.assertEqual(res["resolved_unknowns_count"], 0)
        ok, errors = validate_obligation_ledger(Path(res["out_path"]))
        self.assertTrue(ok, errors)

    def test_sync_duplicate_spec_names_produce_unique_ids(self) -> None:
        self._write_spec("sub_a/schema.md", "# Schema A\n")
        self._write_spec("sub_b/schema.md", "# Schema B\n")

        res = sync_obligation_ledger(self.workspace)
        self.assertTrue(res["success"], res)
        ok, errors = validate_obligation_ledger(Path(res["out_path"]))
        self.assertTrue(ok, errors)
        data = json.loads(Path(res["out_path"]).read_text(encoding="utf-8"))
        ids = [ob["obligation_id"] for ob in data["reviewed_obligations"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_dry_run_writes_nothing_and_skips_clear_spec_dirty(self) -> None:
        self._write_spec("api.md", "# API Spec\n")
        out_path = self.workspace / ".agents" / "ledger" / "obligation_ledger.json"

        stdout = io.StringIO()
        with patch("harness.commands.verify.clear_spec_dirty") as mock_clear, patch("sys.stdout", stdout):
            code = cli_main(["verify", "--sync", "--dry-run", "-w", str(self.workspace), "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(out_path.exists())
        mock_clear.assert_not_called()
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["success"])
        self.assertEqual(payload["status"], "dry_run")
        self.assertFalse(payload["written"])

    def test_leak_gate_rejects_missing_empty_and_code_specs(self) -> None:
        out_path = self.workspace / ".agents" / "ledger" / "obligation_ledger.json"

        # Missing docs/specs/
        res_missing = sync_obligation_ledger(self.workspace)
        self.assertFalse(res_missing["success"])
        self.assertFalse(out_path.exists())

        # Empty docs/specs/
        (self.workspace / "docs" / "specs").mkdir(parents=True, exist_ok=True)
        res_empty = sync_obligation_ledger(self.workspace)
        self.assertFalse(res_empty["success"])
        self.assertFalse(out_path.exists())

        # Executable .py file inside docs/specs/
        self._write_spec("helper.py", "print('not allowed')\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            code = cli_main(["verify", "--sync", "-w", str(self.workspace), "--json"])
        self.assertEqual(code, 1)
        self.assertFalse(out_path.exists())
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload["success"])
        self.assertEqual(payload["violations"][0]["rule"], "code_file_in_specs")

    def test_leak_gate_rejects_dirtyroom_home_and_binary_ext_refs(self) -> None:
        cases = [
            ("dirtyroom_path", "See .dirtyroom/symbols/cache.json for details.\n"),
            ("abs_home_path", "Copied from /home/user/private/spec.md.\n"),
            ("binary_ext_ref", "Derived from target.exe behavior.\n"),
        ]
        for rule_name, body in cases:
            with self.subTest(rule=rule_name):
                ws = Path(self.temp_dir.name) / f"leak_{rule_name}"
                spec = ws / "docs" / "specs" / "contract.md"
                spec.parent.mkdir(parents=True, exist_ok=True)
                spec.write_text(f"# Spec\n\n{body}", encoding="utf-8")
                out_path = ws / ".agents" / "ledger" / "obligation_ledger.json"

                stdout = io.StringIO()
                with patch("sys.stdout", stdout), patch("sys.stderr", io.StringIO()):
                    code = cli_main(["verify", "--sync", "-w", str(ws), "--json"])
                self.assertEqual(code, 1)
                self.assertFalse(out_path.exists())
                payload = json.loads(stdout.getvalue())
                self.assertFalse(payload["success"])
                self.assertFalse(payload["written"])
                self.assertIn(rule_name, {v["rule"] for v in payload["violations"]})

    def test_leak_gate_rejects_leaking_fixture_filename(self) -> None:
        self._write_spec("clean.md", "# Clean Spec\n")
        ext_fixtures = Path(self.temp_dir.name) / "ext_fixtures"
        self._write_fixture("target.exe.json", "{}\n", base_dir=ext_fixtures)
        out_path = self.workspace / "custom_out" / "ledger.json"

        res = sync_obligation_ledger(self.workspace, fixtures_dir=ext_fixtures, out_path=out_path)
        self.assertFalse(res["success"])
        self.assertFalse(out_path.exists())
        self.assertIn("binary_ext_ref", {v["rule"] for v in res["violations"]})

    def test_cli_parser_and_sync_flags_clear_spec_dirty(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(
            [
                "verify",
                "--sync",
                "--dry-run",
                "--fixtures-dir",
                "my_fixtures",
                "--out",
                "out/ledger.json",
                "-w",
                str(self.workspace),
                "--json",
            ]
        )
        self.assertTrue(parsed.sync)
        self.assertTrue(parsed.dry_run)
        self.assertEqual(parsed.fixtures_dir, Path("my_fixtures"))
        self.assertEqual(parsed.out, Path("out/ledger.json"))

        self._write_spec("contract.md", "# Clean Contract\n")
        ext_fixtures = Path(self.temp_dir.name) / "fixtures_ok"
        self._write_fixture("contract_sample.json", '{"ok": true}\n', base_dir=ext_fixtures)
        custom_out = self.workspace / "custom" / "obligation_ledger.json"

        stdout = io.StringIO()
        with patch("harness.commands.verify.clear_spec_dirty") as mock_clear, patch("sys.stdout", stdout):
            code = cli_main(
                [
                    "verify",
                    "--sync",
                    "-w",
                    str(self.workspace),
                    "--fixtures-dir",
                    str(ext_fixtures),
                    "--out",
                    str(custom_out),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(custom_out.is_file())
        self.assertIn("Synced obligation ledger", stdout.getvalue())
        mock_clear.assert_called_once_with(clear_all=True)

        ok, errors = validate_obligation_ledger(custom_out)
        self.assertTrue(ok, errors)


if __name__ == "__main__":
    unittest.main()
