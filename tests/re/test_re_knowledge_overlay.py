# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for dirtyroom.db v2 knowledge overlay, migration, decorators, and CLI."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.commands.re_knowledge import dispatch_knowledge_cmd, register_knowledge_subparsers
from harness.re.knowledge import (
    add_unknown,
    decorate_text_with_overlay,
    ensure_schema_v2,
    format_regent_tag,
    get_struct,
    get_working_set_manifest,
    list_structs,
    list_unknowns,
    lookup_annotations_batch,
    record_working_set,
    resolve_unknown,
    upsert_annotation,
    upsert_struct,
    upsert_struct_field,
)
from harness.re.scaffold import init_dirtyroom_db
from harness.utils.sqlite import open_readonly_sqlite


def _parse_and_dispatch(argv: list[str]) -> tuple[int | None, str, str]:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="re_cmd")
    sub.add_parser("status")
    register_knowledge_subparsers(sub)
    args = parser.parse_args(argv)
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        rc = dispatch_knowledge_cmd(args)
    return rc, out_buf.getvalue(), err_buf.getvalue()


class TestREKnowledgeOverlay(unittest.TestCase):
    """Covers schema v2 migration, overlay CRUD, decorators, manifest bounds, and CLI."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name)
        self.dr = self.ws / ".dirtyroom"
        (self.dr / "symbols").mkdir(parents=True, exist_ok=True)
        self.db_path = self.dr / "symbols" / "dirtyroom.db"
        self._env = patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(self.dr)}, clear=False)
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_fresh_schema_v2_tables_and_xrefs_columns(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            expected = {
                "binaries",
                "functions",
                "strings",
                "rtti_classes",
                "packets",
                "runs",
                "xrefs",
                "annotations",
                "structs",
                "struct_fields",
                "unknowns",
                "working_set",
            }
            self.assertTrue(expected.issubset(tables))
            xref_cols = [r[1] for r in conn.execute("PRAGMA table_info(xrefs)").fetchall()]
            self.assertIn("from_addr", xref_cols)
            self.assertIn("to_addr", xref_cols)
            self.assertIn("xref_type", xref_cols)
        finally:
            conn.close()

    def test_v1_to_v2_migration_dedups_and_legacy_schema_a_and_b(self) -> None:
        # Legacy Schema A (class_name, vtable_addr) with duplicate rows + shared vtable
        db_a = self.ws / "legacy_a.db"
        conn_a = sqlite3.connect(db_a)
        try:
            conn_a.executescript(
                """
                CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
                INSERT INTO binaries VALUES (1, 'TargetA.exe', 'aa', 100);
                CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
                INSERT INTO functions VALUES (1, 1, 'FUN_100', 256, 16), (2, 1, 'FUN_100', 256, 16);
                CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, value TEXT, address INTEGER, length INTEGER);
                INSERT INTO strings VALUES (1, 1, 'hi', 512, 2), (2, 1, 'hi', 512, 2);
                CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, class_name TEXT, vtable_addr INTEGER);
                INSERT INTO rtti_classes VALUES
                    (1, 1, 'ClassA', 4096),
                    (2, 1, 'ClassA', 4096),
                    (3, 1, 'ClassB', 4096);
                """
            )
            ensure_schema_v2(conn_a)
            ensure_schema_v2(conn_a)  # Idempotent second pass
            self.assertEqual(conn_a.execute("SELECT COUNT(*) FROM functions").fetchone()[0], 1)
            self.assertEqual(conn_a.execute("SELECT COUNT(*) FROM strings").fetchone()[0], 1)
            # Exact dup ClassA removed; distinct ClassB preserved despite shared vtable_addr
            self.assertEqual(conn_a.execute("SELECT COUNT(*) FROM rtti_classes").fetchone()[0], 2)
            idxs = {
                r[0]
                for r in conn_a.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertIn("uq_functions_bin_addr_name", idxs)
            self.assertIn("uq_strings_bin_addr_val", idxs)
        finally:
            conn_a.close()

        # Legacy Schema B (name, vtable_address) with clean unique vtables
        db_b = self.ws / "legacy_b.db"
        conn_b = sqlite3.connect(db_b)
        try:
            conn_b.executescript(
                """
                CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER, created_at TEXT);
                INSERT INTO binaries VALUES (1, 'TargetB.exe', 'bb', 200, '2026-01-01T00:00:00Z');
                CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, vtable_address INTEGER, base_classes TEXT);
                INSERT INTO rtti_classes VALUES (1, 1, 'Root', 8192, NULL), (2, 1, 'Root', 8192, NULL);
                """
            )
            ensure_schema_v2(conn_b)
            self.assertEqual(conn_b.execute("SELECT COUNT(*) FROM rtti_classes").fetchone()[0], 1)
            idxs_b = {
                r[0]
                for r in conn_b.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertIn("uq_rtti_bin_vtable", idxs_b)
        finally:
            conn_b.close()

    def test_readonly_v1_db_safety(self) -> None:
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT UNIQUE, sha256 TEXT, file_size INTEGER);
            INSERT INTO binaries VALUES (1, 'OnlyV1.exe', 'cc', 50);
            """
        )
        conn.commit()
        conn.close()

        ro = open_readonly_sqlite(self.db_path, timeout=0.5)
        try:
            ensure_schema_v2(ro)
            self.assertEqual(lookup_annotations_batch(ro, [0x140001000]), {})
        finally:
            ro.close()

        manifest = get_working_set_manifest(self.dr)
        self.assertEqual(manifest["binary"], "OnlyV1.exe")
        self.assertEqual(manifest["items"], [])
        self.assertEqual(manifest["analyzed_total"], 0)

    def test_annotation_non_clobbering_upsert_and_validation(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            a1 = upsert_annotation(
                conn,
                "app.exe",
                0x140042A10,
                symbol_name="NetChannel::ProcessBunch",
                signature="void __fastcall(void*, int)",
                confidence="verified",
                evidence_ref="ev_abc123",
            )
            self.assertEqual(a1["va_hex"], "0x140042a10")
            # Partial note update must NOT wipe symbol_name, signature, evidence_ref, or verified confidence
            a2 = upsert_annotation(
                conn,
                "app.exe",
                0x140042A10,
                summary="parses header bitflags",
            )
            self.assertEqual(a2["symbol_name"], "NetChannel::ProcessBunch")
            self.assertEqual(a2["signature"], "void __fastcall(void*, int)")
            self.assertEqual(a2["summary"], "parses header bitflags")
            self.assertEqual(a2["confidence"], "verified")
            self.assertEqual(a2["evidence_ref"], "ev_abc123")

            # Name update must NOT wipe existing summary
            a3 = upsert_annotation(
                conn,
                "app.exe",
                0x140042A10,
                symbol_name="NetChannel::ProcessBunchV2",
            )
            self.assertEqual(a3["symbol_name"], "NetChannel::ProcessBunchV2")
            self.assertEqual(a3["summary"], "parses header bitflags")

            with self.assertRaises(ValueError):
                upsert_annotation(conn, "app.exe", 0x100, confidence="bogus")
        finally:
            conn.close()

    def test_structs_unknowns_and_cascade(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            upsert_struct(conn, "FPacket", size_bytes=64, notes="wire header")
            upsert_struct(conn, "FPacket", notes=None)  # preserves size_bytes & notes
            upsert_struct_field(conn, "FPacket", 0x08, "seq", "u32", verified_by="ev_1")
            upsert_struct_field(conn, "FPacket", 0x00, "vtable", "void*", verified_by="ev_0")
            st = get_struct(conn, "FPacket")
            assert st is not None
            self.assertEqual(st["size_bytes"], 64)
            self.assertEqual(st["notes"], "wire header")
            self.assertEqual([f["offset_hex"] for f in st["fields"]], ["+0x0000", "+0x0008"])
            self.assertEqual(list_structs(conn)[0]["field_count"], 2)

            conn.execute("DELETE FROM structs WHERE name = 'FPacket'")
            conn.commit()
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM struct_fields").fetchone()[0], 0)

            u1 = add_unknown(conn, "app.exe", "What sets bit 7?", va=0x140001000)
            u2 = add_unknown(conn, "app.exe", "What sets bit 7?", va=0x140001000)
            self.assertTrue(u1["id"].startswith("unk_"))
            self.assertEqual(len(u1["id"]), 12)
            self.assertEqual(u1["id"], u2["id"])
            self.assertIsNone(resolve_unknown(conn, "unk_missing0", "nope"))
            resolved = resolve_unknown(conn, u1["id"], "flag is encryption toggle", evidence_ref="ev_9")
            assert resolved is not None
            self.assertEqual(resolved["status"], "resolved")
            self.assertEqual(len(list_unknowns(conn, status="open")), 0)
            self.assertEqual(len(list_unknowns(conn, status="resolved", binary_name="app.exe")), 1)
        finally:
            conn.close()

    def test_batch_lookup_and_idempotent_decoration(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            upsert_annotation(
                conn,
                "app.exe",
                0x140042A10,
                symbol_name="Foo",
                summary="handles input",
                confidence="verified",
            )
            upsert_annotation(conn, "app.exe", 0x140042B00, symbol_name="Bar")
            upsert_annotation(conn, "app.exe", 0x140042C00, summary="only note here")

            many_vas = list(range(0x140000000, 0x140000600)) + [0x140042A10, 0x140042B00]
            res = lookup_annotations_batch(conn, many_vas, binary_name="app.exe")
            self.assertEqual(set(res.keys()), {0x140042A10, 0x140042B00})
            self.assertEqual(format_regent_tag(res[0x140042A10]), "[regent: Foo — handles input]")
            self.assertEqual(format_regent_tag(res[0x140042B00]), "[regent: Bar]")
            long_tag = format_regent_tag({"summary": "x" * 120}, max_summary=20)
            self.assertEqual(len(long_tag), len("[regent: ") + 20 + 1)

            sample = (
                "0x140042a10: call 0x140042b00\n"
                "0x140042c00: nop\r\n"
                "0x140099999: mov eax, 1\n"
            )
            once = decorate_text_with_overlay(sample, dirtyroom_root=self.dr, binary_name="app.exe")
            twice = decorate_text_with_overlay(once, dirtyroom_root=self.dr, binary_name="app.exe")
            self.assertEqual(once, twice)
            self.assertEqual(once.count("[regent:"), 3)
            self.assertIn("0x140042a10: call 0x140042b00  [regent: Foo — handles input] [regent: Bar]\n", once)
            self.assertIn("0x140042c00: nop  [regent: only note here]\r\n", once)
            self.assertNotIn("0x140099999: mov eax, 1  [regent:", once)
            # Fail-open when dirtyroom path does not exist
            self.assertEqual(decorate_text_with_overlay(sample, dirtyroom_root=self.ws / "missing"), sample)
        finally:
            conn.close()

    def test_working_set_manifest_ordering_and_bounds(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            upsert_struct(conn, "S1", size_bytes=16)
            add_unknown(conn, "app.exe", "open question")
            for i in range(40):
                va = 0x140010000 + i * 0x10
                record_working_set(
                    conn,
                    "sess1",
                    "app.exe",
                    va,
                    "procedure_pseudo_code",
                    cache_path=f"cache/decompile/{va:x}.c" if i % 2 == 0 else None,
                    summary="A" * 64 if i == 5 else f"fn {i}",
                    step_idx=i,
                )
            upsert_annotation(
                conn,
                "app.exe",
                0x140010050,
                symbol_name="VerifiedFn",
                summary="B" * 80,
                confidence="verified",
            )
            # Force older timestamp on verified entry to prove verified ranks first
            conn.execute(
                "UPDATE working_set SET updated_at = '2020-01-01T00:00:00Z' WHERE va = ?",
                (0x140010050,),
            )
            conn.execute(
                "UPDATE annotations SET updated_at = '2020-01-01T00:00:00Z' WHERE va = ?",
                (0x140010050,),
            )
            conn.commit()
        finally:
            conn.close()

        manifest = get_working_set_manifest(self.dr, session_id="sess1", limit=30)
        self.assertEqual(manifest["binary"], "app.exe")
        self.assertEqual(manifest["analyzed_total"], 40)
        self.assertEqual(manifest["structs_count"], 1)
        self.assertEqual(manifest["open_unknowns_count"], 1)
        self.assertEqual(len(manifest["items"]), 30)
        top_va, top_sym, top_sum, top_cached = manifest["items"][0]
        self.assertEqual(top_va, "0x140010050")
        self.assertEqual(top_sym, "VerifiedFn")
        self.assertLessEqual(len(top_sum), 48)
        self.assertTrue(top_sum.endswith("..."))
        self.assertFalse(top_cached)

    def test_cli_round_trip_all_five_commands(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO binaries (name, sha256, file_size, created_at) VALUES (?, ?, ?, ?)",
            ("game.exe", "deadbeef", 4096, "2026-01-01T00:00:00Z"),
        )
        conn.commit()
        conn.close()

        # Non-knowledge cmd returns None
        rc_none, _, _ = _parse_and_dispatch(["status"])
        self.assertIsNone(rc_none)

        # 1. name
        rc, out, err = _parse_and_dispatch(
            ["name", "0x140042a10", "HandleMsg", "--sig", "void(void*)", "--confidence", "verified", "--json"]
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["symbol_name"], "HandleMsg")

        # 2. note (preserves name + verified)
        rc, out, err = _parse_and_dispatch(["note", "0x140042a10", "reads opcode", "--json"])
        self.assertEqual(rc, 0, err)
        data_note = json.loads(out)
        self.assertEqual(data_note["symbol_name"], "HandleMsg")
        self.assertEqual(data_note["summary"], "reads opcode")
        self.assertEqual(data_note["confidence"], "verified")

        # 3. struct add/show/list
        rc, out, err = _parse_and_dispatch(
            ["struct", "MsgHdr", "0x04", "opcode", "u16", "--size", "16", "--verified-by", "ev_1"]
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("+0x0004", out)
        rc, out, _ = _parse_and_dispatch(["struct", "MsgHdr", "--show"])
        self.assertEqual(rc, 0)
        self.assertIn("struct MsgHdr (size=16 bytes)", out)
        rc, out, _ = _parse_and_dispatch(["struct", "--list", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["structs"][0]["name"], "MsgHdr")

        # 4. unknown add/list/resolve
        rc, out, err = _parse_and_dispatch(["unknown", "add", "Is CRC32C?", "--va", "0x140042a10", "--json"])
        self.assertEqual(rc, 0, err)
        unk_id = json.loads(out)["id"]
        rc, out, _ = _parse_and_dispatch(["unknown", "list", "--status", "open"])
        self.assertEqual(rc, 0)
        self.assertIn(unk_id, out)
        rc, out, _ = _parse_and_dispatch(["unknown", "resolve", unk_id, "yes standard Castagnoli"])
        self.assertEqual(rc, 0)
        self.assertIn("[resolved]", out)

        # 5. context (json & compact <= 1536 bytes)
        rc, out, _ = _parse_and_dispatch(["context", "--json"])
        self.assertEqual(rc, 0)
        ctx = json.loads(out)
        self.assertEqual(ctx["binary"], "game.exe")
        self.assertEqual(ctx["structs_count"], 1)
        self.assertEqual(ctx["open_unknowns_count"], 0)
        rc, compact_out, _ = _parse_and_dispatch(["context", "--compact"])
        self.assertEqual(rc, 0)
        self.assertIn("[REGENT RE WORKING SET]", compact_out)
        self.assertLessEqual(len(compact_out.encode("utf-8")), 1536)

        # Error paths
        rc_bad_va, _, _ = _parse_and_dispatch(["name", "not-a-va", "X"])
        self.assertEqual(rc_bad_va, 1)
        rc_bad_st, _, _ = _parse_and_dispatch(["struct", "DoesNotExist"])
        self.assertEqual(rc_bad_st, 1)
        rc_bad_unk, _, _ = _parse_and_dispatch(["unknown", "resolve", "unk_00000000", "nope"])
        self.assertEqual(rc_bad_unk, 1)


if __name__ == "__main__":
    unittest.main()
