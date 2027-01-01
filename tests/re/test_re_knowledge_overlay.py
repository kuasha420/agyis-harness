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

import pytest

from harness.commands import re as re_cli
from harness.commands.re_knowledge import dispatch_knowledge_cmd, register_knowledge_subparsers
from harness.re.knowledge import (
    _extract_line_vas,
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
from harness.re.scaffold import init_dirtyroom_db, scaffold_dirtyroom
from harness.utils.sqlite import open_readonly_sqlite

pytestmark = pytest.mark.unit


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

    def test_uint64_overflow_va_safety_in_batch_and_overlay(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            upsert_annotation(
                conn,
                "app.exe",
                0x140042A10,
                symbol_name="RealFn",
                summary="valid 64-bit VA",
                confidence="verified",
            )
            # Batch lookup must skip negative and > INT64_MAX VAs while still returning valid annotations
            res = lookup_annotations_batch(
                conn,
                [0xFFFFFFFFFFFFFFFF, 0x8000000000000000, (1 << 63), -1, 0x7FFFFFFFFFFFFFFF, 0x140042A10],
                binary_name="app.exe",
            )
            self.assertEqual(set(res.keys()), {0x140042A10})
            self.assertEqual(res[0x140042A10]["symbol_name"], "RealFn")

            # Overlay decoration on x64 disasm with >= 2^63 literals must not crash and must still decorate valid VAs
            disasm = (
                "140042a00: mov rax, 0xffffffffffffffff\n"
                "140042a08: mov rbx, 0x8000000000000000\n"
                "0x140042a10: call 0x140042a10\n"
            )
            decorated = decorate_text_with_overlay(disasm, dirtyroom_root=self.dr, binary_name="app.exe")
            self.assertEqual(
                decorated,
                decorate_text_with_overlay(decorated, dirtyroom_root=self.dr, binary_name="app.exe"),
            )
            lines = decorated.splitlines()
            self.assertEqual(lines[0], "140042a00: mov rax, 0xffffffffffffffff")
            self.assertEqual(lines[1], "140042a08: mov rbx, 0x8000000000000000")
            self.assertIn("0x140042a10: call 0x140042a10  [regent: RealFn — valid 64-bit VA]", lines[2])

            # Lower/upper SQLite signed 64-bit VA boundaries (0 and INT64_MAX) are valid
            ann_zero = upsert_annotation(conn, "app.exe", 0, symbol_name="ZeroVA")
            ann_max = upsert_annotation(conn, "app.exe", 0x7FFFFFFFFFFFFFFF, symbol_name="MaxInt64VA")
            self.assertEqual(ann_zero["va"], 0)
            self.assertEqual(ann_max["va"], 0x7FFFFFFFFFFFFFFF)
            zero_res = lookup_annotations_batch(conn, [0])
            self.assertEqual(set(zero_res.keys()), {0})
            self.assertEqual(zero_res[0]["symbol_name"], "ZeroVA")
            boundary_res = lookup_annotations_batch(conn, [0, 0x7FFFFFFFFFFFFFFF], binary_name="app.exe")
            self.assertEqual(set(boundary_res.keys()), {0, 0x7FFFFFFFFFFFFFFF})
            self.assertEqual(boundary_res[0]["symbol_name"], "ZeroVA")
            self.assertEqual(boundary_res[0x7FFFFFFFFFFFFFFF]["symbol_name"], "MaxInt64VA")

            # Direct write APIs reject out-of-range VAs with ValueError rather than sqlite3 OverflowError
            for bad_va in (-1, 0x8000000000000000, 0xFFFFFFFFFFFFFFFF):
                with self.assertRaises(ValueError):
                    upsert_annotation(conn, "app.exe", bad_va, symbol_name="Bad")
                with self.assertRaises(ValueError):
                    add_unknown(conn, "app.exe", "bad va?", va=bad_va)
                with self.assertRaises(ValueError):
                    record_working_set(conn, "s1", "app.exe", bad_va, "disasm")
        finally:
            conn.close()

    def test_unprefixed_objdump_va_decoration_and_opcode_immunity(self) -> None:
        init_dirtyroom_db(self.db_path)
        conn = sqlite3.connect(self.db_path)
        try:
            upsert_annotation(conn, "elf_pie", 0x2040, symbol_name="EntryFn", summary="PIE entrypoint")
            upsert_annotation(conn, "elf_pie", 0x2180, symbol_name="HelperFn")
            upsert_annotation(conn, "elf_pie", 0x9F68, symbol_name="g_global_state", summary="singleton ptr")
            upsert_annotation(conn, "elf_pie", 0x140042A10, symbol_name="NetChannel_ProcessBunch")
            # Annotate values matching raw opcode bytes/chunks to prove they are NEVER falsely matched
            for opcode_val in (0xF3, 0x0F, 0x1E, 0xFA, 0x48, 0x8B, 0x05, 0xF30F, 0x1EFA, 0xF30F1EFA, 0x488B05):
                upsert_annotation(conn, "elf_pie", opcode_val, symbol_name=f"OPCODE_{opcode_val:x}")

            disasm = (
                "    2040:\tf3 0f 1e fa\tendbr64\n"
                "    2044:\te8 37 01 00 00\tcall   2180 <helper>\n"
                "    2049:\t48 8b 05 18 7f 00 00\tmov    rax,QWORD PTR [rip+0x7f18]        # 9f68 <g_state>\n"
                "    2050:\t94 00 00 10\tbl     2180 <helper>\n"
                "    2054:\t54 00 00 41\tb.ne   2040 <entry>\n"
                "    2058:\tf3 0f 1e fa\tendbr64\n"
                "    205c:\tf30f1efa\tnop\n"
                "140042a10: ret\n"
                "short hex refs: 0x2040 and 0X2040\n"
            )
            once = decorate_text_with_overlay(disasm, dirtyroom_root=self.dr, binary_name="elf_pie")
            twice = decorate_text_with_overlay(once, dirtyroom_root=self.dr, binary_name="elf_pie")
            self.assertEqual(once, twice)

            lines = once.splitlines()
            # 4-digit unprefixed ELF/PIE VA
            self.assertIn("2040:\tf3 0f 1e fa\tendbr64  [regent: EntryFn — PIE entrypoint]", lines[0])
            self.assertNotIn("OPCODE_", lines[0])
            # Unprefixed x86 call target
            self.assertIn("call   2180 <helper>  [regent: HelperFn]", lines[1])
            # RIP-relative trailing objdump comment
            self.assertIn("# 9f68 <g_state>  [regent: g_global_state — singleton ptr]", lines[2])
            self.assertNotIn("OPCODE_", lines[2])
            # ARM64 bl and b.ne targets
            self.assertIn("bl     2180 <helper>  [regent: HelperFn]", lines[3])
            self.assertIn("b.ne   2040 <entry>  [regent: EntryFn — PIE entrypoint]", lines[4])
            # Raw opcode bytes at unannotated VAs must NOT be decorated
            self.assertEqual(lines[5], "    2058:\tf3 0f 1e fa\tendbr64")
            self.assertEqual(lines[6], "    205c:\tf30f1efa\tnop")
            # 64-bit unprefixed VA
            self.assertEqual(lines[7], "140042a10: ret  [regent: NetChannel_ProcessBunch]")
            # Short 0x2040 and 0X2040 deduplicated to one tag
            self.assertEqual(lines[8], "short hex refs: 0x2040 and 0X2040  [regent: EntryFn — PIE entrypoint]")
            self.assertEqual(lines[8].count("[regent:"), 1)

            # Precision regressions: ARM64 decimal immediate, RIP/RBP displacements, cbz/tbz branches
            self.assertEqual(_extract_line_vas("    2040:\td11003ff\tsub sp, sp, #1000"), [0x2040])
            self.assertEqual(
                _extract_line_vas("    2049:\t48 8b 05 18 7f 00 00\tmov    rax,QWORD PTR [rip+0x7f18]        # 9f68 <g_state>"),
                [0x2049, 0x9F68],
            )
            self.assertEqual(_extract_line_vas("    204a:\tmov rax, [rbp-0x1000]"), [0x204A])
            self.assertEqual(_extract_line_vas("    204b:\tadd x0, x1, #0x1000"), [0x204B])
            self.assertEqual(_extract_line_vas("    2048:\tb4 00 01 c0\tcbz x0, 2080 <target>"), [0x2048, 0x2080])
            self.assertEqual(_extract_line_vas("    204c:\t36 00 01 40\ttbz w0, #0x0, 2074 <target>"), [0x204C, 0x2074])

            upsert_annotation(conn, "elf_pie", 0x1000, symbol_name="FALSE_IMM_1000")
            upsert_annotation(conn, "elf_pie", 0x7F18, symbol_name="FALSE_DISP_7F18")
            upsert_annotation(conn, "elf_pie", 0x2080, symbol_name="CbzTarget")
            upsert_annotation(conn, "elf_pie", 0x2074, symbol_name="TbzTarget")
            arm_disasm = (
                "    2060:\td11003ff\tsub sp, sp, #1000\n"
                "    2048:\tb4 00 01 c0\tcbz x0, 2080 <target>\n"
                "    204c:\t36 00 01 40\ttbz w0, #0x0, 2074 <target>\n"
            )
            arm_out = decorate_text_with_overlay(arm_disasm, dirtyroom_root=self.dr, binary_name="elf_pie").splitlines()
            self.assertEqual(arm_out[0], "    2060:\td11003ff\tsub sp, sp, #1000")
            self.assertIn("[regent: CbzTarget]", arm_out[1])
            self.assertIn("[regent: TbzTarget]", arm_out[2])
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


class TestWave3EndToEndIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()
        self.state_dir = self.ws / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        info = scaffold_dirtyroom(self.ws, project_name="RegentTest")
        self.dr = Path(info["dirtyroom_root"])
        self.db_path = Path(info["db_path"])
        self.bin_path = self.dr / "binaries" / "app_target.exe"
        self.bin_path.parent.mkdir(parents=True, exist_ok=True)
        self.bin_path.write_bytes(b"MZ" + b"\x00" * 64)

        conn = sqlite3.connect(str(self.db_path))
        try:
            ensure_schema_v2(conn)
            conn.execute(
                "INSERT INTO binaries (name, sha256, file_size, created_at) VALUES (?, ?, ?, ?)",
                ("app_target.exe", "a" * 64, 66, "2026-12-20T00:00:00Z"),
            )
            bin_id = conn.execute("SELECT id FROM binaries WHERE name = 'app_target.exe'").fetchone()[0]
            conn.execute(
                "INSERT INTO functions (binary_id, name, address, size, created_at) VALUES (?, ?, ?, ?, ?)",
                (bin_id, "FUN_140042a10", 0x140042A10, 0x80, "2026-12-20T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO xrefs (binary_id, from_addr, to_addr, xref_type) VALUES (?, ?, ?, ?)",
                (bin_id, 0x140042A10, 0x140042B00, "call"),
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self.td.cleanup()

    def _run_re(self, argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with patch("sys.stdout", buf), patch.dict("os.environ", {"AGYIS_DIRTYROOM": str(self.dr)}):
            rc = re_cli.main(argv)
        return rc, buf.getvalue()

    def test_full_regent_overlay_cache_tee_autopilot_and_wakeup_flow(self) -> None:
        import argparse
        from unittest.mock import MagicMock

        from harness.hooks.mcp_pruner_rea import prune_rea_text
        from harness.hooks.rea_autopilot import apply_rea_autopilot
        from harness.re.xrefs import execute_cmd_xrefs
        from harness.trajectory.wakeup_envelope import (
            MAX_RE_HYDRATION_BYTES,
            _format_re_working_set_block,
            write_wakeup_envelope,
        )

        env_patch = {"AGYIS_DIRTYROOM": str(self.dr), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        envelope = {
            "evidence_id": "ev_11223344556677889900",
            "operation": "procedure_pseudo_code",
            "parameters": {"procedure": "0x140042a10"},
            "subject": {"name": "app_target.exe", "digest": {"sha256": "a" * 64}, "format": "pe", "architecture": "x86_64"},
            "normalized_result": "\nvoid FUN_140042a10(void) {\n  return;\n}\n",
            "limitations": ["Pseudocode is Ghidra decompiler output"],
        }

        with patch.dict("os.environ", env_patch):
            # 1. PostToolUse pruner auto-tees decompile cache and working_set row
            pruned1 = prune_rea_text(
                json.dumps(envelope),
                subtool="procedure_pseudo_code",
                conv_id="sess-w3",
                workspace_dir=self.ws,
                state_dir=self.state_dir,
            )
            self.assertTrue(pruned1["was_pruned"])
            self.assertTrue(pruned1["cache_written"])
            cached_files = list((self.dr / "cache" / "decompile").glob("*.c"))
            self.assertEqual(len(cached_files), 1)
            self.assertIn("FUN_140042a10", cached_files[0].read_text(encoding="utf-8"))

            conn = sqlite3.connect(str(self.db_path))
            try:
                ws_row = conn.execute(
                    "SELECT va, tool, cache_path FROM working_set WHERE session_id = ?",
                    ("sess-w3",),
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(ws_row)
            self.assertEqual(ws_row[0], 0x140042A10)
            self.assertEqual(ws_row[1], "procedure_pseudo_code")
            self.assertTrue(Path(ws_row[2]).is_file())

            # 2. agyis re name & note persist overlay annotation
            rc_n, _ = self._run_re(["name", "0x140042a10", "NetChannel_ProcessBunch", "--confidence", "verified"])
            self.assertEqual(rc_n, 0)
            rc_m, _ = self._run_re(["note", "0x140042a10", "parses header bitflags"])
            self.assertEqual(rc_m, 0)

            # 3. find (text + JSON) auto-decorates with [regent: ...]
            rc_f, out_f = self._run_re(["find", "FUN_140042a10"])
            self.assertEqual(rc_f, 0)
            self.assertIn("[regent: NetChannel_ProcessBunch", out_f)
            rc_fj, out_fj = self._run_re(["find", "FUN_140042a10", "--json"])
            self.assertEqual(rc_fj, 0)
            find_json = json.loads(out_fj)
            self.assertIn("NetChannel_ProcessBunch", find_json["functions"][0]["regent"])

            # 4. disasm auto-decorates instruction line with [regent: ...] and prints resolved binary name
            dis_buf = io.StringIO()
            fake_obj = MagicMock(returncode=0, stdout="140042a10: ret\n", stderr="")
            with patch("shutil.which", return_value="/usr/bin/objdump"), \
                 patch("subprocess.run", return_value=fake_obj), \
                 patch("sys.stdout", dis_buf):
                rc_d = re_cli.main(["disasm", "0x140042a10"])
            self.assertEqual(rc_d, 0)
            dis_out = dis_buf.getvalue()
            self.assertIn("Disassembly for app_target.exe at 0x140042a10..", dis_out)
            self.assertNotIn("Disassembly for None", dis_out)
            dis_lines = dis_out.splitlines()
            inst_lines = [ln for ln in dis_lines if ln.strip().startswith("140042a10: ret")]
            self.assertEqual(len(inst_lines), 1)
            self.assertIn("[regent: NetChannel_ProcessBunch", inst_lines[0])

            # 5. xrefs (text + JSON) auto-decorates with [regent: ...]
            xr_buf = io.StringIO()
            with patch("harness.re.xrefs.parse_binary_sections", return_value=(0x140000000, [])), \
                 patch("sys.stdout", xr_buf):
                rc_x = execute_cmd_xrefs(
                    argparse.Namespace(target="0x140042b00", type="all", binary=str(self.bin_path), json=False)
                )
            self.assertEqual(rc_x, 0)
            self.assertIn("[regent: NetChannel_ProcessBunch", xr_buf.getvalue())

            xr_jbuf = io.StringIO()
            with patch("harness.re.xrefs.parse_binary_sections", return_value=(0x140000000, [])), \
                 patch("sys.stdout", xr_jbuf):
                rc_xj = execute_cmd_xrefs(
                    argparse.Namespace(target="0x140042b00", type="all", binary=str(self.bin_path), json=True)
                )
            self.assertEqual(rc_xj, 0)
            self.assertIn("NetChannel_ProcessBunch", json.loads(xr_jbuf.getvalue())[0]["regent"])

            # 6. Next pruned MCP response auto-decorates with [regent: ...]
            pruned2 = prune_rea_text(
                json.dumps(envelope),
                subtool="procedure_pseudo_code",
                conv_id="sess-w3",
                workspace_dir=self.ws,
                state_dir=self.state_dir,
            )
            self.assertIn("[regent: NetChannel_ProcessBunch", pruned2["output"])

            # 7. PreToolUse autopilot emits non-blocking [AGYIS RE CACHE HIT]
            mod_args = {"procedure": "0x140042a10"}
            err_buf = io.StringIO()
            with patch("sys.stderr", err_buf):
                reasons = apply_rea_autopilot(
                    "procedure_pseudo_code",
                    mod_args,
                    {"procedure", "detail", "document", "analysis"},
                    workspace_dir=self.ws,
                    session_id="sess-w3",
                    state_dir=self.state_dir,
                )
            self.assertTrue(any("[AGYIS RE CACHE HIT]" in r for r in reasons))
            self.assertIn("[AGYIS RE CACHE HIT]", err_buf.getvalue())

            # 8. Wakeup envelope embeds bounded <=1536B re_working_set
            env_data = write_wakeup_envelope(
                self.ws,
                "sess-w3",
                state_dir=self.state_dir,
            )
            self.assertIn("re_working_set", env_data)
            rendered = _format_re_working_set_block(env_data["re_working_set"])
            self.assertLessEqual(len(rendered.encode("utf-8")), MAX_RE_HYDRATION_BYTES)
            self.assertIn("NetChannel_ProcessBunch", rendered)


if __name__ == "__main__":
    unittest.main()
