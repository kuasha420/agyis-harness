#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness/hooks/ast_compactor.py (v2.2 D2 Layer 3)."""

from __future__ import annotations

import re
import unittest

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.ast_compactor import fold_code

_LINE_HASH_RE = re.compile(r"L\d+:[0-9a-f]{4}\|")


def _build_large_python() -> str:
    parts = [
        '"""Primary service module docstring.\n\nSecondary detail line.\n"""\n',
        "from __future__ import annotations\n",
        "import json\n",
        "from pathlib import Path\n\n",
        "MAX_RETRIES = 5\n\n",
        "@dataclass_like\n",
        "class OrderProcessor(BaseProcessor):\n",
        '    """Processes incoming orders safely."""\n',
    ]
    for i in range(18):
        parts.append(
            f"    @classmethod\n"
            f"    def handle_stage_{i}(cls, order_id: str, count: int = {i}) -> dict[str, int]:\n"
            f'        """Executes stage {i} validation and persistence."""\n'
            + "".join(f"        step_{k} = count + {k} * len(order_id)\n" for k in range(18))
            + "        return {'status': step_0}\n\n"
        )
    parts.append(
        "async def run_pipeline(items: list[str]) -> int:\n"
        '    """Runs the asynchronous order pipeline."""\n'
        + "".join(f"    total_{k} = len(items) + {k}\n" for k in range(25))
        + "    return total_0\n"
    )
    return "".join(parts)


def _build_large_typescript() -> str:
    parts = [
        'import { EventEmitter } from "events";\n',
        'import type { Config, Result } from "./types";\n\n',
        "export interface MetricsSnapshot {\n",
        "  total: number;\n",
        "  saved: number;\n",
        "}\n\n",
        "export class TelemetryClient extends EventEmitter {\n",
    ]
    for i in range(15):
        parts.append(
            f"  public async fetchBatch{i}(limit: number): Promise<Result> {{\n"
            f'    const tmpl = `brace_noise {{ not_a_block }} ${{limit}}`;\n'
            f"    // comment with unmatched {{ brace\n"
            + "".join(f"    const v{k} = limit + {k};\n" for k in range(16))
            + "    return { ok: true, count: v0 };\n"
            "  }\n\n"
        )
    parts.append(
        "}\n\n"
        "export const summarizeSnapshots = async (items: MetricsSnapshot[]): Promise<number> => {\n"
        + "".join(f"  const acc{k} = items.length + {k};\n" for k in range(20))
        + "  return acc0;\n"
        "};\n"
    )
    return "".join(parts)


def _build_large_rust() -> str:
    parts = [
        "use std::collections::HashMap;\n",
        "use std::io::{self, Read};\n\n",
        "pub struct CacheEntry<'a> {\n",
        "    pub key: &'a str,\n",
        "    pub size: usize,\n",
        "}\n\n",
        "pub trait StorageBackend {\n",
        "    fn read_blob(&self, key: &str) -> io::Result<Vec<u8>>;\n",
        "}\n\n",
        "impl<'a> CacheEntry<'a> {\n",
    ]
    for i in range(14):
        parts.append(
            f"    pub fn compute_slot_{i}(&self, salt: usize) -> usize {{\n"
            f"        let ch = '{{'; /* nested /* comment }} */ */\n"
            + "".join(f"        let x{k} = self.size.wrapping_add(salt + {k});\n" for k in range(16))
            + "        x0 + (ch as usize)\n"
            "    }\n\n"
        )
    parts.append(
        "}\n\n"
        "pub async fn flush_all(map: &HashMap<String, usize>) -> usize {\n"
        + "".join(f"    let n{k} = map.len() + {k};\n" for k in range(20))
        + "    n0\n"
        "}\n"
    )
    return "".join(parts)


def _build_large_go() -> str:
    parts = [
        "package worker\n\n",
        "import (\n",
        '    "context"\n',
        '    "fmt"\n',
        ")\n\n",
        "type PoolConfig struct {\n",
        "    MaxWorkers int\n",
        "    TimeoutSec int\n",
        "}\n\n",
    ]
    for i in range(15):
        parts.append(
            f"func (p *PoolConfig) RunStage{i}(ctx context.Context, id int) error {{\n"
            f"    raw := `raw string with {{ unbalanced braces`\n"
            + "".join(f"    v{k} := id + {k}\n" for k in range(18))
            + '    _ = fmt.Sprintf("%s-%d", raw, v0)\n'
            "    return ctx.Err()\n"
            "}\n\n"
        )
    return "".join(parts)


def _build_large_cpp() -> str:
    parts = [
        "#include <cstdint>\n",
        "#include <string>\n\n",
        "namespace engine {\n\n",
        "class FrameBuffer {\n",
        "public:\n",
    ]
    for i in range(14):
        parts.append(
            f"    int render_pass_{i}(int width, int height) const\n"
            "    {\n"
            '        const char* literal = "{ not a block }";\n'
            + "".join(f"        int acc_{k} = width * height + {k};\n" for k in range(16))
            + "        return acc_0 + (literal[0] != 0);\n"
            "    }\n\n"
        )
    parts.append("};\n\n} // namespace engine\n")
    return "".join(parts)


class TestAstCompactor(unittest.TestCase):
    def test_python_ast_fold_exact_spans_signatures_docstrings_and_no_hashes(self) -> None:
        src = _build_large_python()
        self.assertGreater(len(src), 16_384)
        lines = src.splitlines()

        folded = fold_code(src, file_path="services/orders.py")
        self.assertIsNotNone(folded)
        assert folded is not None
        self.assertLess(len(folded), len(src) * 0.40)
        self.assertIn("[AGYIS:AST_FOLD path=services/orders.py lang=python", folded)
        self.assertIn("# module: Primary service module docstring.", folded)
        self.assertIn("from pathlib import Path", folded)
        self.assertIn("MAX_RETRIES = 5", folded)
        self.assertIn("class OrderProcessor(BaseProcessor):  # Processes incoming orders safely.", folded)
        self.assertIn("@classmethod", folded)
        self.assertIn("def handle_stage_0(cls, order_id: str, count: int=0) -> dict[str, int]:", folded)
        self.assertIn("# Executes stage 0 validation and persistence.", folded)
        self.assertIn("async def run_pipeline(items: list[str]) -> int:", folded)
        self.assertNotRegex(folded, _LINE_HASH_RE)

        # Verify exact [L<start>-L<end>] line span for run_pipeline
        rp_start = next(i + 1 for i, ln in enumerate(lines) if ln.startswith("async def run_pipeline"))
        rp_end = len(lines)
        self.assertIn(f"[L{rp_start}-L{rp_end}] async def run_pipeline", folded)

    def test_python_strips_showing_lines_banner_and_rejects_partial_slices(self) -> None:
        src = _build_large_python()
        total_ln = len(src.splitlines())
        with_banner = f"Showing lines 1-{total_ln} of {total_ln}\n" + src
        folded = fold_code(with_banner, file_path="orders.py")
        self.assertIsNotNone(folded)
        assert folded is not None
        # Line 5 in src (after 4-line docstring), NOT shifted to line 6 by the banner
        self.assertIn("[L5] from __future__ import annotations", folded)

        # Partial slice banner starting at line 50 must NEVER fold
        partial_banner = f"Showing lines 50-{total_ln} of {total_ln}\n" + src
        self.assertIsNone(fold_code(partial_banner, file_path="orders.py"))

    def test_typescript_rust_go_cpp_structural_folding_exact_spans(self) -> None:
        # TypeScript
        ts_src = _build_large_typescript()
        self.assertGreater(len(ts_src), 8000)
        ts_folded = fold_code(ts_src, file_path="src/client.ts")
        self.assertIsNotNone(ts_folded)
        assert ts_folded is not None
        self.assertIn("lang=typescript", ts_folded)
        self.assertIn('import { EventEmitter } from "events";', ts_folded)
        self.assertIn("export interface MetricsSnapshot", ts_folded)
        self.assertIn("export class TelemetryClient extends EventEmitter", ts_folded)
        self.assertIn("public async fetchBatch0(limit: number): Promise<Result>", ts_folded)
        self.assertIn("export const summarizeSnapshots = async", ts_folded)
        self.assertNotRegex(ts_folded, _LINE_HASH_RE)

        # Verify exact span of summarizeSnapshots despite comment/template braces
        ts_lines = ts_src.splitlines()
        sum_start = next(i + 1 for i, ln in enumerate(ts_lines) if "export const summarizeSnapshots" in ln)
        self.assertIn(f"[L{sum_start}-L{len(ts_lines)}]", ts_folded)

        # Rust (with lifetimes 'a, char literal '{', and nested block comments)
        rs_src = _build_large_rust()
        rs_folded = fold_code(rs_src, file_path="src/cache.rs")
        self.assertIsNotNone(rs_folded)
        assert rs_folded is not None
        self.assertIn("lang=rust", rs_folded)
        self.assertIn("use std::collections::HashMap;", rs_folded)
        self.assertIn("pub struct CacheEntry<'a>", rs_folded)
        self.assertIn("pub trait StorageBackend", rs_folded)
        self.assertIn("impl<'a> CacheEntry<'a>", rs_folded)
        self.assertIn("pub fn compute_slot_0(&self, salt: usize) -> usize", rs_folded)
        self.assertIn("pub async fn flush_all", rs_folded)
        self.assertNotRegex(rs_folded, _LINE_HASH_RE)

        # Go (with multi-line import and raw backtick string containing '{')
        go_src = _build_large_go()
        go_folded = fold_code(go_src, file_path="pkg/pool.go")
        self.assertIsNotNone(go_folded)
        assert go_folded is not None
        self.assertIn("lang=go", go_folded)
        self.assertIn("package worker", go_folded)
        self.assertIn("type PoolConfig struct", go_folded)
        self.assertIn("func (p *PoolConfig) RunStage0(ctx context.Context, id int) error", go_folded)
        self.assertIn("func (p *PoolConfig) RunStage14(ctx context.Context, id int) error", go_folded)
        self.assertNotRegex(go_folded, _LINE_HASH_RE)

        # C++ (with Allman braces, namespace, class methods)
        cpp_src = _build_large_cpp()
        cpp_folded = fold_code(cpp_src, file_path="src/framebuffer.cpp")
        self.assertIsNotNone(cpp_folded)
        assert cpp_folded is not None
        self.assertIn("lang=cpp", cpp_folded)
        self.assertIn("#include <cstdint>", cpp_folded)
        self.assertIn("namespace engine", cpp_folded)
        self.assertIn("class FrameBuffer", cpp_folded)
        self.assertNotRegex(cpp_folded, _LINE_HASH_RE)

    def test_fail_open_on_syntax_error_non_code_and_zero_declarations(self) -> None:
        broken_py = "def broken(:\n" + ("    x = 1\n" * 400)
        self.assertIsNone(fold_code(broken_py, file_path="broken.py"))

        # Non-code extensions always return None
        self.assertIsNone(fold_code("hello\n" * 5000, file_path="notes.txt"))
        self.assertIsNone(fold_code("# heading\n" * 5000, file_path="README.md"))
        self.assertIsNone(fold_code('{"a": 1}\n' * 3000, file_path="data.json"))

        # Valid Python with zero declarations (e.g. giant literal expression) fails open
        bare_expr = "H" * 20000
        self.assertIsNone(fold_code(bare_expr, file_path="big.py"))


from hypothesis import HealthCheck, given, settings, strategies as st


@pytest.mark.unit
class TestAstCompactorProperties(unittest.TestCase):
    """Hypothesis property-based invariants for fold_code."""

    @settings(max_examples=15, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(
        raw=st.text(alphabet=st.characters(max_codepoint=127), max_size=128),
        ext=st.sampled_from([".py", ".ts", ".rs", ".go", ".cpp", ".txt"]),
    )
    def test_fold_code_never_crashes_on_arbitrary_text(self, raw: str, ext: str) -> None:
        res = fold_code(raw, file_path=f"sample{ext}")
        self.assertTrue(res is None or isinstance(res, str))

    @settings(max_examples=50, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
    @given(
        n_funcs=st.integers(min_value=1, max_value=8),
        n_classes=st.integers(min_value=0, max_value=4),
        body_lines=st.integers(min_value=10, max_value=24),
    )
    def test_python_signature_preservation_compression_and_stability(
        self, n_funcs: int, n_classes: int, body_lines: int
    ) -> None:
        parts: list[str] = ['"""Synthetic module."""\n\n']
        expected_names: list[str] = []
        for i in range(n_funcs):
            name = f"foo_{i}"
            expected_names.append(name)
            parts.append(f"def {name}(x: int) -> int:\n")
            for k in range(body_lines):
                parts.append(f"    v_{k} = x + {k}\n")
            parts.append("    return v_0\n\n")
        for i in range(n_classes):
            name = f"Bar_{i}"
            expected_names.append(name)
            parts.append(f"class {name}:\n")
            parts.append("    def run(self, x: int) -> int:\n")
            for k in range(body_lines):
                parts.append(f"        w_{k} = x * {k + 1}\n")
            parts.append("        return w_0\n\n")

        src = "".join(parts)
        folded = fold_code(src, file_path="synthetic.py")
        if folded is not None:
            for name in expected_names:
                self.assertIn(name, folded)
            if len(src) > 2048:
                self.assertLessEqual(len(folded), len(src))
            # Re-folding an already-folded summary must never crash or expand unboundedly.
            refolded = fold_code(folded, file_path="synthetic.py")
            if refolded is not None:
                self.assertLessEqual(len(refolded), len(folded))


if __name__ == "__main__":
    unittest.main()
