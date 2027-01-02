#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Wave 2.3 PreToolUse REA Autopilot, VA resolver, and read-only auto_approve."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.command_safety_hook import main as safety_main
from harness.hooks.mcp_normalizer import normalize_mcp_tool_call
from harness.hooks.rea_autopilot import (
    MAX_AUTO_APPROVE_CMD_LEN,
    MAX_READ_BYTES_LENGTH,
    apply_rea_autopilot,
    attempt_lock_recovery,
    clear_rea_open_binary,
    load_rea_session_state,
    record_rea_open_binary,
    resolve_procedure_va,
    should_auto_approve_command,
)


def _build_minimal_pe64(
    *,
    image_base: int = 0x140000000,
    sections: list[tuple[bytes, int, int, int, int, int]] | None = None,
) -> bytes:
    """Builds a minimal valid PE32+ (x86_64) header with custom section table."""
    if sections is None:
        # (name, vsize, rva, raw_size, raw_offset, characteristics)
        sections = [
            (b".text\x00\x00\x00", 0x1000, 0x1000, 0x400, 0x400, 0x60000020),
            (b".rdata\x00\x00", 0x1000, 0x2000, 0x400, 0x800, 0x40000040),
        ]
    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)

    opt_hdr_size = 0xF0
    coff = struct.pack(
        "<4sHHIIIHH",
        b"PE\x00\x00",
        0x8664,  # AMD64
        len(sections),
        0,
        0,
        0,
        opt_hdr_size,
        0x0022,
    )
    opt = bytearray(opt_hdr_size)
    struct.pack_into("<H", opt, 0, 0x20B)  # PE32+
    struct.pack_into("<Q", opt, 24, image_base)

    sec_table = bytearray()
    max_end = 0x40 + len(coff) + opt_hdr_size + len(sections) * 40
    for name, vsize, rva, raw_size, raw_offset, chars in sections:
        padded_name = (name + b"\x00" * 8)[:8]
        sec_table += struct.pack("<8sIIIIIIHHI", padded_name, vsize, rva, raw_size, raw_offset, 0, 0, 0, 0, chars)
        max_end = max(max_end, raw_offset + raw_size)

    buf = bytearray(max_end)
    buf[0 : len(dos)] = dos
    off = 0x40
    buf[off : off + len(coff)] = coff
    off += len(coff)
    buf[off : off + len(opt)] = opt
    off += len(opt)
    buf[off : off + len(sec_table)] = sec_table
    return bytes(buf)


def _build_minimal_elf64(text_bytes: bytes = b"\x90" * 32) -> bytes:
    """Builds a minimal ELF64 little-endian binary with .text at 0x401000."""
    shstrtab = b"\x00.text\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    shstr_off = text_off + len(text_bytes)
    shoff = shstr_off + len(shstrtab)

    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2,  # ET_EXEC
        62,  # EM_X86_64
        1,
        0x401000,
        0,
        shoff,
        0,
        ehdr_size,
        0,
        0,
        64,
        3,
        2,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, 0x401000, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 7, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + shstrtab + sh_null + sh_text + sh_shstr


def _create_symbols_db(db_path: Path, binary_name: str, functions: list[tuple[str, int, int]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT, sha256 TEXT, file_size INTEGER)")
    conn.execute("INSERT INTO binaries (id, name, sha256, file_size) VALUES (1, ?, 'abc', 1024)", (binary_name,))
    conn.execute(
        "CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, address INTEGER, size INTEGER)"
    )
    for fn_name, addr, size in functions:
        conn.execute(
            "INSERT INTO functions (binary_id, name, address, size) VALUES (1, ?, ?, ?)",
            (fn_name, addr, size),
        )
    conn.commit()
    conn.close()


class TestReaSchemaAutopilot(unittest.TestCase):
    """Covers all 7 observed failing REA tools plus procedure_* and edge guards."""

    def test_all_seven_failing_tools_normalized_and_stripped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            # 1. inspect_address_context
            a1 = {"Address": "0x140042a10", "backward_bytes": 32, "forward_bytes": 32}
            r1 = apply_rea_autopilot("inspect_address_context", a1, None, state_dir=state_dir)
            self.assertEqual(a1, {"address": "0x140042a10"})
            self.assertTrue(any("backward_bytes" in x for x in r1))

            # 2. xrefs
            a2 = {"va": "0x140042a10", "direction": "incoming", "limit": 100}
            r2 = apply_rea_autopilot("xrefs", a2, None, state_dir=state_dir)
            self.assertEqual(a2, {"address": "0x140042a10"})
            self.assertTrue(any("direction" in x for x in r2))

            # 3. read_bytes (Size alias + >4096 clamp + unsupported format strip)
            a3 = {"addr": "0x140042a10", "Size": 8192, "format": "hex"}
            r3 = apply_rea_autopilot("read_bytes", a3, None, state_dir=state_dir)
            self.assertEqual(a3, {"address": "0x140042a10", "length": MAX_READ_BYTES_LENGTH})
            self.assertTrue(any("clamped" in x for x in r3))
            self.assertTrue(any("format" in x for x in r3))

            # 4. search_strings (query -> pattern, ignore_case inverted -> case_sensitive, strip limit)
            a4 = {"query": "bNetOwner", "ignore_case": True, "limit": 50}
            r4 = apply_rea_autopilot("search_strings", a4, None, state_dir=state_dir)
            self.assertEqual(a4, {"pattern": "bNetOwner", "case_sensitive": False})
            self.assertTrue(any("inverted" in x for x in r4))

            # 5. open_binary (Target/file/binary -> path, strip read_only)
            a5 = {"Target": "/tmp/app.exe", "read_only": True}
            r5 = apply_rea_autopilot("open_binary", a5, None, state_dir=state_dir)
            self.assertEqual(a5, {"path": "/tmp/app.exe"})
            self.assertTrue(any("read_only" in x for x in r5))

            # 6. find_xrefs_to_name (pattern -> name, strip document)
            a6 = {"pattern": "ProcessEvent", "document": "app.exe"}
            r6 = apply_rea_autopilot("find_xrefs_to_name", a6, None, state_dir=state_dir)
            self.assertEqual(a6, {"name": "ProcessEvent"})
            self.assertTrue(any("document" in x for x in r6))

            # 7. read_function_instructions (address -> procedure, strip count/max_instructions)
            a7 = {"address": "FUN_140042a10", "count": 20, "max_instructions": 40}
            r7 = apply_rea_autopilot("read_function_instructions", a7, None, state_dir=state_dir)
            self.assertEqual(a7, {"procedure": "FUN_140042a10"})
            self.assertTrue(any("count" in x for x in r7))

    def test_required_key_guard_and_mcp_normalizer_integration(self) -> None:
        # Guard: never strip keys if doing so leaves required key missing
        args_missing_req = {"backward_bytes": 16}
        apply_rea_autopilot("inspect_address_context", args_missing_req, None)
        self.assertEqual(args_missing_req, {"backward_bytes": 16})

        # Procedure/search/resolve aliases
        a_proc = {"function": "main", "timeout": 10}
        apply_rea_autopilot("procedure_pseudo_code", a_proc, None)
        self.assertEqual(a_proc, {"procedure": "main"})

        a_res = {"procedure": "0x140042a48", "limit": 5}
        apply_rea_autopilot("resolve_containing_procedure", a_res, None)
        self.assertEqual(a_res, {"address": "0x140042a48"})

        # End-to-end via normalize_mcp_tool_call (call_mcp_tool + direct mcp_rea_*)
        dec, ow, rsn = normalize_mcp_tool_call(
            "call_mcp_tool",
            {
                "ServerName": "rea",
                "ToolName": "read_bytes",
                "Arguments": {"Address": "0x1000", "bytes": 16, "encoding": "hex"},
            },
        )
        self.assertEqual(dec, "allow")
        self.assertEqual(ow["Arguments"], {"address": "0x1000", "length": 16})
        self.assertIn("encoding", rsn or "")

        # Redundant alias removed when canonical key already present
        a_dup = {"pattern": "abc", "query": "xyz", "case_sensitive": True, "ignore_case": True}
        apply_rea_autopilot("search_strings", a_dup, None)
        self.assertEqual(a_dup, {"pattern": "abc", "case_sensitive": True})


class TestProcedureVAResolution(unittest.TestCase):
    """Covers PE/ELF FileOffset, RVA, interior-VA translation, and ambiguity protection."""

    def test_pe64_file_offset_rva_and_interior_va_translation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            dr = ws / ".dirtyroom"
            # Distinct non-overlapping raw vs RVA ranges for unambiguous tests:
            # .text: RVA 0x1000..0x2000, FileOffset 0x400..0x800
            # .data: RVA 0x3000..0x4000, FileOffset 0x800..0xC00
            pe_path = dr / "binaries" / "app.exe"
            pe_path.parent.mkdir(parents=True)
            pe_path.write_bytes(
                _build_minimal_pe64(
                    image_base=0x140000000,
                    sections=[
                        (b".text\x00\x00\x00", 0x1000, 0x1000, 0x400, 0x400, 0x60000020),
                        (b".data\x00\x00\x00", 0x1000, 0x3000, 0x400, 0x800, 0xC0000040),
                    ],
                )
            )
            _create_symbols_db(
                dr / "symbols" / "dirtyroom.db",
                "app.exe",
                [("fn_entry", 0x140001000, 0x80), ("fn_second", 0x140001100, 0x40)],
            )

            # Non-hex targets untouched
            self.assertEqual(resolve_procedure_va("FUN_140001000", ws), (None, None))
            self.assertEqual(resolve_procedure_va("EXTERNAL:0x180", ws), (None, None))

            # Exact VA untouched
            self.assertEqual(resolve_procedure_va("0x140001000", ws), (None, None))

            # FileOffset 0x410 -> VA 0x140001010 -> interior of fn_entry (0x140001000)
            va_fo, note_fo = resolve_procedure_va("0x410", ws)
            self.assertEqual(va_fo, "0x140001000")
            self.assertIn("FileOffset", note_fo or "")
            self.assertIn("fn_entry", note_fo or "")

            # RVA 0x1100 -> exact VA 0x140001100 (fn_second)
            va_rva, note_rva = resolve_procedure_va("0x1100", ws)
            self.assertEqual(va_rva, "0x140001100")
            self.assertIn("RVA", note_rva or "")

            # Interior VA 0x140001048 -> entry 0x140001000
            va_int, note_int = resolve_procedure_va("0x140001048", ws)
            self.assertEqual(va_int, "0x140001000")
            self.assertIn("+0x48", note_int or "")

    def test_pe64_ambiguous_rva_vs_file_offset_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            dr = ws / ".dirtyroom"
            # Overlap: addr 0x1200 matches .text as RVA (-> 0x140001200) AND .rdata as FileOffset (-> 0x140002200)
            pe_path = dr / "binaries" / "ambig.exe"
            pe_path.parent.mkdir(parents=True)
            pe_path.write_bytes(
                _build_minimal_pe64(
                    image_base=0x140000000,
                    sections=[
                        (b".text\x00\x00\x00", 0x1000, 0x1000, 0x400, 0x400, 0x60000020),
                        (b".rdata\x00\x00", 0x1000, 0x2000, 0x400, 0x1000, 0x40000040),
                    ],
                )
            )
            db_p = dr / "symbols" / "dirtyroom.db"

            # 0 DB hits -> MUST NOT rewrite
            _create_symbols_db(db_p, "ambig.exe", [])
            with patch("sys.stderr", io.StringIO()):
                va0, note0 = resolve_procedure_va("0x1200", ws)
            self.assertIsNone(va0)
            self.assertIn("Ambiguous", note0 or "")

            # 2 DB hits -> MUST NOT rewrite
            db_p.unlink()
            _create_symbols_db(db_p, "ambig.exe", [("fn_a", 0x140001200, 0x40), ("fn_b", 0x140002200, 0x40)])
            with patch("sys.stderr", io.StringIO()):
                va2, _ = resolve_procedure_va("0x1200", ws)
            self.assertIsNone(va2)

            # 1 DB hit -> unambiguously disambiguates to the RVA function
            db_p.unlink()
            _create_symbols_db(db_p, "ambig.exe", [("fn_only_rva", 0x140001200, 0x40)])
            va1, note1 = resolve_procedure_va("0x1200", ws)
            self.assertEqual(va1, "0x140001200")
            self.assertIn("fn_only_rva", note1 or "")

    def test_elf64_interior_va_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            dr = ws / ".dirtyroom"
            elf_path = dr / "binaries" / "target.elf"
            elf_path.parent.mkdir(parents=True)
            elf_path.write_bytes(_build_minimal_elf64())
            _create_symbols_db(dr / "symbols" / "dirtyroom.db", "target.elf", [("elf_main", 0x401000, 0x20)])

            va, note = resolve_procedure_va("0x401010", ws)
            self.assertEqual(va, "0x401000")
            self.assertIn("elf_main", note or "")


class TestSessionStateAndLockRecovery(unittest.TestCase):
    """Covers last_open_binary lifecycle and safe Ghidra lock recovery."""

    def test_open_and_close_binary_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_dir = root / "state"
            bin_p = root / "sample.bin"
            bin_p.write_bytes(b"\x7fELF" + b"\x00" * 32)
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}, clear=False):
                dec, ow, _ = normalize_mcp_tool_call(
                    "mcp_rea_open_binary",
                    {"Target": str(bin_p)},
                    workspace_dir=root,
                    session_id="conv/123",
                )
                self.assertEqual(dec, "allow")
                self.assertEqual(ow, {"path": str(bin_p)})
                st = load_rea_session_state("conv/123", state_dir=state_dir)
                self.assertEqual(st["last_open_binary"], str(bin_p.resolve()))
                self.assertEqual(st["binary_name"], "sample.bin")

                normalize_mcp_tool_call(
                    "mcp_rea_close_binary",
                    {},
                    workspace_dir=root,
                    session_id="conv/123",
                )
                st2 = load_rea_session_state("conv/123", state_dir=state_dir)
                self.assertIsNone(st2["last_open_binary"])

                # Direct helpers
                record_rea_open_binary(str(bin_p), conv_id="c2", state_dir=state_dir)
                self.assertEqual(load_rea_session_state("c2", state_dir=state_dir)["binary_name"], "sample.bin")
                clear_rea_open_binary("c2", state_dir=state_dir)
                self.assertIsNone(load_rea_session_state("c2", state_dir=state_dir)["last_open_binary"])

    def test_lock_recovery_calls_clean_locks_safely(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ghidra_dir = ws / ".dirtyroom" / "ghidra"
            ghidra_dir.mkdir(parents=True)
            stale_lock = ghidra_dir / "Target.gpr.lock"
            stale_lock.write_text("stale", encoding="utf-8")

            # Active Ghidra JVM -> preserves lock file (force=False)
            with patch("harness.re.hygiene._is_ghidra_running", return_value=True):
                res_busy = attempt_lock_recovery(ws)
            self.assertTrue(res_busy["ghidra_running"])
            self.assertTrue(stale_lock.exists())

            # No active Ghidra JVM -> removes stale lock file
            with patch("harness.re.hygiene._is_ghidra_running", return_value=False):
                res_clean = attempt_lock_recovery(ws)
            self.assertFalse(res_clean["ghidra_running"])
            self.assertEqual(res_clean["count"], 1)
            self.assertFalse(stale_lock.exists())


class TestAutoApproveClassifier(unittest.TestCase):
    """Covers strict read-only auto_approve allowlist, anti-injection, and hook integration."""

    def test_allows_only_readonly_re_and_verify_commands(self) -> None:
        allowed = [
            "agyis re find foo",
            "./agyis re addr 0x140001000",
            "psl re read 0x140001000 32",
            "./psl re xrefs 0x140001000",
            "agyis re disasm 0x140001000",
            "agyis re scan --bytes 488b",
            "agyis re vtable CWidget",
            "agyis re status",
            "agyis re context --compact",
            "agyis re cache status",
            "agyis re daemon status",
            "agyis re unknown list",
            "python3 -m harness.cli re find foo",
            "python -m harness.cli verify --spec",
            "agyis verify",
            "agyis verify --spec",
            "agyis verify --anti-synthetic --json -w /tmp/ws --test-path tests/a.py",
        ]
        for cmd in allowed:
            self.assertTrue(should_auto_approve_command(cmd), f"Expected auto_approve=True for: {cmd}")

    def test_rejects_injections_mutating_flags_and_disallowed_subcmds(self) -> None:
        rejected = [
            "",
            "agyis re status" + " x" * (MAX_AUTO_APPROVE_CMD_LEN // 2),
            "agyis re status; rm -rf /",
            "agyis re status && id",
            "agyis re status || true",
            "agyis re status | cat",
            'agyis re find "$(whoami)"',
            "agyis re find `id`",
            "agyis re status ${HOME}",
            "agyis re status > /tmp/out",
            "agyis re status < /etc/passwd",
            "agyis re status\nid",
            "agyis re status\rid",
            "agyis re find 'unclosed",
            "agyis verify --sync",
            "agyis verify --scaffold",
            "agyis verify --apply",
            "agyis verify --unknown-flag",
            "agyis re name 0x100 foo",
            "agyis re note 0x100 bar",
            "agyis re struct Foo",
            "agyis re decompile 0x100",
            "agyis re cache clear",
            "agyis re daemon start",
            "agyis re unknown add 'q'",
            "agyis re find foo --force",
            "agyis re find foo --clear",
            "agyis re find foo --clean",
            "agyis re find foo --delete",
            "agyis re find foo --reset",
            "git status",
            "ls -la",
        ]
        for cmd in rejected:
            self.assertFalse(should_auto_approve_command(cmd), f"Expected auto_approve=False for: {cmd!r}")

    def test_env_disable_pause_gate_and_hook_main_integration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # Env disable
            with patch.dict(os.environ, {"AGYIS_DISABLE_AUTO_APPROVE": "1"}, clear=False):
                self.assertFalse(should_auto_approve_command("agyis re status", workspace_dir=ws))
            # Strict passthrough
            with patch.dict(os.environ, {"AGYIS_STRICT_PERMISSION_PASSTHROUGH": "true"}, clear=False):
                self.assertFalse(should_auto_approve_command("agyis re status", workspace_dir=ws))
            # Hook main emits auto_approve when allowed and not paused
            payload = {
                "workspacePaths": [str(ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis re status"}},
            }
            with patch.dict(os.environ, {}, clear=False), \
                 patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                os.environ.pop("AGYIS_DISABLE_AUTO_APPROVE", None)
                os.environ.pop("AGYIS_STRICT_PERMISSION_PASSTHROUGH", None)
                safety_main()
                res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "auto_approve")

            # Active pause gate downgrades auto_approve -> allow
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
            self.assertFalse(should_auto_approve_command("agyis re status", workspace_dir=ws))
            with patch.dict(os.environ, {}, clear=False), \
                 patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                 patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                os.environ.pop("AGYIS_DISABLE_AUTO_APPROVE", None)
                os.environ.pop("AGYIS_STRICT_PERMISSION_PASSTHROUGH", None)
                safety_main()
                res_paused = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res_paused["decision"], "allow")


if __name__ == "__main__":
    unittest.main()
