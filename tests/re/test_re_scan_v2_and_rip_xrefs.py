#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Wave 4.2: scan v2 (--access/--imm/--intersect), vtable, and x64 RIP xrefs."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch

from harness.re.scanner import (
    execute_cmd_scan,
    execute_cmd_vtable,
    scan_disp,
    scan_imm,
    scan_intersect,
)
from harness.re.scanner_x86 import (
    classify_imm_hit,
    classify_modrm_access,
    decode_rip_rel_at,
    intersect_match_sets,
)
from harness.re.xrefs import find_cross_references


def _build_elf64(text_bytes: bytes, rodata_bytes: bytes, *, text_va: int = 0x401000, rodata_va: int = 0x402000) -> bytes:
    shstrtab = b"\x00.text\x00.rodata\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    rodata_off = text_off + len(text_bytes)
    shstr_off = rodata_off + len(rodata_bytes)
    shoff = shstr_off + len(shstrtab)
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2, 62, 1, text_va, 0, shoff, 0, ehdr_size, 0, 0, 64, 4, 3,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, text_va, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_rodata = struct.pack("<IIQQQQIIQQ", 7, 1, 0x2, rodata_va, rodata_off, len(rodata_bytes), 0, 0, 8, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 15, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + rodata_bytes + shstrtab + sh_null + sh_text + sh_rodata + sh_shstr


def _build_pe32plus(text_bytes: bytes, rdata_bytes: bytes, *, image_base: int = 0x140000000) -> bytes:
    """Build a minimal valid PE32+ (AMD64) binary with .text (RVA 0x1000) and .rdata (RVA 0x2000)."""
    e_lfanew = 0x40
    mz = bytearray(e_lfanew)
    mz[0:2] = b"MZ"
    struct.pack_into("<I", mz, 0x3C, e_lfanew)

    pe_sig = b"PE\x00\x00"
    coff = struct.pack("<HHIIIHH", 0x8664, 2, 0, 0, 0, 240, 0x0022)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x020B)  # PE32+
    struct.pack_into("<Q", opt, 24, image_base)
    struct.pack_into("<I", opt, 32, 0x1000)  # SectionAlignment
    struct.pack_into("<I", opt, 36, 0x200)   # FileAlignment
    struct.pack_into("<I", opt, 56, 0x3000)  # SizeOfImage
    struct.pack_into("<I", opt, 60, 0x200)   # SizeOfHeaders
    struct.pack_into("<I", opt, 108, 16)     # NumberOfRvaAndSizes

    text_pad = text_bytes.ljust(max(0x200, ((len(text_bytes) + 0x1FF) // 0x200) * 0x200), b"\x00")
    rdata_pad = rdata_bytes.ljust(max(0x200, ((len(rdata_bytes) + 0x1FF) // 0x200) * 0x200), b"\x00")
    text_raw_off = 0x200
    rdata_raw_off = text_raw_off + len(text_pad)

    sec_text = struct.pack("<8sIIIIIIHHI", b".text\x00\x00\x00", len(text_bytes), 0x1000, len(text_pad), text_raw_off, 0, 0, 0, 0, 0x60000020)
    sec_rdata = struct.pack("<8sIIIIIIHHI", b".rdata\x00\x00", len(rdata_bytes), 0x2000, len(rdata_pad), rdata_raw_off, 0, 0, 0, 0, 0x40000040)

    headers = bytes(mz) + pe_sig + coff + bytes(opt) + sec_text + sec_rdata
    headers = headers.ljust(0x200, b"\x00")
    return headers + text_pad + rdata_pad


def _rip_disp32(instr_va: int, instr_len: int, target_va: int) -> bytes:
    return struct.pack("<i", target_va - (instr_va + instr_len))


class TestScannerX86Decoders(unittest.TestCase):
    def test_classify_modrm_access_vectors(self) -> None:
        self.assertEqual(classify_modrm_access(bytes.fromhex("48898188010000"), 2), ("write", 0, "48 89"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("488b8188010000"), 2), ("read", 0, "48 8b"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("c784248801000001000000"), 1), ("write", 0, "c7 /0"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("488d4110"), 2), ("read", 0, "48 8d"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("f30f118188010000"), 3), ("write", 0, "f3 0f 11"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("f30f108188010000"), 3), ("read", 0, "f3 0f 10"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("81791037130000"), 1), ("read", 0, "81 /7"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("81411037130000"), 1), ("write", 0, "81 /0"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("f7411001000000"), 1), ("read", 0, "f7 /0"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("f75910"), 1), ("write", 0, "f7 /3"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("ff01"), 1), ("write", 0, "ff /0"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("ff5110"), 1), ("read", 0, "ff /2"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("0f944110"), 2), ("write", 0, "0f 94"))
        self.assertEqual(classify_modrm_access(bytes.fromhex("0fb64110"), 2), ("read", 0, "0f b6"))

    def test_classify_imm_hit_vectors(self) -> None:
        self.assertEqual(classify_imm_hit(bytes.fromhex("b837130000"), 1, 4), ("mov_r32_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("41b837130000"), 2, 4), ("mov_r32_imm32", 0))
        imm64 = bytes.fromhex("48b878563412efcdab89")
        self.assertEqual(classify_imm_hit(imm64, 2, 8), ("mov_r64_imm64", 0))
        self.assertIsNone(classify_imm_hit(imm64, 2, 4))  # REX.W rejected for imm32
        self.assertEqual(classify_imm_hit(bytes.fromhex("6837130000"), 1, 4), ("push_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("3d37130000"), 1, 4), ("alu_eax_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("c7818801000037130000"), 6, 4), ("mov_rm_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("81791037130000"), 3, 4), ("cmp_rm_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("69c037130000"), 2, 4), ("imul_rm_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("f7c137130000"), 2, 4), ("test_rm_imm32", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("8379102a"), 3, 1), ("cmp_rm_imm8", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("6a2a"), 1, 1), ("push_imm8", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("b02a"), 1, 1), ("mov_r8_imm8", 0))
        self.assertEqual(classify_imm_hit(bytes.fromhex("c641102a"), 3, 1), ("mov_rm_imm8", 0))
        # Displacement bytes must NOT match as immediate
        self.assertIsNone(classify_imm_hit(bytes.fromhex("488b8137130000"), 3, 4))

    def test_intersect_match_sets_function_and_proximity(self) -> None:
        set_a = [
            {"va": "0x401000", "section": ".text", "function": "fn_shared"},
            {"va": "0x402000", "section": ".text", "function": None},
            {"va": "0x405000", "section": ".text", "function": None},
        ]
        set_b = [
            {"va": "0x401090", "section": ".text", "function": "fn_shared"},
            {"va": "0x402020", "section": ".text", "function": None},
            {"va": "0x405100", "section": ".text", "function": None},
        ]
        res = intersect_match_sets([set_a, set_b], window=64, limit=10)
        self.assertEqual(res["count"], 2)
        self.assertEqual(res["intersections"][0]["match_basis"], "function")
        self.assertEqual(res["intersections"][0]["function"], "fn_shared")
        self.assertEqual(res["intersections"][1]["match_basis"], "window")
        self.assertEqual(res["intersections"][1]["min_distance"], 0x20)


class TestScanV2AndVtable(unittest.TestCase):
    def _create_workspace(self, td: Path, *, schema_b: bool = False) -> tuple[Path, Path, Path]:
        dr = td / ".dirtyroom"
        (dr / "symbols").mkdir(parents=True)
        # Function fn_writer @ 0x401000:
        #   48 89 81 88 01 00 00          mov [rcx+0x188], rax       (write)
        #   c7 84 24 88 01 00 00 37 13 00 00  mov dword [rsp+0x188], 0x1337  (write + imm32)
        #   f3 0f 11 81 88 01 00 00       movss [rcx+0x188], xmm0    (write)
        # Function fn_reader @ 0x401040:
        #   48 8b 81 88 01 00 00          mov rax, [rcx+0x188]       (read)
        #   b8 37 13 00 00                mov eax, 0x1337            (imm32)
        #   48 b8 78 56 34 12 ef cd ab 89 mov rax, 0x89abcdef12345678 (imm64)
        #   81 79 10 37 13 00 00          cmp dword [rcx+0x10], 0x1337 (read + imm32)
        #   48 8b 81 37 13 00 00          mov rax, [rcx+0x1337]      (disp false-pos for imm)
        #   83 79 10 2a                   cmp dword [rcx+0x10], 0x2a (imm8)
        #   48 89 81 90 01 00 00          mov [rcx+0x190], rax       (write disp 0x190)
        # Unattributed pair @ 0x4010c0 & 0x4010d0 (16B apart <= 64B):
        #   48 8b 81 88 01 00 00          mov rax, [rcx+0x188]
        #   48 8b 81 90 01 00 00          mov rax, [rcx+0x190]
        # Far unattributed @ 0x401180 (0xB0 > 64B away)
        text = bytearray(0x200)
        fn1 = bytes.fromhex("48898188010000" "c784248801000037130000" "f30f118188010000")
        fn2 = bytes.fromhex(
            "488b8188010000" "b837130000" "48b878563412efcdab89"
            "81791037130000" "488b8137130000" "8379102a" "48898190010000"
        )
        text[0x00 : len(fn1)] = fn1
        text[0x40 : 0x40 + len(fn2)] = fn2
        text[0xC0 : 0xC7] = bytes.fromhex("488b8188010000")
        text[0xD0 : 0xD7] = bytes.fromhex("488b8190010000")
        text[0x180 : 0x187] = bytes.fromhex("488b8188010000")

        rodata = struct.pack("<QQQ", 0x401000, 0x401040, 0x0)
        bin_p = dr / "target.elf"
        bin_p.write_bytes(_build_elf64(bytes(text), rodata))

        db_p = dr / "symbols" / "target.db"
        conn = sqlite3.connect(str(db_p))
        conn.execute("CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT, sha256 TEXT, file_size INTEGER)")
        conn.execute("INSERT INTO binaries (name, sha256, file_size) VALUES (?, ?, ?)", ("target.elf", "abc", bin_p.stat().st_size))
        conn.execute("CREATE TABLE functions (id INTEGER PRIMARY KEY, name TEXT, address INTEGER, size INTEGER)")
        conn.execute("INSERT INTO functions (name, address, size) VALUES (?, ?, ?)", ("fn_writer", 0x401000, 0x30))
        conn.execute("INSERT INTO functions (name, address, size) VALUES (?, ?, ?)", ("fn_reader", 0x401040, 0x60))
        if schema_b:
            conn.execute("CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, class_name TEXT, demangled_name TEXT, vtable_addr INTEGER)")
            conn.execute("INSERT INTO rtti_classes (class_name, demangled_name, vtable_addr) VALUES (?, ?, ?)", ("CWidget", "ns::CWidget", 0x402000))
        else:
            conn.execute("CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, name TEXT, vtable_address INTEGER)")
            conn.execute("INSERT INTO rtti_classes (name, vtable_address) VALUES (?, ?)", ("CWidget", 0x402000))
        conn.commit()
        conn.close()
        return dr, bin_p, db_p

    def test_scan_disp_access_imm_and_intersect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, bin_p, db_p = self._create_workspace(Path(td))
            conn = sqlite3.connect(str(db_p))
            try:
                writes = scan_disp(bin_p, "0x188", access="write", conn=conn)
                self.assertEqual(writes["count"], 3)
                self.assertTrue(all(m["access"] == "write" for m in writes["matches"]))
                self.assertEqual(writes["matches"][0]["instr_va"], "0x401000")
                self.assertEqual(writes["matches"][0]["opcode"], "48 89")
                self.assertEqual(writes["matches"][1]["opcode"], "c7 /0")
                self.assertEqual(writes["matches"][2]["opcode"], "f3 0f 11")

                reads = scan_disp(bin_p, "0x188", access="read", conn=conn)
                self.assertEqual(reads["count"], 3)
                self.assertTrue(all(m["access"] == "read" for m in reads["matches"]))

                with self.assertRaises(ValueError):
                    scan_disp(bin_p, "0x188", access="bogus", conn=conn)

                imm32 = scan_imm(bin_p, "0x1337", conn=conn)
                # Matches C7 /0 (fn_writer), B8 (fn_reader), 81 /7 (fn_reader); excludes 48 8B 81 disp32!
                self.assertEqual(imm32["count"], 3)
                self.assertEqual({m["encoding"] for m in imm32["matches"]}, {"mov_rm_imm32", "mov_r32_imm32", "cmp_rm_imm32"})

                imm64 = scan_imm(bin_p, "0x89abcdef12345678", conn=conn)
                self.assertEqual(imm64["imm_size"], 8)
                self.assertEqual(imm64["count"], 1)
                self.assertEqual(imm64["matches"][0]["encoding"], "mov_r64_imm64")

                imm8 = scan_imm(bin_p, "0x2a", imm_size="1", conn=conn)
                self.assertEqual(imm8["count"], 1)
                self.assertEqual(imm8["matches"][0]["encoding"], "cmp_rm_imm8")

                # Function-level intersection: disp 0x188 & imm 0x1337 appear in both fn_writer & fn_reader
                inter_fn = scan_intersect(bin_p, [("disp", "0x188"), ("imm", "0x1337")], conn=conn)
                fns = {it["function"] for it in inter_fn["intersections"] if it["match_basis"] == "function"}
                self.assertEqual(fns, {"fn_writer", "fn_reader"})

                # Proximity fallback: unattributed 0x4010c0 (disp @ 0x4010c3) & 0x4010d0 (disp @ 0x4010d3) are 16B apart
                inter_prox = scan_intersect(bin_p, [("disp", "0x188"), ("disp", "0x190")], window=64, conn=conn)
                bases = {(it["match_basis"], it["first_va"]) for it in inter_prox["intersections"]}
                self.assertIn(("function", "0x401043"), bases)
                self.assertIn(("window", "0x4010c3"), bases)
                self.assertNotIn(("window", "0x401183"), bases)

                with self.assertRaises(ValueError):
                    scan_intersect(bin_p, [("disp", "0x188")], conn=conn)
            finally:
                conn.close()

    def test_execute_cmd_vtable_and_scan_v2_cli(self) -> None:
        for schema_b, expected_cls in ((False, "CWidget"), (True, "ns::CWidget")):
            with tempfile.TemporaryDirectory() as td:
                dr, _, _ = self._create_workspace(Path(td), schema_b=schema_b)
                with patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(dr)}):
                    out = io.StringIO()
                    args = argparse.Namespace(query="0x402000", binary="target.elf", limit=16, json=False)
                    with patch("sys.stdout", out):
                        rc = execute_cmd_vtable(args)
                    self.assertEqual(rc, 0)
                    txt = out.getvalue()
                    self.assertNotIn("━━━", txt)
                    self.assertIn(f"vtable 0x402000 ({expected_cls}) [2 slots]", txt)
                    self.assertIn("fn_writer", txt)
                    self.assertIn("fn_reader", txt)

                    out_j = io.StringIO()
                    args_j = argparse.Namespace(query="CWidget", binary="target.elf", limit=16, json=True)
                    with patch("sys.stdout", out_j):
                        rc_j = execute_cmd_vtable(args_j)
                    self.assertEqual(rc_j, 0)
                    data = json.loads(out_j.getvalue())
                    self.assertEqual(data["vtables"][0]["class"], expected_cls)

                    # execute_cmd_scan --intersect with repeatable --disp
                    out_s = io.StringIO()
                    sargs = argparse.Namespace(
                        bytes=None, disp=["0x188", "0x190"], imm=None, vtable=None,
                        intersect=True, window=64, access="all", imm_size="auto",
                        section=None, func=None, binary="target.elf", limit=20, json=True,
                    )
                    with patch("sys.stdout", out_s):
                        rc_s = execute_cmd_scan(sargs)
                    self.assertEqual(rc_s, 0)
                    sdata = json.loads(out_s.getvalue())
                    self.assertEqual(sdata["mode"], "intersect")
                    self.assertGreaterEqual(sdata["count"], 2)


class TestRipRelativeXrefs(unittest.TestCase):
    def _assemble_rip_block(self, text_va: int, target_va: int) -> tuple[bytes, dict[int, str]]:
        buf = bytearray()
        expected: dict[int, str] = {}

        def _emit(prefix_op_modrm: bytes, xref_type: str, trailer: bytes = b"") -> None:
            va = text_va + len(buf)
            instr_len = len(prefix_op_modrm) + 4 + len(trailer)
            buf.extend(prefix_op_modrm)
            buf.extend(_rip_disp32(va, instr_len, target_va))
            buf.extend(trailer)
            expected[va] = xref_type

        _emit(bytes.fromhex("488d05"), "rip:LEA")
        _emit(bytes.fromhex("ff15"), "code:CALL_RIP")
        _emit(bytes.fromhex("488b0d"), "rip:MOV_LOAD")
        _emit(bytes.fromhex("ff25"), "code:JMP_RIP")
        _emit(bytes.fromhex("ff35"), "rip:PUSH")
        _emit(bytes.fromhex("488905"), "rip:MOV_STORE")
        _emit(bytes.fromhex("3b05"), "rip:CMP")
        _emit(bytes.fromhex("c705"), "rip:MOV_STORE", trailer=struct.pack("<I", 0x11223344))
        _emit(bytes.fromhex("833d"), "rip:CMP", trailer=b"\x2a")
        _emit(bytes.fromhex("f30f1005"), "rip:MOV_LOAD")
        return bytes(buf), expected

    def test_elf64_and_pe32plus_rip_xrefs_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # ELF64
            elf_text, elf_expected = self._assemble_rip_block(0x401000, 0x402000)
            elf_rodata = struct.pack("<Q", 0x402000) + b"hello_rip\x00"
            elf_p = root / "rip.elf"
            elf_p.write_bytes(_build_elf64(elf_text, elf_rodata))

            all_refs = find_cross_references(elf_p, 0x402000, "all")
            by_va = {r["from_address"]: r["xref_type"] for r in all_refs}
            for va, xtype in elf_expected.items():
                self.assertEqual(by_va.get(va), xtype, msg=f"mismatch at 0x{va:x}")
            self.assertIn(0x402000, by_va)  # data_ptr in .rodata

            data_refs = find_cross_references(elf_p, 0x402000, "data")
            data_types = {r["xref_type"] for r in data_refs}
            self.assertIn("rip:LEA", data_types)
            self.assertIn("rip:MOV_LOAD", data_types)
            self.assertIn("rip:MOV_STORE", data_types)
            self.assertIn("rip:CMP", data_types)
            self.assertIn("rip:PUSH", data_types)
            self.assertTrue(any(t.startswith("data_ptr") for t in data_types))
            self.assertNotIn("code:CALL_RIP", data_types)
            self.assertNotIn("code:JMP_RIP", data_types)

            code_refs = find_cross_references(elf_p, 0x402000, "code")
            code_types = {r["xref_type"] for r in code_refs}
            self.assertIn("code:CALL_RIP", code_types)
            self.assertIn("code:JMP_RIP", code_types)
            self.assertIn("rip:LEA", code_types)
            self.assertFalse(any(t.startswith("data_ptr") for t in code_types))

            # PE32+ (64-bit)
            pe_base = 0x140000000
            pe_text, pe_expected = self._assemble_rip_block(pe_base + 0x1000, pe_base + 0x2000)
            pe_p = root / "rip.exe"
            pe_p.write_bytes(_build_pe32plus(pe_text, b"pe_str\x00", image_base=pe_base))
            pe_refs = {r["from_address"]: r["xref_type"] for r in find_cross_references(pe_p, pe_base + 0x2000, "all")}
            for va, xtype in pe_expected.items():
                self.assertEqual(pe_refs.get(va), xtype, msg=f"PE mismatch at 0x{va:x}")

    def test_rip_xref_across_1mib_chunk_boundary(self) -> None:
        chunk_size = 1024 * 1024
        text_va = 0x401000
        target_va = 0x600000
        text = bytearray(chunk_size + 64)
        # Place 48 8D 05 <disp32> (7 bytes) straddling exact 1 MiB boundary
        straddle_off = chunk_size - 3
        instr_va = text_va + straddle_off
        text[straddle_off : straddle_off + 7] = bytes.fromhex("488d05") + _rip_disp32(instr_va, 7, target_va)
        with tempfile.TemporaryDirectory() as td:
            elf_p = Path(td) / "boundary.elf"
            elf_p.write_bytes(_build_elf64(bytes(text), b"\x00" * 16, text_va=text_va, rodata_va=target_va))
            refs = find_cross_references(elf_p, target_va, "data")
            self.assertEqual(len(refs), 1)
            self.assertEqual(refs[0]["from_address"], instr_va)
            self.assertEqual(refs[0]["xref_type"], "rip:LEA")
            # Direct helper sanity check
            self.assertIsNone(decode_rip_rel_at(b"\x48\x8d\x04\x00\x00\x00\x00", 2, text_va, 0, target_va))


if __name__ == "__main__":
    unittest.main()
