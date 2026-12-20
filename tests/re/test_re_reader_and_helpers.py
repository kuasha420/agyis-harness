#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for `harness.re.reader` and `harness.re.cli_helpers` (Wave 4.1)."""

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

from harness.re.address import parse_binary_sections
from harness.re.cli_helpers import (
    add_binary_flag,
    add_limit_flag,
    load_dirtyroom_env,
    parse_va_or_range,
    resolve_binary_id_by_name,
)
from harness.re.reader import (
    MAX_READ_BYTES,
    execute_cmd_read,
    read_binary_at,
    read_binary_batch,
    va_to_file_offset,
)

# .rodata layout @ 0x402000 for synthetic ELF64
_OFF_VT = 0x00          # 2x uint64 code ptrs + 1x uint64 non-code sentinel (24B)
_OFF_PTR_TO_VT = 0x18   # ptr -> 0x402000 (for --deref 1/2)
_OFF_PTR_TO_PTR = 0x20  # ptr -> 0x402028 (ptr -> cstr)
_OFF_PTR_TO_CSTR = 0x28 # ptr -> 0x402040 ("hello_world\0")
_OFF_PTR_NULL = 0x30    # null pointer
_OFF_PTR_UNMAP = 0x38   # ptr -> 0xdeadbeef
_OFF_CSTR = 0x40        # b"hello_world\x00" (12B)
_OFF_UTF16 = 0x50       # "Agyis\x00" UTF-16-LE (12B)
_OFF_I32 = 0x60         # -42 (4B)
_OFF_F32 = 0x64         # 3.5 (4B)
_OFF_U8 = 0x68          # 0xAB (1B)
_OFF_U16 = 0x6A         # 0xBEEF (2B)
_OFF_U32 = 0x6C         # 0x12345678 (4B)
_OFF_U64 = 0x70         # 0x0102030405060708 (8B)
_OFF_UNTERM = 0x78      # 8 non-NUL bytes at end of .rodata


def _build_elf64_with_bss(text_bytes: bytes, rodata_bytes: bytes) -> bytes:
    """Build synthetic ELF64 LE: .text @ 0x401000, .rodata @ 0x402000, .bss @ 0x403000."""
    shstrtab = b"\x00.text\x00.rodata\x00.bss\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    rodata_off = text_off + len(text_bytes)
    shstr_off = rodata_off + len(rodata_bytes)
    shoff = shstr_off + len(shstrtab)

    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2, 62, 1, 0x401000, 0, shoff, 0, ehdr_size, 0, 0, 64, 5, 4,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, 0x401000, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_rodata = struct.pack("<IIQQQQIIQQ", 7, 1, 0x2, 0x402000, rodata_off, len(rodata_bytes), 0, 0, 8, 0)
    # SHT_NOBITS (8), SHF_ALLOC|SHF_WRITE (0x3)
    sh_bss = struct.pack("<IIQQQQIIQQ", 15, 8, 0x3, 0x403000, shstr_off, 0x100, 0, 0, 16, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 20, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + rodata_bytes + shstrtab + sh_null + sh_text + sh_rodata + sh_bss + sh_shstr


def _build_pe32plus(text_bytes: bytes, rdata_bytes: bytes, image_base: int = 0x140000000) -> bytes:
    """Build synthetic PE32+ (x86-64): .text RVA 0x1000, .rdata RVA 0x2000."""
    e_lfanew = 0x40
    dos_hdr = bytearray(e_lfanew)
    dos_hdr[:2] = b"MZ"
    struct.pack_into("<I", dos_hdr, 0x3C, e_lfanew)

    opt_hdr_size = 0xF0
    coff = b"PE\x00\x00" + struct.pack("<HHIIIHH", 0x8664, 2, 0, 0, 0, opt_hdr_size, 0x22)
    opt = bytearray(opt_hdr_size)
    struct.pack_into("<H", opt, 0, 0x20B)       # PE32+
    struct.pack_into("<Q", opt, 24, image_base) # ImageBase

    text_off = 0x200
    rdata_off = 0x300
    sec_text = struct.pack(
        "<8sIIIIIIHHI", b".text\x00\x00\x00", len(text_bytes), 0x1000, len(text_bytes), text_off,
        0, 0, 0, 0, 0x60000020,
    )
    sec_rdata = struct.pack(
        "<8sIIIIIIHHI", b".rdata\x00\x00", len(rdata_bytes), 0x2000, len(rdata_bytes), rdata_off,
        0, 0, 0, 0, 0x40000040,
    )
    buf = bytearray(rdata_off + len(rdata_bytes))
    buf[: len(dos_hdr)] = dos_hdr
    buf[e_lfanew : e_lfanew + len(coff)] = coff
    opt_start = e_lfanew + len(coff)
    buf[opt_start : opt_start + len(opt)] = opt
    sec_start = opt_start + opt_hdr_size
    buf[sec_start : sec_start + 40] = sec_text
    buf[sec_start + 40 : sec_start + 80] = sec_rdata
    buf[text_off : text_off + len(text_bytes)] = text_bytes
    buf[rdata_off : rdata_off + len(rdata_bytes)] = rdata_bytes
    return bytes(buf)


def _build_rodata_payload() -> bytes:
    buf = bytearray(0x80)
    struct.pack_into("<QQQ", buf, _OFF_VT, 0x401000, 0x401008, 0x402040)
    struct.pack_into("<Q", buf, _OFF_PTR_TO_VT, 0x402000)
    struct.pack_into("<Q", buf, _OFF_PTR_TO_PTR, 0x402000 + _OFF_PTR_TO_CSTR)
    struct.pack_into("<Q", buf, _OFF_PTR_TO_CSTR, 0x402000 + _OFF_CSTR)
    struct.pack_into("<Q", buf, _OFF_PTR_NULL, 0)
    struct.pack_into("<Q", buf, _OFF_PTR_UNMAP, 0xDEADBEEF)
    cstr = b"hello_world\x00"
    buf[_OFF_CSTR : _OFF_CSTR + len(cstr)] = cstr
    u16 = "Agyis\x00".encode("utf-16-le")
    buf[_OFF_UTF16 : _OFF_UTF16 + len(u16)] = u16
    struct.pack_into("<i", buf, _OFF_I32, -42)
    struct.pack_into("<f", buf, _OFF_F32, 3.5)
    struct.pack_into("<B", buf, _OFF_U8, 0xAB)
    struct.pack_into("<H", buf, _OFF_U16, 0xBEEF)
    struct.pack_into("<I", buf, _OFF_U32, 0x12345678)
    struct.pack_into("<Q", buf, _OFF_U64, 0x0102030405060708)
    buf[_OFF_UNTERM : _OFF_UNTERM + 8] = b"ABCDEFGH"
    return bytes(buf)


def _init_test_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE functions (binary_id INTEGER, name TEXT, address INTEGER, size INTEGER);
        INSERT INTO binaries (id, name) VALUES (1, 'target.elf');
        INSERT INTO binaries (id, name) VALUES (2, 'GameClient.exe');
        INSERT INTO functions (binary_id, name, address, size) VALUES (1, 'fn_main', 4198400, 8);
        INSERT INTO functions (binary_id, name, address, size) VALUES (1, 'fn_sub', 4198408, 8);
        INSERT INTO functions (binary_id, name, address, size) VALUES (2, 'pe_entry', 5368713216, 16);
        """
    )
    return conn


class TestReCliHelpers(unittest.TestCase):
    def test_load_dirtyroom_env_allowlist_and_no_shell_exec(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dr = root / ".dirtyroom"
            dr.mkdir()
            sentinel = root / "pwned"
            (dr / "dirtyroom.env").write_text(
                "\n".join([
                    "# comment",
                    "export AGYIS_RE_BINARY='target.elf'",
                    f"export REA_GHIDRA_PROJECT_DIR=\"{root / 'ghidra'}\"",
                    f"export UNSAFE_KEY=$(touch {sentinel})",
                    "export PATH=/tmp/evil",
                    "PROFILE=fast",
                ]) + "\n",
                encoding="utf-8",
            )
            saved = {k: os.environ.pop(k, None) for k in ("AGYIS_RE_BINARY", "REA_GHIDRA_PROJECT_DIR", "PROFILE", "UNSAFE_KEY")}
            try:
                loaded = load_dirtyroom_env(root)
                self.assertEqual(loaded["AGYIS_RE_BINARY"], "target.elf")
                self.assertEqual(loaded["PROFILE"], "fast")
                self.assertNotIn("UNSAFE_KEY", loaded)
                self.assertNotIn("PATH", loaded)
                self.assertEqual(os.environ.get("AGYIS_RE_BINARY"), "target.elf")
                self.assertIsNone(os.environ.get("UNSAFE_KEY"))
                self.assertFalse(sentinel.exists())
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_parse_va_or_range(self) -> None:
        self.assertEqual(parse_va_or_range("0x401000"), (0x401000, None))
        self.assertEqual(parse_va_or_range("0x401000..0x401040"), (0x401000, 0x40))
        self.assertEqual(parse_va_or_range("0x401000+0x20"), (0x401000, 0x20))
        for bad in ("", "0x401040..0x401000", "0x401000..0x401000", f"0x401000+{MAX_READ_BYTES + 1}", "not_a_va", "0x401000+0"):
            with self.assertRaises(ValueError, msg=bad):
                parse_va_or_range(bad)

    def test_resolve_binary_id_and_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conn = _init_test_db(Path(td) / "dirtyroom.db")
            try:
                self.assertEqual(resolve_binary_id_by_name(conn, "target.elf"), 1)
                self.assertEqual(resolve_binary_id_by_name(conn, "/opt/bins/target.elf"), 1)
                self.assertEqual(resolve_binary_id_by_name(conn, "TARGET.ELF"), 1)
                self.assertEqual(resolve_binary_id_by_name(conn, "gameclient"), 2)
                self.assertIsNone(resolve_binary_id_by_name(conn, "nonexistent.bin"))
                self.assertIsNone(resolve_binary_id_by_name(None, "target.elf"))
            finally:
                conn.close()

        parser = argparse.ArgumentParser()
        add_binary_flag(parser)
        add_limit_flag(parser, default=25)
        ns = parser.parse_args(["-b", "foo.exe", "--lines", "12"])
        self.assertEqual(ns.binary, "foo.exe")
        self.assertEqual(ns.limit, 12)
        ns2 = parser.parse_args(["--bin", "bar.elf", "-n", "7"])
        self.assertEqual(ns2.binary, "bar.elf")
        self.assertEqual(ns2.limit, 7)


class TestReBinaryReader(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.elf_path = self.root / "target.elf"
        self.elf_path.write_bytes(_build_elf64_with_bss(b"\x90" * 16, _build_rodata_payload()))
        pe_rdata = struct.pack("<Q", 0x140001000) + b"pe_hi\x00\x00\x00"
        self.pe_path = self.root / "GameClient.exe"
        self.pe_path.write_bytes(_build_pe32plus(b"\xC3" * 16, pe_rdata))
        self.conn = _init_test_db(self.root / "dirtyroom.db")

    def tearDown(self) -> None:
        self.conn.close()
        self._td.cleanup()

    def test_all_11_read_modes_elf64(self) -> None:
        base = 0x402000
        self.assertEqual(read_binary_at(self.elf_path, base, length=8, as_type="hex")["bytes_read"], 8)
        self.assertEqual(read_binary_at(self.elf_path, base + _OFF_U8, as_type="u8")["value"], 0xAB)
        self.assertEqual(read_binary_at(self.elf_path, base + _OFF_U16, as_type="u16")["value"], 0xBEEF)
        self.assertEqual(read_binary_at(self.elf_path, base + _OFF_U32, as_type="u32")["value"], 0x12345678)
        self.assertEqual(read_binary_at(self.elf_path, base + _OFF_U64, as_type="u64")["value"], 0x0102030405060708)
        self.assertEqual(read_binary_at(self.elf_path, base + _OFF_I32, as_type="i32")["value"], -42)
        self.assertAlmostEqual(read_binary_at(self.elf_path, base + _OFF_F32, as_type="f32")["value"], 3.5)

        ptr_res = read_binary_at(self.elf_path, base + _OFF_VT, as_type="ptr", conn=self.conn)
        self.assertEqual(ptr_res["value"], "0x401000")
        self.assertEqual(ptr_res["symbol"]["name"], "fn_main")

        cstr_res = read_binary_at(self.elf_path, base + _OFF_CSTR, as_type="cstr")
        self.assertEqual(cstr_res["value"], "hello_world")
        self.assertTrue(cstr_res["terminated"])
        self.assertEqual(cstr_res["byte_len"], 11)

        unterm_res = read_binary_at(self.elf_path, base + _OFF_UNTERM, length=8, as_type="cstr")
        self.assertEqual(unterm_res["value"], "ABCDEFGH")
        self.assertFalse(unterm_res["terminated"])

        utf16_res = read_binary_at(self.elf_path, base + _OFF_UTF16, as_type="utf16")
        self.assertEqual(utf16_res["value"], "Agyis")
        self.assertTrue(utf16_res["terminated"])

        vt_res = read_binary_at(self.elf_path, base + _OFF_VT, as_type="vtable", conn=self.conn)
        self.assertEqual(vt_res["slot_count"], 2)
        self.assertEqual(vt_res["slots"][0]["function"], "fn_main")
        self.assertEqual(vt_res["slots"][1]["function"], "fn_sub")

    def test_deref_chains_and_bss_unmapped(self) -> None:
        base = 0x402000
        d1 = read_binary_at(self.elf_path, base + _OFF_PTR_TO_CSTR, as_type="cstr", deref=1)
        self.assertTrue(d1["mapped"])
        self.assertEqual(d1["value"], "hello_world")
        self.assertEqual(len(d1["deref_chain"]), 2)

        d2 = read_binary_at(self.elf_path, base + _OFF_PTR_TO_PTR, as_type="cstr", deref=2)
        self.assertTrue(d2["mapped"])
        self.assertEqual(d2["value"], "hello_world")
        self.assertEqual(len(d2["deref_chain"]), 3)

        d_null = read_binary_at(self.elf_path, base + _OFF_PTR_NULL, as_type="u32", deref=1)
        self.assertFalse(d_null["mapped"])
        self.assertIn("null or unmapped", d_null["error"])

        d_unmap = read_binary_at(self.elf_path, base + _OFF_PTR_UNMAP, as_type="u32", deref=2)
        self.assertFalse(d_unmap["mapped"])

        info = parse_binary_sections(self.elf_path)
        fo, sec, max_b = va_to_file_offset(info, 0x403000)
        self.assertIsNone(fo)
        self.assertEqual(sec["name"], ".bss")
        self.assertEqual(max_b, 0)

        bss_res = read_binary_at(self.elf_path, 0x403000, as_type="u32")
        self.assertFalse(bss_res["mapped"])
        self.assertIn(".bss", bss_res["error"])

    def test_pe32plus_and_execute_cmd_read_batch_and_range(self) -> None:
        pe_ptr = read_binary_at(self.pe_path, 0x140002000, as_type="ptr", conn=self.conn)
        self.assertEqual(pe_ptr["value"], "0x140001000")
        self.assertEqual(pe_ptr["symbol"]["name"], "pe_entry")
        self.assertEqual(read_binary_at(self.pe_path, 0x140002008, as_type="cstr")["value"], "pe_hi")

        batch = read_binary_batch(self.elf_path, [(0x402000, 16), (0x402040, 12)], as_type="hex")
        self.assertEqual(len(batch), 2)
        self.assertEqual(batch[0]["bytes_read"], 16)
        self.assertEqual(batch[1]["bytes_read"], 12)

        out_json = io.StringIO()
        ns_multi = argparse.Namespace(
            targets=["0x402000..0x402010", "0x402040"],
            binary="target.elf", length=12, as_type="hex", deref=0, endian="little", json=True,
        )
        with patch("harness.re.reader.resolve_binary_path", return_value=self.elf_path), patch("sys.stdout", out_json):
            rc = execute_cmd_read(ns_multi, conn=self.conn)
        self.assertEqual(rc, 0)
        payload = json.loads(out_json.getvalue())
        self.assertTrue(payload["batch"])
        self.assertEqual(payload["count"], 2)

        out_text = io.StringIO()
        ns_single = argparse.Namespace(
            targets=["0x402040"],
            binary="target.elf", length=None, as_type="cstr", deref=0, endian="little", json=False,
        )
        with patch("harness.re.reader.resolve_binary_path", return_value=self.elf_path), patch("sys.stdout", out_text):
            rc2 = execute_cmd_read(ns_single, conn=self.conn)
        self.assertEqual(rc2, 0)
        txt = out_text.getvalue()
        self.assertIn("hello_world", txt)
        self.assertNotIn("━━━", txt)


if __name__ == "__main__":
    unittest.main()
