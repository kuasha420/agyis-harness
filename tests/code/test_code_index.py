# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for `harness.code.index`, `harness.code.parsers`, and FTS5 symbol search.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from harness.code.index import (
    SCHEMA_SQL,
    default_db_path,
    discover_indexable_files,
    open_code_index,
    rebuild_index,
    refresh_index,
)
from harness.code.parsers import parse_source
from harness.code.queries import query_outline, query_symbol
from tests._ci_timing import ci_budget


class TestCodeParsersAndIndex(unittest.TestCase):
    """Validates polyglot parsing, SQLite+FTS5 schema, incremental refresh, and gitignore skips."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_polyglot_parsers_extract_symbols_spans_and_imports(self) -> None:
        py_src = (
            'import os\n'
            'from .helpers import calc\n\n'
            'class Engine:\n'
            '    """Core compute engine."""\n'
            '    async def run(self, x: int) -> int:\n'
            '        """Execute step."""\n'
            '        return calc(x)\n\n'
            'def top_fn(a: str) -> bool:\n'
            '    return bool(a)\n'
        )
        py_parsed = parse_source(py_src, "pkg/engine.py")
        self.assertEqual(py_parsed.lang, "python")
        self.assertEqual(py_parsed.line_count, 11)
        by_qname = {s.qualified_name: s for s in py_parsed.symbols}
        self.assertIn("Engine", by_qname)
        self.assertEqual(by_qname["Engine"].kind, "class")
        self.assertEqual((by_qname["Engine"].start_line, by_qname["Engine"].end_line), (4, 8))
        self.assertEqual(by_qname["Engine"].doc_summary, "Core compute engine.")
        self.assertIn("Engine.run", by_qname)
        self.assertEqual(by_qname["Engine.run"].kind, "method")
        self.assertIn("async def run(self, x: int) -> int", by_qname["Engine.run"].signature)
        self.assertIn("top_fn", by_qname)
        imp_pairs = {(i.imported_module, i.imported_name) for i in py_parsed.imports}
        self.assertIn(("os", ""), imp_pairs)
        self.assertIn(("pkg.helpers", "calc"), imp_pairs)

        ts_src = (
            'import { Widget, render as draw } from "./widget";\n'
            '// User model\n'
            'export interface User {\n'
            '  id: string;\n'
            '}\n'
            'export type UserId = string;\n'
            'export enum Role {\n'
            '  Admin = "admin",\n'
            '}\n'
            'export class UserService {\n'
            '  async load(id: string): Promise<User> {\n'
            '    return { id };\n'
            '  }\n'
            '}\n'
            'export const formatUser = (u: User) => {\n'
            '  return u.id;\n'
            '};\n'
        )
        ts_parsed = parse_source(ts_src, "src/user.ts")
        self.assertEqual(ts_parsed.lang, "typescript")
        ts_qnames = {s.qualified_name: s for s in ts_parsed.symbols}
        self.assertEqual(ts_qnames["User"].kind, "interface")
        self.assertEqual(ts_qnames["UserId"].kind, "type")
        self.assertEqual(ts_qnames["Role"].kind, "enum")
        self.assertEqual(ts_qnames["UserService"].kind, "class")
        self.assertEqual(ts_qnames["UserService.load"].kind, "method")
        self.assertEqual((ts_qnames["UserService.load"].start_line, ts_qnames["UserService.load"].end_line), (11, 13))
        self.assertEqual(ts_qnames["formatUser"].kind, "function")
        ts_imps = {(i.imported_module, i.imported_name) for i in ts_parsed.imports}
        self.assertIn(("./widget", "Widget"), ts_imps)
        self.assertIn(("./widget", "render"), ts_imps)

        rs_src = (
            'use crate::net::Socket;\n'
            'mod config;\n'
            'pub struct Server {\n'
            '    port: u16,\n'
            '}\n'
            'impl Server {\n'
            '    pub async fn start(&self) {\n'
            '        let _ = self.port;\n'
            '    }\n'
            '}\n'
            'pub fn boot() -> bool {\n'
            '    true\n'
            '}\n'
        )
        rs_parsed = parse_source(rs_src, "src/server.rs")
        rs_qnames = {s.qualified_name: s for s in rs_parsed.symbols}
        self.assertEqual(rs_qnames["Server"].kind, "struct")
        self.assertEqual(rs_qnames["Server.start"].kind, "method")
        self.assertEqual(rs_qnames["boot"].kind, "function")
        rs_mods = {i.imported_module for i in rs_parsed.imports}
        self.assertIn("crate::net::Socket", rs_mods)
        self.assertIn("config", rs_mods)

        go_src = (
            'package app\n'
            'import (\n'
            '    "fmt"\n'
            '    "example.com/proj/pkg/store"\n'
            ')\n'
            'type Cache struct {\n'
            '    size int\n'
            '}\n'
            'func (c *Cache) Get(k string) string {\n'
            '    return fmt.Sprint(k)\n'
            '}\n'
            'func NewCache() *Cache {\n'
            '    return &Cache{}\n'
            '}\n'
        )
        go_parsed = parse_source(go_src, "pkg/app/cache.go")
        go_qnames = {s.qualified_name: s for s in go_parsed.symbols}
        self.assertEqual(go_qnames["Cache"].kind, "struct")
        self.assertEqual(go_qnames["Cache.Get"].kind, "method")
        self.assertEqual(go_qnames["NewCache"].kind, "function")
        go_mods = {i.imported_module for i in go_parsed.imports}
        self.assertIn("example.com/proj/pkg/store", go_mods)

        cpp_src = (
            '#include "math_util.hpp"\n'
            '#include <vector>\n'
            'namespace core {\n'
            'class Matrix {\n'
            'public:\n'
            '    int rows() const {\n'
            '        return 4;\n'
            '    }\n'
            '};\n'
            'int sum_all(int a, int b) {\n'
            '    return a + b;\n'
            '}\n'
            '}\n'
        )
        cpp_parsed = parse_source(cpp_src, "native/matrix.cpp")
        cpp_qnames = {s.qualified_name: s for s in cpp_parsed.symbols}
        self.assertIn("core::Matrix", cpp_qnames)
        self.assertEqual(cpp_qnames["core::Matrix"].kind, "class")
        self.assertIn("core::Matrix::rows", cpp_qnames)
        self.assertEqual(cpp_qnames["core::Matrix::rows"].kind, "method")
        self.assertIn("core::sum_all", cpp_qnames)
        cpp_incs = {i.imported_module for i in cpp_parsed.imports}
        self.assertIn("math_util.hpp", cpp_incs)
        self.assertIn("vector", cpp_incs)

    def test_external_schema_wal_and_skip_dirs_plus_gitignore(self) -> None:
        self.assertIn("CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts", SCHEMA_SQL)
        (self.root / ".gitignore").write_text("ignored_dir/\n*.gen.py\n", encoding="utf-8")
        (self.root / "src").mkdir()
        (self.root / "src" / "keep.py").write_text("def keep_me():\n    return 1\n", encoding="utf-8")
        (self.root / "src" / "skip.gen.py").write_text("def gen():\n    pass\n", encoding="utf-8")
        (self.root / "ignored_dir").mkdir()
        (self.root / "ignored_dir" / "nope.py").write_text("def nope():\n    pass\n", encoding="utf-8")
        for skipped in (".dirtyroom", "node_modules", ".venv", "__pycache__", "dist", "build", ".next", ".turbo", "data"):
            d = self.root / skipped
            d.mkdir(parents=True, exist_ok=True)
            (d / "bad.py").write_text("def should_skip():\n    pass\n", encoding="utf-8")

        discovered = [rel for rel, _ in discover_indexable_files(self.root)]
        self.assertEqual(discovered, ["src/keep.py"])

        stats = refresh_index(self.root)
        self.assertEqual(stats["indexed"], 1)
        db_file = default_db_path(self.root)
        self.assertTrue(db_file.is_file())

        conn = open_code_index(self.root, read_only=False)
        try:
            jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(jm).lower(), "wal")
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for required in ("files", "symbols", "imports", "test_map", "symbols_fts"):
                self.assertIn(required, tables)
        finally:
            conn.close()

    def test_incremental_refresh_fts5_sync_and_pruning(self) -> None:
        pkg = self.root / "pkg"
        pkg.mkdir()
        alpha = pkg / "alpha.py"
        beta = pkg / "beta.py"
        alpha.write_text("def alpha_compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
        beta.write_text("def beta_legacy() -> None:\n    pass\n", encoding="utf-8")

        first = refresh_index(self.root)
        self.assertEqual(first["indexed"], 2)
        self.assertEqual(first["deleted"], 0)

        # Warm refresh should be fast and touch 0 files
        warm = refresh_index(self.root)
        self.assertEqual(warm["indexed"], 0)
        self.assertEqual(warm["unchanged"], 2)
        self.assertLess(warm["elapsed_ms"], ci_budget(150.0))

        # Modify alpha (bump mtime and size) and delete beta
        alpha.write_text(
            "def alpha_compute(x: int) -> int:\n    return x + 2\n\n"
            "def alpha_helper() -> str:\n    return 'ok'\n",
            encoding="utf-8",
        )
        new_ns = time.time_ns() + 1_000_000_000
        os.utime(alpha, ns=(new_ns, new_ns))
        beta.unlink()

        inc = refresh_index(self.root)
        self.assertEqual(inc["indexed"], 1)
        self.assertEqual(inc["deleted"], 1)
        self.assertEqual(inc["total_files"], 1)

        # FTS5 must reflect new symbol and prune deleted symbol cleanly
        found_new = query_symbol(self.root, "alpha_helper", refresh=False)
        self.assertEqual(found_new["total"], 1)
        self.assertEqual(found_new["items"][0]["file_path"], "pkg/alpha.py")

        found_deleted = query_symbol(self.root, "beta_legacy", refresh=False)
        self.assertEqual(found_deleted["total"], 0)

        # Special punctuation / FTS5 operator input must never raise sqlite3.OperationalError
        punct_match = query_symbol(self.root, 'alpha:compute* "()', refresh=False)
        self.assertGreaterEqual(punct_match["total"], 1)
        self.assertEqual(punct_match["items"][0]["name"], "alpha_compute")
        weird_empty = query_symbol(self.root, 'OR NOT "unbalanced', refresh=False)
        self.assertEqual(weird_empty["total"], 0)

        # Outline reflects nested depth and line spans
        outline = query_outline(self.root, "pkg/alpha.py", refresh=False)
        self.assertEqual(outline["total"], 2)
        self.assertEqual([i["name"] for i in outline["items"]], ["alpha_compute", "alpha_helper"])

        # Rebuild works cleanly
        rebuilt = rebuild_index(self.root)
        self.assertTrue(rebuilt["rebuilt"])
        self.assertEqual(rebuilt["indexed"], 1)

    def test_symbol_lookup_ranking_and_kind_filter(self) -> None:
        mod = self.root / "mod.py"
        mod.write_text(
            "class Token:\n"
            "    def tokenize(self):\n"
            "        pass\n\n"
            "def token_stream():\n"
            "    pass\n\n"
            "def parse_token_header():\n"
            "    pass\n",
            encoding="utf-8",
        )
        refresh_index(self.root)

        res = query_symbol(self.root, "Token", refresh=False)
        self.assertGreaterEqual(res["total"], 3)
        self.assertEqual(res["items"][0]["name"], "Token")
        self.assertEqual(res["items"][0]["match_type"], "exact")

        methods_only = query_symbol(self.root, "token", kind="method", refresh=False)
        self.assertEqual(methods_only["total"], 1)
        self.assertEqual(methods_only["items"][0]["qualified_name"], "Token.tokenize")

        limited = query_symbol(self.root, "token", limit=2, refresh=False)
        self.assertEqual(len(limited["items"]), 2)
        self.assertTrue(limited["truncated"])

    def test_git_repo_discovery_respects_gitignore_and_skip_dirs(self) -> None:
        (self.root / ".gitignore").write_text("secret_mod.py\nignored_sub/\n", encoding="utf-8")
        (self.root / "app.py").write_text("def main():\n    return 0\n", encoding="utf-8")
        (self.root / "secret_mod.py").write_text("def leak():\n    pass\n", encoding="utf-8")
        (self.root / "ignored_sub").mkdir()
        (self.root / "ignored_sub" / "x.py").write_text("def x():\n    pass\n", encoding="utf-8")
        (self.root / "data").mkdir()
        (self.root / "data" / "dump.py").write_text("def d():\n    pass\n", encoding="utf-8")

        subprocess.run(["git", "init", "-b", "main"], cwd=self.root, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        discovered = [rel for rel, _ in discover_indexable_files(self.root)]
        self.assertEqual(discovered, ["app.py"])

    def test_adversarial_multilang_and_fts5_torture(self) -> None:
        # Rust lifetimes, raw strings, pub(crate), impl Trait for Struct
        rs_src = (
            "pub struct Borrowed<'a> {\n"
            "    data: &'a str,\n"
            "}\n"
            "impl<'a> Borrowed<'a> {\n"
            "    pub fn first<'b>(&'a self, other: &'b str) -> &'a str {\n"
            "        let _s = r#\"hello \"world\" {not a brace}\"#;\n"
            "        let _c = 'x';\n"
            "        self.data\n"
            "    }\n"
            "    pub(crate) fn second(&self) -> usize {\n"
            "        self.data.len()\n"
            "    }\n"
            "}\n"
            "impl std::fmt::Display for Borrowed<'_> {\n"
            "    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {\n"
            "        f.write_str(self.data)\n"
            "    }\n"
            "}\n"
            "impl<'a> Reader<'a> for FileBuf<'a> {\n"
            "    fn read(&self) -> usize { 0 }\n"
            "}\n"
        )
        rs_p = parse_source(rs_src, "src/borrowed.rs")
        rs_q = {s.qualified_name: s for s in rs_p.symbols}
        self.assertEqual(rs_q["Borrowed"].kind, "struct")
        self.assertEqual(rs_q["Borrowed.first"].kind, "method")
        self.assertEqual((rs_q["Borrowed.first"].start_line, rs_q["Borrowed.first"].end_line), (5, 9))
        self.assertEqual(rs_q["Borrowed.second"].kind, "method")
        self.assertIn("Borrowed.fmt", rs_q)
        self.assertIn("FileBuf.read", rs_q)

        # Go generics, interface, receiver method
        go_src = (
            "package box\n"
            'import "fmt"\n'
            "type Reader interface {\n"
            "    Read(p []byte) (int, error)\n"
            "}\n"
            "type Box[T any] struct { Val T }\n"
            "func (b *Box[T]) Get() T { return b.Val }\n"
            "func Helper[T comparable](a, b T) bool { return fmt.Sprint(a) == fmt.Sprint(b) }\n"
        )
        go_p = parse_source(go_src, "pkg/box/box.go")
        go_q = {s.qualified_name: s for s in go_p.symbols}
        self.assertEqual(go_q["Reader"].kind, "interface")
        self.assertEqual(go_q["Box"].kind, "struct")
        self.assertEqual(go_q["Box.Get"].kind, "method")
        self.assertEqual(go_q["Helper"].kind, "function")

        # TypeScript export default async function, arrow const, getters/setters
        ts_src = (
            "export default async function handleReq(req: Request): Promise<Response> {\n"
            '  return new Response("ok");\n'
            "}\n"
            "export const add = (a: number, b: number): number => a + b;\n"
            "export class Svc {\n"
            "  get val(): number { return 1; }\n"
            "  public static create(): Svc { return new Svc(); }\n"
            "}\n"
        )
        ts_p = parse_source(ts_src, "src/svc.ts")
        ts_q = {s.qualified_name: s for s in ts_p.symbols}
        self.assertEqual(ts_q["handleReq"].kind, "function")
        self.assertEqual(ts_q["add"].kind, "function")
        self.assertEqual(ts_q["Svc.val"].kind, "method")
        self.assertEqual(ts_q["Svc.create"].kind, "method")

        # C/C++ nested namespace + out-of-line method qualification
        cpp_src = (
            "namespace a::b {\n"
            "struct Point { int x; int y; };\n"
            "int Foo::baz(int x) { return x; }\n"
            "}\n"
        )
        cpp_p = parse_source(cpp_src, "native/foo.cpp")
        cpp_q = {s.qualified_name: s for s in cpp_p.symbols}
        self.assertIn("a::b::Point", cpp_q)
        self.assertIn("a::b::Foo::baz", cpp_q)

        # Python @dataclass + nested class + async def
        py_src = (
            "from dataclasses import dataclass\n"
            "@dataclass\n"
            "class Outer:\n"
            "    class Inner:\n"
            "        async def compute(self) -> int:\n"
            "            return 2\n"
        )
        py_p = parse_source(py_src, "pkg/dc.py")
        py_q = {s.qualified_name: s for s in py_p.symbols}
        self.assertEqual(py_q["Outer.Inner"].kind, "class")
        self.assertEqual(py_q["Outer.Inner.compute"].kind, "method")

        # FTS5 torture battery: zero OperationalError crashes across adversarial inputs
        (self.root / "sym.py").write_text("def handle_req():\n    pass\n", encoding="utf-8")
        refresh_index(self.root)
        torture = [
            "", "   ", "-", "::", "*", '"unclosed', "NOT", "OR", "AND", "^", "(", ")",
            "foo-bar", "crate::net::Socket", "a AND b", "a OR b", "NOT a", '"foo" NEAR "bar"',
            "café", "日本語", "🚀", "a" * 300, "foo*", "*bar", "foo:bar", "((()))", '""',
        ]
        for q in torture:
            res = query_symbol(self.root, q, refresh=False, limit=5)
            self.assertEqual(res["v"], 1)


if __name__ == "__main__":
    unittest.main()
