#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic integration tests for Wave 4B: RE CLI ergonomics, multi-VA, and vault hook."""

from __future__ import annotations

from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch

from harness.commands import re as re_cli
from harness.hooks.command_safety_hook import main as run_command_safety_hook, sanitize_command
from harness.re.cli_helpers import dirtyroom_env_scope
from harness.re.cli_parsers import build_re_parser
from harness.re.scaffold import scaffold_dirtyroom


def _build_elf64(text_bytes: bytes, rodata_bytes: bytes) -> bytes:
    shstrtab = b"\x00.text\x00.rodata\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    rodata_off = text_off + len(text_bytes)
    shstr_off = rodata_off + len(rodata_bytes)
    shoff = shstr_off + len(shstrtab)
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        2, 62, 1, 0x401000, 0, shoff, 0, ehdr_size, 0, 0, 64, 4, 3,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, 0x401000, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_rodata = struct.pack("<IIQQQQIIQQ", 7, 1, 0x2, 0x402000, rodata_off, len(rodata_bytes), 0, 0, 8, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 15, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + rodata_bytes + shstrtab + sh_null + sh_text + sh_rodata + sh_shstr


def _build_udp_pcap(payloads: list[bytes], *, port: int = 7777) -> bytes:
    """Build a classic little-endian libpcap with Ethernet/IPv4/UDP frames."""
    ghdr = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    chunks = [ghdr]
    for idx, payload in enumerate(payloads):
        eth = b"\x00\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\x08\x00"
        udp_len = 8 + len(payload)
        ip_len = 20 + udp_len
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, ip_len, idx, 0, 64, 17, 0, b"\x7f\x00\x00\x01", b"\x7f\x00\x00\x01")
        udp = struct.pack("!HHHH", 50000, port, udp_len, 0)
        frame = eth + ip + udp + payload
        chunks.append(struct.pack("<IIII", 1700000000 + idx, 0, len(frame), len(frame)) + frame)
    return b"".join(chunks)


class TestReCliErgonomicsAndVaultHook(unittest.TestCase):
    def _setup_workspace(self, td: Path) -> tuple[Path, Path, Path]:
        info = scaffold_dirtyroom(td, project_name="W4B")
        dr = Path(info["dirtyroom_root"])
        db_p = Path(info["db_path"])
        self.assertTrue((dr / "pcaps" / "vault").is_dir())

        text = bytes.fromhex("488d05f90f0000" "488b8188010000" "c7818801000037130000" "90909090")
        rodata = struct.pack("<QQ", 0x401000, 0x0) + b"agyis_w4\x00"
        bin_p = dr / "binaries" / "app.elf"
        bin_p.parent.mkdir(parents=True, exist_ok=True)
        bin_p.write_bytes(_build_elf64(text, rodata))

        conn = sqlite3.connect(str(db_p))
        conn.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES (?, ?, ?, ?)", ("app.elf", "a" * 64, bin_p.stat().st_size, "2026-12-20T00:00:00Z"))
        conn.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES (?, ?, ?, ?)", ("other.elf", "b" * 64, 128, "2026-12-20T00:00:00Z"))
        bid_app = conn.execute("SELECT id FROM binaries WHERE name='app.elf'").fetchone()[0]
        bid_other = conn.execute("SELECT id FROM binaries WHERE name='other.elf'").fetchone()[0]
        conn.execute("INSERT INTO functions (binary_id, name, address, size, created_at) VALUES (?, ?, ?, ?, ?)", (bid_app, "fn_shared", 0x401000, 32, "2026-12-20T00:00:00Z"))
        conn.execute("INSERT INTO functions (binary_id, name, address, size, created_at) VALUES (?, ?, ?, ?, ?)", (bid_other, "fn_shared", 0x501000, 32, "2026-12-20T00:00:00Z"))
        conn.commit()
        conn.close()
        return dr, bin_p, db_p

    def _run_re(self, argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        buf = io.StringIO()
        with patch("sys.stdout", buf), patch.dict(os.environ, env, clear=False):
            rc = re_cli.main(argv)
        return rc, buf.getvalue()

    def test_find_binary_scope_no_banner_and_dirtyroom_env_autoload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            dr, _, _ = self._setup_workspace(ws)
            prev_cwd = Path.cwd()
            os.chdir(ws)
            env_clean = {k: v for k, v in os.environ.items() if k not in ("AGYIS_DIRTYROOM", "REA_DIRTYROOM", "REA_GHIDRA_PROJECT_DIR")}
            try:
                with patch.dict(os.environ, env_clean, clear=True):
                    seen_inside: dict[str, str | None] = {}
                    orig_find = re_cli.cmd_find

                    def _spy_find(args: object) -> int:
                        seen_inside["AGYIS_DIRTYROOM"] = os.environ.get("AGYIS_DIRTYROOM")
                        return orig_find(args)  # type: ignore[arg-type]

                    buf = io.StringIO()
                    with patch("sys.stdout", buf), patch.object(re_cli, "cmd_find", side_effect=_spy_find):
                        rc = re_cli.main(["find", "fn_shared", "--bin", "app.elf", "-n", "5"])
                    self.assertEqual(rc, 0)
                    txt = buf.getvalue()
                    self.assertNotIn("━━━", txt)
                    self.assertIn("find 'fn_shared': 1 match(es)", txt)
                    self.assertIn("0x0000000000401000", txt)
                    self.assertNotIn("0x0000000000501000", txt)
                    # Loaded inside main(), restored cleanly on return (zero cross-call pollution)
                    self.assertEqual(seen_inside["AGYIS_DIRTYROOM"], str(dr))
                    self.assertNotIn("AGYIS_DIRTYROOM", os.environ)
                    self.assertNotIn("REA_GHIDRA_PROJECT_DIR", os.environ)

                    # Pre-existing caller env vars must be preserved untouched
                    os.environ["REA_GHIDRA_PROJECT_DIR"] = "/caller/override"
                    with dirtyroom_env_scope(ws):
                        self.assertEqual(os.environ.get("AGYIS_DIRTYROOM"), str(dr))
                        self.assertEqual(os.environ.get("REA_GHIDRA_PROJECT_DIR"), "/caller/override")
                    self.assertNotIn("AGYIS_DIRTYROOM", os.environ)
                    self.assertEqual(os.environ.get("REA_GHIDRA_PROJECT_DIR"), "/caller/override")
            finally:
                os.chdir(prev_cwd)

    def test_multi_va_batch_read_vtable_scan_and_pcap_capture_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            dr, bin_p, _ = self._setup_workspace(ws)
            env = {"AGYIS_DIRTYROOM": str(dr)}

            # Single-VA addr preserves exact dict; multi-VA wraps in batch dict
            rc1, out1 = self._run_re(["addr", "0x401000", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc1, 0)
            self.assertEqual(json.loads(out1)["va_hex"], "0x401000")

            rc2, out2 = self._run_re(["addr", "0x401000", "0x402000", "--bin", str(bin_p), "--json"], env)
            self.assertEqual(rc2, 0)
            d2 = json.loads(out2)
            self.assertTrue(d2["batch"])
            self.assertEqual(d2["count"], 2)

            # Multi-VA xrefs batch & single-VA list preservation
            rc3, out3 = self._run_re(["xrefs", "0x402000", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc3, 0)
            self.assertIsInstance(json.loads(out3), list)
            self.assertEqual(json.loads(out3)[0]["xref_type"], "rip:LEA")

            rc4, out4 = self._run_re(["xrefs", "0x402000", "0x401000", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc4, 0)
            self.assertTrue(json.loads(out4)["batch"])

            # read, vtable, scan --intersect CLI aliases
            rc5, out5 = self._run_re(["read", "0x402010", "--as", "cstr", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc5, 0)
            self.assertEqual(json.loads(out5)["value"], "agyis_w4")

            rc5h, out5h = self._run_re(["read", "0x402000", "--len", "0x10", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc5h, 0)
            self.assertEqual(json.loads(out5h)["bytes_read"], 16)

            rc6, out6 = self._run_re(["vtable", "0x402000", "-b", str(bin_p), "-n", "4"], env)
            self.assertEqual(rc6, 0)
            self.assertNotIn("━━━", out6)
            self.assertIn("fn_shared", out6)

            rc7, out7 = self._run_re(["scan", "--disp", "0x188", "--imm", "0x1337", "--intersect", "-b", str(bin_p), "--json"], env)
            self.assertEqual(rc7, 0)
            self.assertEqual(json.loads(out7)["mode"], "intersect")
            self.assertGreaterEqual(json.loads(out7)["count"], 1)

            # pcap diff & capture register/list/verify CLI
            p1 = ws / "oracle.pcap"
            p2 = ws / "server.pcap"
            p1.write_bytes(_build_udp_pcap([b"\x01\xaa\xbb", b"\x02\xcc\xdd"]))
            p2.write_bytes(_build_udp_pcap([b"\x01\xaa\xbb", b"\x02\xcc\xee"]))
            rc8, out8 = self._run_re(["pcap", "diff", str(p1), str(p2), "--port", "7777", "--json"], env)
            self.assertEqual(rc8, 0)
            self.assertEqual(json.loads(out8)["diff_count"], 1)

            rc9, out9 = self._run_re(["capture", "register", str(p1), "--label", "oracle", "--json"], env)
            self.assertEqual(rc9, 0)
            self.assertTrue(json.loads(out9)["ok"])
            rc10, out10 = self._run_re(["capture", "verify", "--json"], env)
            self.assertEqual(rc10, 0)
            self.assertEqual(json.loads(out10)["verified"], 1)

    def test_command_safety_hook_vault_mutation_guard(self) -> None:
        # Shell denials
        for bad_cmd in (
            "rm -f .dirtyroom/pcaps/vault/oracle.pcap",
            "tshark -w .dirtyroom/pcaps/vault/new.pcap -i eth0",
            "echo x > .dirtyroom/pcaps/vault/oracle.pcap",
        ):
            dec, _, rsn = sanitize_command(bad_cmd)
            self.assertEqual(dec, "deny", msg=bad_cmd)
            self.assertIn("vault", (rsn or "").lower())

        # Read-only shell allowed
        dec_ro, _, _ = sanitize_command("tshark -r .dirtyroom/pcaps/vault/oracle.pcap -c 5")
        self.assertEqual(dec_ro, "allow")

        # Write tool & edit_file denied via hook stdin dispatch
        for tool_name, path_key in (("write_file", "Path"), ("edit_file", "Path")):
            payload = {"toolCall": {"name": tool_name, "args": {path_key: ".dirtyroom/pcaps/vault/oracle.pcap"}}}
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", out):
                run_command_safety_hook()
            resp = json.loads(out.getvalue())
            self.assertEqual(resp["decision"], "deny", msg=tool_name)
            self.assertIn("vault", resp["reason"].lower())

    def test_hex_and_decimal_byte_length_flag_parsing(self) -> None:
        parser = build_re_parser()
        ns_read_hex = parser.parse_args(["read", "0x143784e90", "--len", "0x60"])
        self.assertEqual(ns_read_hex.length, 96)
        ns_read_dec = parser.parse_args(["read", "0x143784e90", "--length", "64"])
        self.assertEqual(ns_read_dec.length, 64)

        ns_disasm_hex = parser.parse_args(["disasm", "0x140042a10", "--bytes", "0x100"])
        self.assertEqual(ns_disasm_hex.bytes, 256)
        ns_disasm_len = parser.parse_args(["disasm", "0x140042a10", "--len", "0X40"])
        self.assertEqual(ns_disasm_len.bytes, 64)
        ns_disasm_dec = parser.parse_args(["disasm", "0x140042a10", "--length", "128"])
        self.assertEqual(ns_disasm_dec.bytes, 128)

        ns_scan_win = parser.parse_args(["scan", "--disp", "0x10", "--window", "0x80"])
        self.assertEqual(ns_scan_win.window, 128)

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["read", "0x143784e90", "--len", "0xZZ"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("invalid integer value", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
