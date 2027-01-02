# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Wave 3.2 unified Tier-1 cache, daemon handle cache, and priming timeout."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.commands.re import cmd_decompile
from harness.re import cache, daemon, daemon_worker, decompile, priming
from harness.re.daemon import get_socket_file
from harness.re.patcher import apply_patch, check_patch
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit


class TestUnifiedTier1Cache(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.dr = Path(self.td.name).resolve() / ".dirtyroom"
        self.dr.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_valid_categories_and_atomic_write_read(self) -> None:
        self.assertEqual(
            cache.VALID_CACHE_CATEGORIES,
            frozenset({"decompile", "xrefs", "read_bytes", "mcp_spill"}),
        )
        p = cache.write_cache_entry(self.dr, "decompile", "sample.bin_deadbeef_main", "int main() {}\n", ext=".c")
        self.assertEqual(p, self.dr / "cache" / "decompile" / "sample.bin_deadbeef_main.c")
        self.assertEqual(cache.read_cache_entry(self.dr, "decompile", "sample.bin_deadbeef_main", ext=".c"), "int main() {}\n")
        self.assertIsNone(cache.read_cache_entry(self.dr, "decompile", "missing_key", ext=".c"))

        with self.assertRaises(ValueError):
            cache.write_cache_entry(self.dr, "bogus", "k", "x")

    def test_rejects_symlink_entries_and_enforces_lru(self) -> None:
        cat_dir = self.dr / "cache" / "decompile"
        cat_dir.mkdir(parents=True, exist_ok=True)
        outside = Path(self.td.name) / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        sym = cat_dir / "evil.c"
        symlink_or_skip(self, sym, outside)

        self.assertIsNone(cache.read_cache_entry(self.dr, "decompile", "evil", ext=".c"))
        with self.assertRaises(OSError):
            cache.write_cache_entry(self.dr, "decompile", "evil", "overwrite", ext=".c")

        p1 = cache.write_cache_entry(self.dr, "decompile", "f1", "a" * 32, ext=".c", enforce_limits=False)
        p2 = cache.write_cache_entry(self.dr, "decompile", "f2", "b" * 32, ext=".c", enforce_limits=False)
        os.utime(p1, (1000, 1000))
        os.utime(p2, (2000, 2000))
        p3 = cache.write_cache_entry(
            self.dr, "decompile", "f3", "c" * 32, ext=".c", enforce_limits=True, max_entries=2
        )
        os.utime(p3, (3000, 3000))
        self.assertFalse(p1.exists())
        self.assertTrue(p2.exists())
        self.assertTrue(p3.exists())


class TestDecompileDaemonOpenCache(unittest.TestCase):
    def setUp(self) -> None:
        decompile.reset_daemon_open_cache()
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()
        self.dr = self.ws / ".dirtyroom"
        self.dr.mkdir(parents=True, exist_ok=True)
        self.target = self.ws / "sample.bin"
        self.target.write_bytes(b"\x7fELF" + b"\x00" * 32)
        self.sock_path = daemon.get_socket_file(self.dr)
        self.sock_path.parent.mkdir(parents=True, exist_ok=True)
        self.sock_path.touch()

    def tearDown(self) -> None:
        decompile.reset_daemon_open_cache()
        self.td.cleanup()

    def test_first_call_opens_second_dedups_lost_handle_retries(self) -> None:
        calls: list[tuple[str, float]] = []
        lost_once = {"flag": False}

        def fake_query(tool: str, args: dict, *, root=None, timeout: float = 10.0):
            calls.append((tool, timeout))
            if tool == "open_binary":
                return {"content": [{"type": "text", "text": "opened"}]}
            if tool == "procedure_pseudo_code":
                if args.get("procedure") == "retry_fn" and not lost_once["flag"]:
                    lost_once["flag"] = True
                    return {"isError": True, "content": [{"type": "text", "text": "No binary is open"}]}
                return {"content": [{"type": "text", "text": f"void {args.get('procedure')}() {{}}"}]}
            raise AssertionError(f"unexpected tool: {tool}")

        with patch("harness.re.decompile.query_daemon_tool", side_effect=fake_query):
            out1 = decompile.decompile_via_daemon(str(self.target), "fn1", root=self.dr, timeout=45.0)
            out2 = decompile.decompile_via_daemon(str(self.target), "fn2", root=self.dr, timeout=45.0)
            out3 = decompile.decompile_via_daemon(str(self.target), "retry_fn", root=self.dr, timeout=45.0)

        self.assertIn("void fn1()", out1 or "")
        self.assertIn("void fn2()", out2 or "")
        self.assertIn("void retry_fn()", out3 or "")
        self.assertEqual(
            [t for t, _ in calls],
            [
                "open_binary",
                "procedure_pseudo_code",
                "procedure_pseudo_code",
                "procedure_pseudo_code",
                "open_binary",
                "procedure_pseudo_code",
            ],
        )
        # Verify timeout clamp raised from 10s to 60s
        self.assertEqual(calls[1][1], 45.0)


class TestDaemonWorkerHandleCache(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.target = Path(self.td.name).resolve() / "bin.elf"
        self.target.write_bytes(b"\x7fELF" + b"\x00" * 16)

    def tearDown(self) -> None:
        self.td.cleanup()

    def _roundtrip(self, req: dict, session_state: dict, fake_forward) -> dict:
        c_sock, s_sock = socket.socketpair()
        child = MagicMock()
        child.stdin = MagicMock()
        child.stdout = MagicMock()
        lock = threading.Lock()
        try:
            t = threading.Thread(
                target=daemon_worker._serve_single_client,
                args=(s_sock, child, lock),
                kwargs={"session_state": session_state},
                daemon=True,
            )
            t.start()
            c_sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
            data = c_sock.makefile("r", encoding="utf-8").readline()
            t.join(timeout=2.0)
            return json.loads(data)
        finally:
            c_sock.close()

    def test_cached_open_binary_and_close_invalidation(self) -> None:
        state = {"open_path": None, "open_mtime_ns": None, "open_resp_result": None}
        forwarded = []

        def fake_forward(child, child_lock, raw, req_id, eff_timeout):
            req = json.loads(raw)
            name = req["params"]["name"]
            forwarded.append(name)
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"ok:{name}"}]}}) + "\n"

        open_req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "open_binary", "arguments": {"path": str(self.target)}}}
        close_req = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "close_binary", "arguments": {}}}

        with patch("harness.re.daemon_worker._forward_rpc_request", side_effect=fake_forward):
            r1 = self._roundtrip(open_req, state, fake_forward)
            r2 = self._roundtrip({**open_req, "id": 2}, state, fake_forward)
            r3 = self._roundtrip(close_req, state, fake_forward)
            r4 = self._roundtrip({**open_req, "id": 4}, state, fake_forward)

        self.assertEqual(r1["result"]["content"][0]["text"], "ok:open_binary")
        self.assertEqual(r2["id"], 2)
        self.assertEqual(r2["result"]["content"][0]["text"], "ok:open_binary")
        self.assertEqual(r3["result"]["content"][0]["text"], "ok:close_binary")
        self.assertEqual(r4["result"]["content"][0]["text"], "ok:open_binary")
        self.assertEqual(forwarded, ["open_binary", "close_binary", "open_binary"])


class TestPrimingTimeoutFix(unittest.TestCase):
    def test_prime_cache_honors_45s_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dr = Path(td).resolve() / ".dirtyroom"
            dr.mkdir(parents=True, exist_ok=True)
            sym_file = Path(td).resolve() / "syms.txt"
            sym_file.write_text("main\n", encoding="utf-8")

            seen_timeouts: list[float] = []

            def fake_single(proc, bin_path, resolved_bin_name, cache_dir, root, rea_bin, env, per_call_timeout, dry_run):
                seen_timeouts.append(per_call_timeout)
                return "primed", {"procedure": proc, "status": "primed", "key": proc}

            with patch("harness.re.priming._prime_single_procedure", side_effect=fake_single), \
                 patch("harness.re.priming.enforce_cache_limits"):
                res = priming.prime_cache(
                    symbols_file=sym_file,
                    binary_name="app.bin",
                    timeout=45.0,
                    dirtyroom_root=dr,
                )

            self.assertTrue(res["success"])
            self.assertEqual(seen_timeouts, [45.0])


class TestReBridgeAndDynamicPatcher(unittest.TestCase):
    """Tests cmd_decompile Unix-socket routing -> CLI fallback and dynamic Ghidra 12.x patching."""

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()
        self.dr = self.ws / ".dirtyroom"
        self.dr.mkdir(parents=True, exist_ok=True)
        self.target_bin = self.ws / "sample.bin"
        self.target_bin.write_bytes(b"\x7fELF" + b"\x00" * 64)

    def tearDown(self) -> None:
        self.td.cleanup()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "AF_UNIX sockets are not supported on this platform")
    def test_cmd_decompile_routes_via_socket_then_caches(self) -> None:
        sock_path = get_socket_file(self.dr)
        methods_seen = []

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(4)
        srv.settimeout(2.0)

        def _serve() -> None:
            for _ in range(2):
                conn, _ = srv.accept()
                with conn, conn.makefile("r", encoding="utf-8") as reader:
                    req = json.loads(reader.readline())
                    tool_name = req["params"]["name"]
                    methods_seen.append(tool_name)
                    text = "opened" if tool_name == "open_binary" else "int main(void) { return 42; }"
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": text}]}}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()

        try:
            args = argparse.Namespace(procedure="main", binary=str(self.target_bin), no_cache=True, timeout=5.0)
            out_buf = io.StringIO()
            with patch("harness.commands.re.get_dirtyroom_db", return_value=None), \
                 patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
                 patch("shutil.which", return_value=None), \
                 patch("subprocess.run") as mock_sub, \
                 patch("sys.stdout", out_buf):
                code = cmd_decompile(args)
            thread.join(timeout=2.0)
            self.assertEqual(code, 0)
            self.assertEqual(methods_seen, ["open_binary", "procedure_pseudo_code"])
            self.assertIn("return 42", out_buf.getvalue())
            mock_sub.assert_not_called()
            cached = list((self.dr / "cache" / "decompile").glob("*.c"))
            self.assertEqual(len(cached), 1)
            self.assertIn("return 42", cached[0].read_text(encoding="utf-8"))
        finally:
            srv.close()

    def test_cmd_decompile_falls_back_to_cli_when_socket_absent(self) -> None:
        args = argparse.Namespace(procedure="main", binary=str(self.target_bin), no_cache=True, timeout=5.0)
        out_buf = io.StringIO()
        with patch("harness.commands.re.get_dirtyroom_db", return_value=None), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
             patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="void fallback() {}", stderr="")) as mock_run, \
             patch("sys.stdout", out_buf):
            code = cmd_decompile(args)
        self.assertEqual(code, 0)
        self.assertIn("fallback", out_buf.getvalue())
        mock_run.assert_called_once()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "AF_UNIX sockets are not supported on this platform")
    def test_cmd_decompile_daemon_error_warns_stderr_and_falls_back(self) -> None:
        sock_path = get_socket_file(self.dr)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(2)
        srv.settimeout(2.0)

        def _serve_err() -> None:
            conn, _ = srv.accept()
            with conn, conn.makefile("r", encoding="utf-8") as reader:
                req = json.loads(reader.readline())
                resp = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32001, "message": "project locked"}}
                conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

        thread = threading.Thread(target=_serve_err, daemon=True)
        thread.start()
        try:
            args = argparse.Namespace(procedure="main", binary=str(self.target_bin), no_cache=True, timeout=5.0)
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with patch("harness.commands.re.get_dirtyroom_db", return_value=None), \
                 patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
                 patch("shutil.which", return_value="/usr/local/bin/rea"), \
                 patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="void recovered() {}", stderr="")), \
                 patch("sys.stdout", out_buf), \
                 patch("sys.stderr", err_buf):
                code = cmd_decompile(args)
            thread.join(timeout=2.0)
            self.assertEqual(code, 0)
            self.assertIn("recovered", out_buf.getvalue())
            self.assertIn("falling back to CLI", err_buf.getvalue())
        finally:
            srv.close()

    def test_patcher_matches_dynamic_ghidra_12x_release(self) -> None:
        rea_root = self.ws / "rea-agents"
        gh_dir = rea_root / "dist" / "ghidra"
        mcp_dir = rea_root / "dist" / "mcp"
        cli_dir = rea_root / "dist" / "cli-runtime"
        for d in (gh_dir, mcp_dir, cli_dir):
            d.mkdir(parents=True, exist_ok=True)
        (gh_dir / "GhidraLauncher.js").write_text("const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\nconst ghidraHeadlessArguments = [];\n", encoding="utf-8")
        (gh_dir / "GhidraReleasePolicy.js").write_text('export const SUPPORTED_GHIDRA_VERSION = "12.1.4";\n', encoding="utf-8")
        (mcp_dir / "binary-abc.js").write_text('const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\nconst ghidraHeadlessArguments = [];\nexport const SUPPORTED_GHIDRA_VERSION = \'12.0\';\n', encoding="utf-8")
        (cli_dir / "KunaCommand-xyz.js").write_text('export const SUPPORTED_GHIDRA_VERSION = "12.2";\n', encoding="utf-8")

        with patch("harness.re.patcher.detect_installed_ghidra_version", side_effect=lambda *_a, **_kw: "12.3.1"), \
             patch("harness.re.patcher.is_ghidra_12_2_installed", return_value=True):
            res = apply_patch(rea_root)
            self.assertTrue(res["success"])
            chk = check_patch(rea_root)
            self.assertEqual(chk["status"], "applied")
            self.assertTrue(chk["policy_patched"])
            self.assertEqual(chk["target_ghidra_version"], "12.3.1")
            self.assertIn('SUPPORTED_GHIDRA_VERSION = "12.3.1"', (gh_dir / "GhidraReleasePolicy.js").read_text(encoding="utf-8"))
            self.assertIn("SUPPORTED_GHIDRA_VERSION = '12.3.1'", (mcp_dir / "binary-abc.js").read_text(encoding="utf-8"))
            self.assertIn('SUPPORTED_GHIDRA_VERSION = "12.3.1"', (cli_dir / "KunaCommand-xyz.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
