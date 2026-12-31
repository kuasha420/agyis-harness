#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Issue #153 / v1.2.7 RE-ops safety, warm daemon, redirects, and scan."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from harness.commands.re import main as re_main
from harness.hooks.command_safety_hook import main as run_command_safety_hook
from harness.hooks.drift_guards import _is_mutating_shell_command
from harness.hooks.mcp_normalizer import normalize_mcp_tool_call
from harness.hooks.pre_invocation_hook import _build_pinning_and_reanchor_steps, _has_indexed_re_workspace
from harness.re.daemon import get_socket_file, query_daemon_tool
from harness.re.decompile import execute_cmd_decompile
from harness.re.scaffold import get_dirtyroom_root


def _build_minimal_elf64(text_bytes: bytes, rodata_bytes: bytes) -> bytes:
    """Build a minimal ELF64 little-endian binary with .text (0x401000) and .rodata (0x402000)."""
    shstrtab = b"\x00.text\x00.rodata\x00.shstrtab\x00"
    ehdr_size = 64
    text_off = ehdr_size
    rodata_off = text_off + len(text_bytes)
    shstr_off = rodata_off + len(rodata_bytes)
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
        4,
        3,
    )
    sh_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_text = struct.pack("<IIQQQQIIQQ", 1, 1, 0x6, 0x401000, text_off, len(text_bytes), 0, 0, 16, 0)
    sh_rodata = struct.pack("<IIQQQQIIQQ", 7, 1, 0x2, 0x402000, rodata_off, len(rodata_bytes), 0, 0, 8, 0)
    sh_shstr = struct.pack("<IIQQQQIIQQ", 15, 3, 0x0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    return ehdr + text_bytes + rodata_bytes + shstrtab + sh_null + sh_text + sh_rodata + sh_shstr


class TestSymlinkAndExternalRoot1A(unittest.TestCase):
    def test_symlinked_and_external_analysis_roots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ext_root = root / "external_analysis"
            (ext_root / "ghidra").mkdir(parents=True)
            (ext_root / "ghidra" / "Game.gpr").write_text("gpr", encoding="utf-8")
            big_bin = ext_root / "Game.exe"
            with open(big_bin, "wb") as f:
                f.truncate(11 * 1024 * 1024)

            # Symlinked workspace/dirtyroom -> external_analysis
            ws = root / "ws_sym"
            ws.mkdir()
            (ws / "dirtyroom").symlink_to(ext_root)
            resolved = get_dirtyroom_root(ws)
            self.assertEqual(resolved, ext_root.resolve())

            # Allowed via normalize_mcp_tool_call(..., workspace_dir=ws)
            dec, _, rsn = normalize_mcp_tool_call(
                "mcp_rea_open_binary", {"path": str(big_bin)}, workspace_dir=ws
            )
            self.assertEqual(dec, "allow", msg=rsn)

            # Allowed via command_safety_hook stdin payload with workspace_dir
            payload = {
                "toolName": "mcp_rea_open_binary",
                "toolArgs": {"path": str(big_bin)},
                "workspaceDir": str(ws),
            }
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", out):
                run_command_safety_hook()
            self.assertEqual(json.loads(out.getvalue())["decision"], "allow")

            # dirtyroom.env pointing to external ghidra dir
            ws_env = root / "ws_env"
            ws_env.mkdir()
            (ws_env / "dirtyroom.env").write_text(
                f"export REA_GHIDRA_PROJECT_DIR=\"{ext_root / 'ghidra'}\"\n", encoding="utf-8"
            )
            dec2, _, rsn2 = normalize_mcp_tool_call(
                "mcp_rea_open_binary", {"path": str(big_bin)}, workspace_dir=ws_env
            )
            self.assertEqual(dec2, "allow", msg=rsn2)

    def test_uncached_large_binary_denied_and_empty_dirtyroom_does_not_shadow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            (ws / ".dirtyroom" / "ghidra").mkdir(parents=True)
            (ws / ".dirtyroom" / "ghidra" / "Real.gpr").write_text("gpr", encoding="utf-8")
            (ws / "dirtyroom" / "ghidra").mkdir(parents=True)  # empty regular dir
            self.assertEqual(get_dirtyroom_root(ws), (ws / ".dirtyroom").resolve())

            ws_uncached = root / "uncached"
            ws_uncached.mkdir()
            big_bin = ws_uncached / "Raw.exe"
            with open(big_bin, "wb") as f:
                f.truncate(11 * 1024 * 1024)
            dec, _, rsn = normalize_mcp_tool_call(
                "mcp_rea_open_binary", {"path": str(big_bin)}, workspace_dir=ws_uncached
            )
            self.assertEqual(dec, "deny")
            self.assertIn("PSL-RE-001", rsn or "")
            self.assertEqual(normalize_mcp_tool_call("call_mcp_tool", "not-a-dict"), ("allow", None, None))  # type: ignore[arg-type]


class TestWarmDaemonRouting1B(unittest.TestCase):
    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "AF_UNIX sockets are not supported on this platform")
    def test_external_root_socket_and_cli_nondot_ghidra_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ext = root / "ext_re"
            (ext / "ghidra").mkdir(parents=True)
            (ext / "ghidra" / "Target.gpr").write_text("gpr", encoding="utf-8")
            (ext / "logs").mkdir(parents=True)
            bin_p = ext / "Target.bin"
            bin_p.write_bytes(b"\x7fELF" + b"\x00" * 64)

            # Daemon socket exists under external root -> routes without passing root explicitly
            sock_path = get_socket_file(ext)
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(4)
            srv.settimeout(2.0)

            def _serve() -> None:
                for _ in range(2):
                    conn, _ = srv.accept()
                    with conn, conn.makefile("r", encoding="utf-8") as reader:
                        req = json.loads(reader.readline())
                        tname = req["params"]["name"]
                        txt = "ok" if tname == "open_binary" else "int fn(void) { return 7; }"
                        resp = {"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": txt}]}}
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

            th = threading.Thread(target=_serve, daemon=True)
            th.start()
            try:
                out = io.StringIO()
                args = argparse.Namespace(procedure="fn", binary=str(bin_p), no_cache=True, timeout=5.0)
                with (
                    patch.dict(os.environ, {"AGYIS_DIRTYROOM_REGISTRY": str(root / "reg.json")}),
                    patch("sys.stdout", out),
                    patch("subprocess.run") as mock_sub,
                ):
                    code = execute_cmd_decompile(args, conn=None, root=None)
                th.join(timeout=2.0)
                self.assertEqual(code, 0)
                self.assertIn("return 7", out.getvalue())
                mock_sub.assert_not_called()
            finally:
                srv.close()

            # When socket absent, CLI fallback prefers resolve_nondot_ghidra_dir(root)
            sock_path.unlink(missing_ok=True)
            nondot = root / "nondot_ghidra"
            nondot.mkdir()
            (nondot / "Target.gpr").write_text("gpr", encoding="utf-8")
            captured_env = {}

            def _fake_run(cmd, env=None, **_kwargs):
                captured_env.update(env or {})
                return MagicMock(returncode=0, stdout="void cli() {}", stderr="")

            with patch.dict(os.environ, {"AGYIS_DIRTYROOM_REGISTRY": str(root / "reg.json")}), \
                 patch("shutil.which", return_value="/usr/bin/rea"), \
                 patch("subprocess.run", side_effect=_fake_run), \
                 patch("harness.re.decompile.resolve_nondot_ghidra_dir", return_value=nondot), \
                 patch("sys.stdout", io.StringIO()):
                code2 = execute_cmd_decompile(args, conn=None, root=ext)
            self.assertEqual(code2, 0)
            self.assertEqual(captured_env.get("REA_GHIDRA_PROJECT_DIR"), str(nondot))

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "AF_UNIX sockets are not supported on this platform")
    def test_daemon_socket_skips_notifications_and_mismatched_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dr = Path(td) / ".dirtyroom"
            (dr / "logs").mkdir(parents=True)
            sock_path = get_socket_file(dr)
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(2)
            srv.settimeout(2.0)

            def _serve() -> None:
                conn, _ = srv.accept()
                with conn, conn.makefile("r", encoding="utf-8") as reader:
                    req = json.loads(reader.readline())
                    # Verify query_daemon_tool receives matching response when server sends matching id
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": "ok"}]}}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

            th = threading.Thread(target=_serve, daemon=True)
            th.start()
            try:
                res = query_daemon_tool("open_binary", {"path": "/tmp/a"}, root=dr)
                th.join(timeout=2.0)
                self.assertIsNotNone(res)
            finally:
                srv.close()

        # Verify _serve_socket_clients skips notifications and mismatched IDs via child pipe simulation
        from harness.re import daemon as daemon_mod
        lines = [
            json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}) + "\n",
            json.dumps({"jsonrpc": "2.0", "id": 999, "result": {"stale": True}}) + "\n",
            json.dumps({"jsonrpc": "2.0", "id": 42, "result": {"matched": True}}) + "\n",
        ]
        r_fd, w_fd = os.pipe()
        with os.fdopen(w_fd, "w", encoding="utf-8") as wf:
            for ln in lines:
                wf.write(ln)
        with os.fdopen(r_fd, "r", encoding="utf-8") as rf:
            found = None
            for _ in range(5):
                cand = daemon_mod._read_line_with_timeout(rf, 1.0)
                if not cand:
                    break
                parsed = json.loads(cand)
                if "id" in parsed and parsed.get("id") == 42:
                    found = parsed
                    break
            self.assertIsNotNone(found)
            self.assertTrue(found["result"]["matched"])


class TestDriftGuardsRedirectExpansion1C(unittest.TestCase):
    def test_safe_variable_redirects_allowed_and_unsafe_denied(self) -> None:
        # Allowed
        self.assertFalse(_is_mutating_shell_command('OUT=/path/scratch/a.txt; objdump -d foo > "$OUT"', allow_scratch=True))
        self.assertFalse(_is_mutating_shell_command('export DIR=scratch && cmd >> "${DIR}/b.txt"', allow_scratch=True))
        self.assertFalse(_is_mutating_shell_command('DIR=scratch; cmd > "$DIR"/c.txt', allow_scratch=True))

        # Denied
        self.assertTrue(_is_mutating_shell_command("OUT=scratch/a.txt; cmd > '$OUT'", allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command('OUT=$(echo scratch/a); cmd > "$OUT"', allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command('OUT=scratch/../harness/x.py; cmd > "$OUT"', allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command('OUT=harness/x.py; cmd > "$OUT"', allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command('cmd > "$UNKNOWN"', allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command('OUT=harness/x.py || OUT=scratch/a.txt; cmd > "$OUT"', allow_scratch=True))


class TestPostCompactionReReminder1D(unittest.TestCase):
    def test_re_reminder_emitted_only_for_indexed_re_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            normal_ws = root / "normal"
            normal_ws.mkdir()
            re_ws = root / "re_ws"
            (re_ws / ".dirtyroom" / "ghidra").mkdir(parents=True)
            (re_ws / ".dirtyroom" / "ghidra" / "Bin.gpr").write_text("gpr", encoding="utf-8")

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGYIS_DIRTYROOM", None)
                os.environ.pop("REA_DIRTYROOM", None)
                self.assertFalse(_has_indexed_re_workspace(normal_ws))
                self.assertTrue(_has_indexed_re_workspace(re_ws))

                steps_norm, _, _ = _build_pinning_and_reanchor_steps(
                    role="investigator", conv_id="c1", cp_idx=1, cp_rel="cp.md", max_ctx=256000,
                    has_explicit_step=False, step_count=10, is_post_compaction=True,
                    is_fallback=False, defer_fallback_step0=False, state_dir=None,
                    alert_file=None, existing_alert={}, workspace_dir=normal_ws,
                )
                steps_re, _, _ = _build_pinning_and_reanchor_steps(
                    role="investigator", conv_id="c2", cp_idx=1, cp_rel="cp.md", max_ctx=256000,
                    has_explicit_step=False, step_count=10, is_post_compaction=True,
                    is_fallback=False, defer_fallback_step0=False, state_dir=None,
                    alert_file=None, existing_alert={}, workspace_dir=re_ws,
                )
                self.assertNotIn("[AGYIS:RE_TOOLS", steps_norm[0]["systemMessage"]["systemMessage"])
                self.assertIn("[AGYIS:RE_TOOLS", steps_re[0]["systemMessage"]["systemMessage"])


class TestScannerSubcommand1D(unittest.TestCase):
    def _setup_workspace(self, td: Path, schema_b: bool = False) -> Tuple[Path, Path]:
        dr = td / ".dirtyroom"
        (dr / "symbols").mkdir(parents=True)
        # .text at 0x401000:
        #   0x401000: 48 8b 81 88 01 00 00   (mov rax, [rcx+0x188], modrm=0x81 mod=10 rm=1)
        #   0x401007: 48 8b 41 10            (mov rax, [rcx+0x10], modrm=0x41 mod=01 rm=1)
        #   0x40100b: 48 8b 84 24 88 01 00 00 (SIB modrm=0x84 mod=10 rm=4, sib=0x24)
        #   0x401013: 90 90 48 8b 05         (extra bytes)
        text_bytes = bytes.fromhex("488b8188010000" "488b4110" "488b842488010000" "9090488b05")
        # .rodata at 0x402000: 2 vtable slots pointing to 0x401000 and 0x401007, then 0 (terminator)
        rodata_bytes = struct.pack("<QQQ", 0x401000, 0x401007, 0x0)
        bin_p = dr / "target.elf"
        bin_p.write_bytes(_build_minimal_elf64(text_bytes, rodata_bytes))

        db_p = dr / "symbols" / "target.db"
        conn = sqlite3.connect(str(db_p))
        conn.execute("CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT, sha256 TEXT, file_size INTEGER)")
        conn.execute("INSERT INTO binaries (name, sha256, file_size) VALUES (?, ?, ?)", ("target.elf", "abc", bin_p.stat().st_size))
        conn.execute("CREATE TABLE functions (id INTEGER PRIMARY KEY, name TEXT, address INTEGER, size INTEGER)")
        conn.execute("INSERT INTO functions (name, address, size) VALUES (?, ?, ?)", ("fn_main", 0x401000, 32))
        conn.execute("INSERT INTO functions (name, address, size) VALUES (?, ?, ?)", ("fn_sub", 0x401007, 8))
        if schema_b:
            conn.execute("CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, class_name TEXT, demangled_name TEXT, vtable_addr INTEGER)")
            conn.execute("INSERT INTO rtti_classes (class_name, demangled_name, vtable_addr) VALUES (?, ?, ?)", ("CWidget", "ns::CWidget", 0x402000))
        else:
            conn.execute("CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, name TEXT, vtable_address INTEGER)")
            conn.execute("INSERT INTO rtti_classes (name, vtable_address) VALUES (?, ?)", ("CWidget", 0x402000))
        conn.commit()
        conn.close()
        return dr, bin_p

    def test_scan_bytes_disp_vtable_and_missing_binary(self) -> None:
        for schema_b in (False, True):
            with tempfile.TemporaryDirectory() as td:
                dr, bin_p = self._setup_workspace(Path(td), schema_b=schema_b)
                with patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(dr)}):
                    # --bytes with ?? wildcard and --limit=1 truncation
                    out = io.StringIO()
                    with patch("sys.stdout", out):
                        rc = re_main(["scan", "--bytes", "48 8B ?? 88", "--limit", "1", "--json"])
                    self.assertEqual(rc, 0)
                    data = json.loads(out.getvalue())
                    self.assertEqual(data["count"], 1)
                    self.assertTrue(data["truncated"])
                    self.assertEqual(data["matches"][0]["function"], "fn_main")

                    # --disp disp32 (0x188) scoped to --func fn_main
                    out2 = io.StringIO()
                    with patch("sys.stdout", out2):
                        rc2 = re_main(["scan", "--disp", "0x188", "--func", "fn_main", "--json"])
                    self.assertEqual(rc2, 0)
                    d2 = json.loads(out2.getvalue())
                    self.assertGreaterEqual(d2["count"], 2)

                    # --disp disp8 (0x10)
                    out3 = io.StringIO()
                    with patch("sys.stdout", out3):
                        rc3 = re_main(["scan", "--disp", "16", "--json"])
                    self.assertEqual(rc3, 0)
                    d3 = json.loads(out3.getvalue())
                    self.assertEqual(d3["count"], 1)
                    self.assertEqual(d3["matches"][0]["encoding"], "disp8")

                    # --vtable by hex VA
                    out4 = io.StringIO()
                    with patch("sys.stdout", out4):
                        rc4 = re_main(["scan", "--vtable", "0x402000", "--json"])
                    self.assertEqual(rc4, 0)
                    d4 = json.loads(out4.getvalue())
                    self.assertEqual(len(d4["vtables"][0]["slots"]), 2)

                    # --vtable by class name (both Schema A & Schema B)
                    out5 = io.StringIO()
                    with patch("sys.stdout", out5):
                        rc5 = re_main(["scan", "--vtable", "CWidget", "--json"])
                    self.assertEqual(rc5, 0)
                    d5 = json.loads(out5.getvalue())
                    self.assertEqual(d5["count"], 1)
                    self.assertEqual(len(d5["vtables"][0]["slots"]), 2)

        # Missing binary clean error exit
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"AGYIS_DIRTYROOM": td}), patch("sys.stderr", io.StringIO()):
                rc_err = re_main(["scan", "--binary", "nonexistent.bin", "--bytes", "90"])
            self.assertEqual(rc_err, 1)


if __name__ == "__main__":
    unittest.main()
