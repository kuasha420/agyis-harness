# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic CLI contract, references search (`rg` + Python fallback), and LSP bridge tests.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import build_parser, main as cli_main
from harness.code.lsp_bridge import probe_lsp_diagnostics
from harness.code.queries import query_refs
from harness.code.slice_patch import line_hash

import pytest

pytestmark = pytest.mark.unit


class TestCodeCliAndBridges(unittest.TestCase):
    """Validates `agyis code` CLI text/--json contracts, refs fallback, and stdio LSP bridge."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "pkg").mkdir()
        (self.root / "tests").mkdir()
        self.mod_file = self.root / "pkg" / "calc.py"
        self.mod_file.write_text(
            "class Calculator:\n"
            "    def multiply(self, a: int, b: int) -> int:\n"
            "        return a * b\n\n"
            "def invoke_calc() -> int:\n"
            "    return Calculator().multiply(2, 3)\n",
            encoding="utf-8",
        )
        (self.root / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom pkg.calc import Calculator\n\n"
            "class C(unittest.TestCase):\n    def test_mul(self):\n"
            "        self.assertEqual(Calculator().multiply(3, 4), 12)\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str], stdin_text: str = "") -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with patch("sys.stdout", out_buf), patch("sys.stderr", err_buf), patch("sys.stdin", io.StringIO(stdin_text)):
            rc = cli_main(argv, prog="agyis")
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_parser_registers_code_actions_and_test_use_index(self) -> None:
        parser = build_parser("agyis")
        ns = parser.parse_args(["code", "symbol", "Calculator", "--limit", "5", "--json"])
        self.assertEqual(ns.subcommand, "code")
        self.assertEqual(ns.code_action, "symbol")
        self.assertEqual(ns.query, "Calculator")
        self.assertEqual(ns.limit, 5)
        self.assertTrue(ns.json)

        ns_test = parser.parse_args(["test", "--diff", "--use-index"])
        self.assertTrue(ns_test.diff)
        self.assertTrue(ns_test.use_index)

    def test_cli_text_and_json_contracts_across_all_subcommands(self) -> None:
        ws = str(self.root)

        # rebuild
        rc, out, _ = self._run_cli(["code", "rebuild", "-w", ws, "--json"])
        self.assertEqual(rc, 0)
        reb = json.loads(out)
        self.assertEqual(reb["v"], 1)
        self.assertEqual(reb["total"], 1)
        self.assertFalse(reb["truncated"])
        self.assertEqual(reb["indexed"], 2)

        # outline (text & json)
        rc, out_txt, _ = self._run_cli(["code", "outline", "pkg/calc.py", "-w", ws])
        self.assertEqual(rc, 0)
        self.assertIn("[L1-L3] class Calculator", out_txt)
        self.assertIn("  [L2-L3] def multiply", out_txt)

        rc, out_js, _ = self._run_cli(["code", "outline", "pkg/calc.py", "-w", ws, "--json"])
        self.assertEqual(rc, 0)
        outline_data = json.loads(out_js)
        self.assertEqual(outline_data["v"], 1)
        self.assertEqual(outline_data["total"], 3)
        self.assertFalse(outline_data["truncated"])

        # symbol (text & json)
        rc, out_txt, _ = self._run_cli(["code", "symbol", "multiply", "-w", ws])
        self.assertEqual(rc, 0)
        self.assertIn("pkg/calc.py:L2-L3 [method] Calculator.multiply", out_txt)

        rc, out_js, _ = self._run_cli(["code", "symbol", "multiply", "-w", ws, "--json"])
        self.assertEqual(rc, 0)
        sym_data = json.loads(out_js)
        self.assertEqual(sym_data["v"], 1)
        self.assertGreaterEqual(sym_data["total"], 1)
        self.assertIn("items", sym_data)

        # slice with --hashes
        rc, out_txt, _ = self._run_cli(["code", "slice", "pkg/calc.py", "1", "3", "--hashes", "-w", ws])
        self.assertEqual(rc, 0)
        h3 = line_hash("        return a * b")
        self.assertIn(f"L3:{h3}|         return a * b", out_txt)

        # patch via stdin (pass + stale fail)
        spec_ok = json.dumps({"edits": [{"line": 3, "hash": h3, "replacement": "        return (a * b)"}]})
        rc, out_txt, _ = self._run_cli(["code", "patch", "pkg/calc.py", "--spec", "-", "-w", ws], stdin_text=spec_ok)
        self.assertEqual(rc, 0)
        self.assertIn("PATCHED pkg/calc.py", out_txt)
        self.assertIn("return (a * b)", self.mod_file.read_text(encoding="utf-8"))

        # Repeating same spec now fails because line 3 hash changed
        rc_fail, out_fail, _ = self._run_cli(
            ["code", "patch", "pkg/calc.py", "--spec", spec_ok, "-w", ws, "--json"]
        )
        self.assertEqual(rc_fail, 1)
        fail_data = json.loads(out_fail)
        self.assertEqual(fail_data["v"], 1)
        self.assertFalse(fail_data["ok"])
        self.assertEqual(len(fail_data["items"]), 1)

        # impacted (--files)
        rc, out_js, _ = self._run_cli(["code", "impacted", "--files", "pkg/calc.py", "-w", ws, "--json"])
        self.assertEqual(rc, 0)
        imp_data = json.loads(out_js)
        self.assertEqual(imp_data["v"], 1)
        self.assertEqual(imp_data["affected_tests"], ["tests/test_calc.py"])

        # patch via JSON spec file path
        h5 = line_hash("def invoke_calc() -> int:")
        spec_file = self.root / "edit_spec.json"
        spec_file.write_text(
            json.dumps({"edits": [{"line": 5, "hash": h5, "replacement": "def invoke_calc_v2() -> int:"}]}),
            encoding="utf-8",
        )
        rc_sf, out_sf, _ = self._run_cli(["code", "patch", "pkg/calc.py", "--spec", str(spec_file), "-w", ws])
        self.assertEqual(rc_sf, 0)
        self.assertIn("PATCHED pkg/calc.py", out_sf)
        self.assertIn("def invoke_calc_v2", self.mod_file.read_text(encoding="utf-8"))

        # Error exit codes on missing action and missing file
        rc_noact, _, _ = self._run_cli(["code", "-w", ws])
        self.assertEqual(rc_noact, 2)
        rc_missing, _, err_missing = self._run_cli(["code", "outline", "nope.py", "-w", ws])
        self.assertEqual(rc_missing, 1)
        self.assertIn("File not found", err_missing)

    def test_refs_python_fallback_and_rg_parity(self) -> None:
        py_res = query_refs(self.root, "Calculator", use_rg=False)
        self.assertEqual(py_res["v"], 1)
        self.assertEqual(py_res["engine"], "python")
        self.assertGreaterEqual(py_res["total"], 4)
        py_files = {item["file_path"] for item in py_res["items"]}
        self.assertEqual(py_files, {"pkg/calc.py", "tests/test_calc.py"})

        if shutil.which("rg"):
            rg_res = query_refs(self.root, "Calculator", use_rg=True)
            self.assertEqual(rg_res["engine"], "rg")
            self.assertEqual(rg_res["total"], py_res["total"])

        rc, out_js, _ = self._run_cli(["code", "refs", "Calculator", "--no-rg", "--limit", "2", "-w", str(self.root), "--json"])
        self.assertEqual(rc, 0)
        cli_refs = json.loads(out_js)
        self.assertEqual(cli_refs["v"], 1)
        self.assertEqual(len(cli_refs["items"]), 2)
        self.assertTrue(cli_refs["truncated"])

    def test_lsp_diag_graceful_unavailable_and_real_jsonrpc_stdio_roundtrip(self) -> None:
        # 1. Unavailable server degrades gracefully with available: false
        unavail = probe_lsp_diagnostics(self.root, "pkg/calc.py", which_fn=lambda _: None)
        self.assertEqual(unavail["v"], 1)
        self.assertFalse(unavail["available"])
        self.assertEqual(unavail["items"], [])
        self.assertEqual(unavail["total"], 0)
        self.assertIn("pyright-langserver", unavail["message"])

        # 2. Real JSON-RPC stdio roundtrip against a hermetic fake LSP server script
        fake_lsp = self.root / "fake_lsp.py"
        fake_lsp.write_text(
            "import json, sys\n"
            "def read_msg():\n"
            "    hdr = b''\n"
            "    while not hdr.endswith(b'\\r\\n\\r\\n'):\n"
            "        ch = sys.stdin.buffer.read(1)\n"
            "        if not ch:\n"
            "            return None\n"
            "        hdr += ch\n"
            "    clen = 0\n"
            "    for ln in hdr.decode('ascii').splitlines():\n"
            "        if ln.lower().startswith('content-length:'):\n"
            "            clen = int(ln.split(':', 1)[1].strip())\n"
            "    return json.loads(sys.stdin.buffer.read(clen).decode('utf-8'))\n"
            "def send_msg(obj):\n"
            "    b = json.dumps(obj).encode('utf-8')\n"
            "    sys.stdout.buffer.write(f'Content-Length: {len(b)}\\r\\n\\r\\n'.encode('ascii') + b)\n"
            "    sys.stdout.buffer.flush()\n"
            "while True:\n"
            "    m = read_msg()\n"
            "    if m is None:\n"
            "        break\n"
            "    meth = m.get('method')\n"
            "    if meth == 'initialize':\n"
            "        send_msg({'jsonrpc': '2.0', 'id': m['id'], 'result': {'capabilities': {}}})\n"
            "    elif meth == 'textDocument/didOpen':\n"
            "        uri = m['params']['textDocument']['uri']\n"
            "        send_msg({\n"
            "            'jsonrpc': '2.0',\n"
            "            'method': 'textDocument/publishDiagnostics',\n"
            "            'params': {\n"
            "                'uri': uri,\n"
            "                'diagnostics': [{\n"
            "                    'range': {'start': {'line': 1, 'character': 4}, 'end': {'line': 1, 'character': 12}},\n"
            "                    'severity': 2,\n"
            "                    'code': 'W001',\n"
            "                    'source': 'fake-lsp',\n"
            "                    'message': 'Unused parameter',\n"
            "                }],\n"
            "            },\n"
            "        })\n"
            "    elif meth == 'shutdown':\n"
            "        send_msg({'jsonrpc': '2.0', 'id': m['id'], 'result': None})\n"
            "    elif meth == 'exit':\n"
            "        break\n",
            encoding="utf-8",
        )

        diag_res = probe_lsp_diagnostics(
            self.root,
            "pkg/calc.py",
            timeout=2.0,
            server_cmd_override=[sys.executable, str(fake_lsp)],
        )
        self.assertTrue(diag_res["available"])
        self.assertFalse(diag_res["timed_out"])
        self.assertEqual(diag_res["total"], 1)
        self.assertEqual(diag_res["items"][0]["line"], 2)
        self.assertEqual(diag_res["items"][0]["col"], 5)
        self.assertEqual(diag_res["items"][0]["severity"], "warning")
        self.assertEqual(diag_res["items"][0]["code"], "W001")
        self.assertEqual(diag_res["items"][0]["message"], "Unused parameter")

        # 3. CLI lsp-diag degrades gracefully when no server installed
        with patch("harness.code.lsp_bridge.shutil.which", return_value=None):
            rc, out_js, _ = self._run_cli(["code", "lsp-diag", "pkg/calc.py", "-w", str(self.root), "--json"])
        self.assertEqual(rc, 0)
        cli_lsp = json.loads(out_js)
        self.assertEqual(cli_lsp["v"], 1)
        self.assertFalse(cli_lsp["available"])

        # 4. Bounded timeout cleanly terminates a silent LSP server
        silent_lsp = self.root / "silent_lsp.py"
        silent_lsp.write_text("import sys\nsys.stdin.buffer.read()\n", encoding="utf-8")
        to_res = probe_lsp_diagnostics(
            self.root,
            "pkg/calc.py",
            timeout=0.2,
            server_cmd_override=[sys.executable, str(silent_lsp)],
        )
        self.assertTrue(to_res["available"])
        self.assertTrue(to_res["timed_out"])
        self.assertEqual(to_res["items"], [])

    def test_lsp_terminate_proc_skips_killpg_for_non_positive_pid(self) -> None:
        from types import SimpleNamespace
        from harness.code.lsp_bridge import _terminate_proc

        for bad_pid in (0, -1, None):
            terminated = []
            fake_proc = SimpleNamespace(
                pid=bad_pid,
                stdin=None,
                stdout=None,
                poll=lambda: None,
                terminate=lambda: terminated.append("terminate"),
                kill=lambda: terminated.append("kill"),
                wait=lambda timeout=None: 0,
            )
            with patch("harness.code.lsp_bridge.os.killpg", create=True) as mock_killpg:
                _terminate_proc(fake_proc)  # type: ignore[arg-type]
                mock_killpg.assert_not_called()
            self.assertEqual(terminated, ["terminate"])

    def test_lsp_terminate_proc_skips_stdout_close_when_win_reader_alive(self) -> None:
        import os
        from types import SimpleNamespace
        from harness.code.lsp_bridge import _WinPipeReader, _terminate_proc

        for still_alive, expected_closed in ((True, False), (False, True)):
            stdout_state = {"closed": False}

            class _FakeStdout:
                @property
                def closed(self) -> bool:
                    return stdout_state["closed"]

                def close(self) -> None:
                    stdout_state["closed"] = True

            reader_events: list[str] = []

            class _FakeReader:
                def close(self) -> None:
                    reader_events.append("close")

                def join(self, timeout: float = 0.5) -> None:
                    reader_events.append(f"join:{timeout}")

                def is_alive(self) -> bool:
                    return still_alive

            fake_proc = SimpleNamespace(
                pid=12345,
                stdin=None,
                stdout=_FakeStdout(),
                poll=lambda: 0,
                terminate=lambda: None,
                kill=lambda: None,
                wait=lambda timeout=None: 0,
            )
            _terminate_proc(fake_proc, win_reader=_FakeReader())  # type: ignore[arg-type]
            self.assertEqual(stdout_state["closed"], expected_closed)
            self.assertEqual(reader_events, ["close", "join:0.5"])

        # Real _WinPipeReader.is_alive() transitions cleanly to False after pipe EOF + join
        r_fd, w_fd = os.pipe()
        reader = _WinPipeReader(r_fd)
        try:
            self.assertTrue(reader.is_alive())
            os.close(w_fd)
            w_fd = -1
            reader.close()
            reader.join(timeout=0.5)
            self.assertFalse(reader.is_alive())
        finally:
            if w_fd >= 0:
                os.close(w_fd)
            os.close(r_fd)


if __name__ == "__main__":
    unittest.main()
