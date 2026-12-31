# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for Wave 4.3: externalized Ghidra export_symbols.py,
harness.re.sync_db, and preanalyze.py single-pass symbol export integration.
"""

import argparse
import ast
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from harness.re.preanalyze import preanalyze_binary
from harness.re.scaffold import get_dirtyroom_db, scaffold_dirtyroom
from harness.re.sync_db import (
    ensure_re_schema_v2,
    execute_cmd_sync_db,
    import_ghidra_export_json,
    load_export_script_source,
    sync_ghidra_symbols_to_db,
)


def _isolate_registry(test_case: unittest.TestCase) -> None:
    reg_td = tempfile.TemporaryDirectory()
    reg_path = Path(reg_td.name) / "agyis_dirtyrooms.json"
    orig_val = os.environ.get("AGYIS_DIRTYROOM_REGISTRY")
    os.environ["AGYIS_DIRTYROOM_REGISTRY"] = str(reg_path)

    def _restore() -> None:
        if orig_val is None:
            os.environ.pop("AGYIS_DIRTYROOM_REGISTRY", None)
        else:
            os.environ["AGYIS_DIRTYROOM_REGISTRY"] = orig_val
        reg_td.cleanup()

    test_case.addCleanup(_restore)


def _sample_export_payload(
    binary_name: str = "Target.exe",
    *,
    include_strings: bool = True,
) -> dict:
    return {
        "schema_version": 1,
        "binary_name": binary_name,
        "image_base": 0x140000000,
        "functions": [
            {
                "name": "fn_main",
                "address": 0x140001000,
                "size": 128,
                "signature": "int fn_main(void)",
                "is_exported": 1,
            },
            {
                "name": "fn_helper",
                "address": 0x140001080,
                "size": 64,
                "signature": "void fn_helper(int)",
                "is_exported": 0,
            },
        ],
        "rtti_classes": [
            {
                "name": "ns::CWidget",
                "vtable_address": 0x140002000,
                "base_classes": "[]",
            }
        ],
        "xrefs": [
            {
                "from_addr": 0x140001010,
                "to_addr": 0x140002000,
                "xref_type": "DATA",
            },
            {
                "from_addr": 0x140001020,
                "to_addr": 0x140001080,
                "xref_type": "UNCONDITIONAL_CALL",
            },
        ],
        "strings": (
            [
                {
                    "value": "hello_world",
                    "address": 0x140002020,
                    "length": 11,
                    "encoding": "utf-8",
                }
            ]
            if include_strings
            else []
        ),
    }


def _write_fake_headless(bin_dir: Path, payload: dict) -> Path:
    script = bin_dir / "analyzeHeadless"
    payload_literal = json.dumps(payload)
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "out_path = None\n"
        "if '-postScript' in args:\n"
        "    idx = args.index('-postScript')\n"
        "    out_path = pathlib.Path(args[idx + 2])\n"
        "    out_path.parent.mkdir(parents=True, exist_ok=True)\n"
        f"    out_path.write_text(json.dumps({payload_literal}), encoding='utf-8')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    if sys.platform == "win32":
        wrapper = bin_dir / "analyzeHeadless.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return wrapper
    return script


class TestExportSymbolsScriptContract(unittest.TestCase):
    """Validates Jython 2.7 + Python 3.12+ dual-AST compatibility and export logic."""

    def test_dual_ast_compatibility_and_stdlib_only(self):
        src = load_export_script_source()
        tree = ast.parse(src, filename="export_symbols.py")
        forbidden_types = (ast.JoinedStr, ast.AnnAssign, ast.NamedExpr)
        for node in ast.walk(tree):
            self.assertNotIsInstance(node, forbidden_types, f"Forbidden Python 3-only syntax: {type(node).__name__}")
            if isinstance(node, ast.FunctionDef):
                self.assertIsNone(node.returns, f"Return annotation forbidden in {node.name}")
                for arg in node.args.args:
                    self.assertIsNone(arg.annotation, f"Arg annotation forbidden in {node.name}.{arg.arg}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name, {"json", "os", "sys"})
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.module, "__future__")

    def test_export_program_with_mock_ghidra_objects(self):
        with tempfile.TemporaryDirectory() as td:
            src = load_export_script_source()
            script_path = Path(td) / "export_symbols.py"
            script_path.write_text(src, encoding="utf-8")
            spec = importlib.util.spec_from_file_location("export_symbols_test", script_path)
            self.assertIsNotNone(spec)
            mod = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(mod)

            class _Iter:
                def __init__(self, items):
                    self._items = list(items)
                    self._idx = 0

                def hasNext(self):
                    return self._idx < len(self._items)

                def next(self):
                    item = self._items[self._idx]
                    self._idx += 1
                    return item

            class _Addr:
                def __init__(self, offset, mem=True):
                    self._off = offset
                    self._mem = mem

                def getOffset(self):
                    return self._off

                def isMemoryAddress(self):
                    return self._mem

            class _Body:
                def __init__(self, size):
                    self._size = size

                def getNumAddresses(self):
                    return self._size

            class _Func:
                def __init__(self, name, addr, size, sig, external=False):
                    self._name, self._addr, self._size, self._sig, self._ext = name, addr, size, sig, external

                def isExternal(self):
                    return self._ext

                def getEntryPoint(self):
                    return _Addr(self._addr)

                def getBody(self):
                    return _Body(self._size)

                def getPrototypeString(self, _a, _b):
                    return self._sig

                def getName(self):
                    return self._name

            class _NS:
                def __init__(self, name, is_global=False):
                    self._name, self._global = name, is_global

                def isGlobal(self):
                    return self._global

                def getName(self, _full):
                    return self._name

            class _Sym:
                def __init__(self, name, addr, ns_name="", is_global=True):
                    self._name, self._addr = name, addr
                    self._ns = _NS(ns_name, is_global)

                def getName(self):
                    return self._name

                def getAddress(self):
                    return _Addr(self._addr)

                def getParentNamespace(self):
                    return self._ns

            class _RefType:
                def __init__(self, name):
                    self._name = name

                def getName(self):
                    return self._name

            class _Ref:
                def __init__(self, frm, to, rtype, to_mem=True):
                    self._from, self._to, self._type = _Addr(frm), _Addr(to, to_mem), _RefType(rtype)

                def getFromAddress(self):
                    return self._from

                def getToAddress(self):
                    return self._to

                def getReferenceType(self):
                    return self._type

            class _Data:
                def __init__(self, addr, value, is_str=True):
                    self._addr, self._value, self._is_str = addr, value, is_str

                def hasStringValue(self):
                    return self._is_str

                def getValue(self):
                    return self._value

                def getAddress(self):
                    return _Addr(self._addr)

            class _Program:
                def getName(self):
                    return "Sample.exe"

                def getImageBase(self):
                    return _Addr(0x140000000)

                def getMinAddress(self):
                    return _Addr(0x140001000)

                def getFunctionManager(self):
                    funcs = [
                        _Func("fn_main", 0x140001000, 64, "int fn_main(void)"),
                        _Func("ext_printf", 0x140009000, 8, "int printf()", external=True),
                    ]
                    return type("FM", (), {"getFunctions": lambda _s, _f: _Iter(funcs)})()

                def getSymbolTable(self):
                    syms = [
                        _Sym("vftable", 0x140002000, "ns::CWidget", is_global=False),
                        _Sym("fn_main", 0x140001000),
                    ]
                    return type(
                        "ST",
                        (),
                        {
                            "getAllSymbols": lambda _s, _i: _Iter(syms),
                            "isExternalEntryPoint": lambda _s, a: a.getOffset() == 0x140001000,
                        },
                    )()

                def getReferenceManager(self):
                    refs = [
                        _Ref(0x140001010, 0x140002000, "DATA"),
                        _Ref(0x140001020, 0x140001080, "UNCONDITIONAL_CALL"),
                        _Ref(0x140001030, 0x1, "REGISTER", to_mem=False),
                    ]
                    return type("RM", (), {"getReferenceIterator": lambda _s, _a: _Iter(refs)})()

                def getListing(self):
                    data = [
                        _Data(0x140002020, "hello_world", True),
                        _Data(0x140002040, 1234, False),
                    ]
                    return type("L", (), {"getDefinedData": lambda _s, _f: _Iter(data)})()

            out_json = Path(td) / "nested" / "export.json"
            mod.export_program(_Program(), str(out_json), max_xrefs=1)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual(data["binary_name"], "Sample.exe")
            self.assertEqual(len(data["functions"]), 1)
            self.assertEqual(data["functions"][0]["name"], "fn_main")
            self.assertEqual(data["functions"][0]["is_exported"], 1)
            self.assertEqual(len(data["rtti_classes"]), 1)
            self.assertEqual(data["rtti_classes"][0]["name"], "ns::CWidget")
            self.assertEqual(len(data["xrefs"]), 1)
            self.assertEqual(len(data["strings"]), 1)
            self.assertEqual(data["strings"][0]["value"], "hello_world")


class TestSyncDbImportAndHeadless(unittest.TestCase):
    """Tests atomic JSON import, legacy schema upgrades, headless sync, and preanalyze hook."""

    def setUp(self):
        _isolate_registry(self)
        self.td = tempfile.TemporaryDirectory()
        self.workspace = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_import_atomic_replacement_idempotency_and_metadata_preservation(self):
        res_s = scaffold_dirtyroom(self.workspace, project_name="SyncProj")
        root = Path(res_s["dirtyroom_root"])
        conn = get_dirtyroom_db(root)
        self.assertIsNotNone(conn)
        try:
            conn.execute(
                "INSERT INTO binaries (name, sha256, file_size, architecture, format, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("Target.exe", "abc123", 4096, "x86_64", "PE", "2026-01-01T00:00:00Z"),
            )
            conn.commit()

            json_path = self.workspace / "export1.json"
            json_path.write_text(json.dumps(_sample_export_payload()), encoding="utf-8")

            imp1 = import_ghidra_export_json(json_path, conn)
            self.assertTrue(imp1["success"])
            self.assertEqual(imp1["counts"], {"functions": 2, "rtti_classes": 1, "xrefs": 2, "strings": 1})

            # Metadata preserved on binaries table.
            b_row = conn.execute("SELECT sha256, file_size, architecture FROM binaries WHERE name='Target.exe'").fetchone()
            self.assertEqual(b_row, ("abc123", 4096, "x86_64"))

            # Idempotent re-import produces identical counts.
            imp2 = import_ghidra_export_json(json_path, conn)
            self.assertTrue(imp2["success"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM functions").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM rtti_classes").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM xrefs").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM strings").fetchone()[0], 1)

            # Empty strings list preserves existing strings while replacing functions/xrefs.
            payload2 = _sample_export_payload(include_strings=False)
            payload2["functions"] = [payload2["functions"][0]]
            payload2["xrefs"] = []
            json_path2 = self.workspace / "export2.json"
            json_path2.write_text(json.dumps(payload2), encoding="utf-8")
            imp3 = import_ghidra_export_json(json_path2, conn)
            self.assertTrue(imp3["success"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM functions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM xrefs").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM strings").fetchone()[0], 1)
        finally:
            conn.close()

    def test_legacy_schema_a_rtti_upgrade_and_import(self):
        legacy_db = self.workspace / "legacy.db"
        conn = sqlite3.connect(str(legacy_db))
        try:
            conn.executescript(
                "CREATE TABLE binaries (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, "
                "sha256 TEXT NOT NULL, file_size INTEGER NOT NULL, architecture TEXT, format TEXT, created_at TEXT NOT NULL);"
                "CREATE TABLE functions (id INTEGER PRIMARY KEY AUTOINCREMENT, binary_id INTEGER NOT NULL, "
                "name TEXT NOT NULL, address INTEGER NOT NULL, size INTEGER NOT NULL DEFAULT 0, signature TEXT, "
                "is_exported INTEGER DEFAULT 0, created_at TEXT NOT NULL);"
                "CREATE TABLE strings (id INTEGER PRIMARY KEY AUTOINCREMENT, binary_id INTEGER NOT NULL, "
                "value TEXT NOT NULL, address INTEGER, length INTEGER NOT NULL DEFAULT 0, encoding TEXT DEFAULT 'utf-8');"
                "CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY AUTOINCREMENT, binary_id INTEGER NOT NULL, "
                "class_name TEXT NOT NULL, vtable_addr INTEGER);"
            )
            ensure_re_schema_v2(conn)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("xrefs", tables)
            self.assertIn("annotations", tables)

            json_path = self.workspace / "legacy_export.json"
            json_path.write_text(json.dumps(_sample_export_payload("Legacy.exe")), encoding="utf-8")
            imp = import_ghidra_export_json(json_path, conn)
            self.assertTrue(imp["success"])
            row = conn.execute("SELECT class_name, vtable_addr FROM rtti_classes").fetchone()
            self.assertEqual(row, ("ns::CWidget", 0x140002000))
        finally:
            conn.close()

    def test_sync_ghidra_symbols_to_db_with_fake_headless_and_cli(self):
        res_s = scaffold_dirtyroom(self.workspace, project_name="HeadlessProj")
        root = Path(res_s["dirtyroom_root"])
        payload = _sample_export_payload("Game.exe")
        fake_headless = _write_fake_headless(self.workspace, payload)

        with patch.dict(os.environ, {"PATH": f"{self.workspace}{os.pathsep}{os.environ.get('PATH', '')}"}):
            res = sync_ghidra_symbols_to_db(
                "Game.exe",
                project_name="HeadlessProj",
                dirtyroom_root=root,
            )
        self.assertTrue(res["success"], res)
        self.assertEqual(res["counts"]["functions"], 2)
        self.assertEqual(res["counts"]["xrefs"], 2)

        # CLI handler with --from-json and --json output
        json_path = self.workspace / "cli_export.json"
        json_path.write_text(json.dumps(_sample_export_payload("CliGame.exe")), encoding="utf-8")
        args = argparse.Namespace(
            binary="CliGame.exe",
            project=None,
            from_json=str(json_path),
            timeout=30,
            json=True,
        )
        out_buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(root)}), contextlib.redirect_stdout(out_buf):
            rc = execute_cmd_sync_db(args)
        self.assertEqual(rc, 0)
        parsed = json.loads(out_buf.getvalue())
        self.assertTrue(parsed["success"])
        self.assertEqual(parsed["binary"], "CliGame.exe")

    def test_preanalyze_binary_stages_and_imports_export_symbols(self):
        res_s = scaffold_dirtyroom(self.workspace, project_name="PreProj")
        root = Path(res_s["dirtyroom_root"])
        bin_path = self.workspace / "PreTarget.bin"
        bin_path.write_bytes(b"\x90" * 64)
        fake_headless = _write_fake_headless(self.workspace, _sample_export_payload("PreTarget.bin"))

        with patch("harness.re.preanalyze.find_ghidra_headless", return_value=fake_headless):
            res = preanalyze_binary(bin_path, dirtyroom_dir=root, project_name="PreProj", export_symbols=True)

        self.assertTrue(res["success"], res)
        self.assertIn("ghidra_export", res)
        self.assertTrue(res["ghidra_export"]["success"])
        self.assertEqual(res["ghidra_export"]["counts"]["xrefs"], 2)

        conn = get_dirtyroom_db(root)
        self.assertIsNotNone(conn)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM xrefs").fetchone()[0], 2)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
