#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Test Suite for PSL PostToolUse Output Compactor Hook

Verifies:
1. Small output (<2KB) -> passed unmodified.
2. Large output (>10KB) -> successfully compacted with head (500 chars),
   tail (1,000 chars), and error/diagnostic markers preserved.
3. Failing output (non-zero exit code) -> full error preserved.
4. Edge cases (empty input, invalid JSON, missing fields, non-string outputs).
5. PostToolUse contract compliance (valid JSON `{}` on stdout, exit code 0).
6. State persistence and diagnostic logging in state directory.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

import types

from harness.hooks.compaction_advisory import evaluate_safety_retry_advisory
from harness.hooks.mcp_compactor import (
    prune_chrome_devtools,
    prune_cua_driver,
    prune_google_workspace,
)
from harness.hooks.output_compactor_hook import RE_CLI_MAX_OUTPUT_CHARS


# Ensure harness is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[2]

from harness.hooks.output_compactor_hook import (
    compact_output,
    extract_output_and_status,
    main as compactor_main,
    process_payload,
    MAX_OUTPUT_CHARS,
    HEAD_CHARS,
    TAIL_CHARS,
)


class TestOutputCompactor(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.temp_dir.name)
        self.hook_script = PROJECT_ROOT / "harness" / "hooks" / "output_compactor_hook.py"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_state_dir_resolution_ignores_legacy_psl(self):
        """Verifies get_state_dir honors AGYIS_HARNESS_STATE_DIR and ignores legacy PSL_HARNESS_STATE_DIR."""
        from harness.hooks.output_compactor_hook import get_state_dir
        with tempfile.TemporaryDirectory() as td_agyis, tempfile.TemporaryDirectory() as td_psl:
            with patch.dict(os.environ, {
                "AGYIS_HARNESS_STATE_DIR": td_agyis,
                "PSL_HARNESS_STATE_DIR": td_psl,
            }):
                self.assertEqual(get_state_dir(), Path(td_agyis))

            with patch.dict(os.environ, {
                "PSL_HARNESS_STATE_DIR": td_psl,
            }, clear=False):
                os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
                self.assertNotEqual(get_state_dir(), Path(td_psl))

    def test_state_dir_fallback_alignment_across_hooks(self):
        """Verifies that when env vars are unset, all hooks resolve to identical fallback directory."""
        from harness.hooks.output_compactor_hook import get_state_dir as compactor_state_dir
        from harness.hooks.anti_loop_hook import get_state_dir as anti_loop_state_dir
        from harness.hooks.completion_fence_hook import get_state_dir as fence_state_dir
        from harness.utils.state import get_state_dir as canonical_state_dir

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            d1 = compactor_state_dir()
            d2 = anti_loop_state_dir()
            d3 = fence_state_dir()
            d4 = canonical_state_dir()
            self.assertEqual(d1, d4)
            self.assertEqual(d2, d4)
            self.assertEqual(d3, d4)


    # -------------------------------------------------------------------------
    # 1. Small Output (<2KB) -> Unmodified
    # -------------------------------------------------------------------------
    def test_small_output_unmodified(self) -> None:
        """Outputs strictly <= 2048 characters must pass completely unmodified."""
        # 100 characters
        short_text = "Standard short log output: All 4 tests passed successfully."
        self.assertEqual(compact_output(short_text), short_text)

        # 1,500 characters
        mid_text = "A" * 1500
        self.assertEqual(compact_output(mid_text), mid_text)

        # Boundary: Exactly 2048 characters
        boundary_2048 = "B" * MAX_OUTPUT_CHARS
        self.assertEqual(compact_output(boundary_2048), boundary_2048)

    def test_small_output_payload_processing(self) -> None:
        """Verifies process_payload returns wasCompacted=False for small outputs."""
        small_text = "System check OK. No anomalies detected."
        payload = {
            "conversationId": "test-conv-small",
            "stepIdx": 10,
            "output": small_text,
            "exitCode": 0,
        }
        record = process_payload(payload, state_dir=self.state_dir)
        self.assertFalse(record["wasCompacted"])
        self.assertEqual(record["originalChars"], len(small_text))
        self.assertEqual(record["compactedChars"], len(small_text))
        self.assertEqual(record["savedChars"], 0)
        self.assertEqual(record["compactedOutput"], small_text)

    # -------------------------------------------------------------------------
    # 2. Large Output (>10KB) -> Head, Tail, and Error Markers Preserved
    # -------------------------------------------------------------------------
    def test_large_output_compacted_with_head_tail_and_error_markers(self) -> None:
        """
        Outputs > 10KB must be compacted while strictly preserving:
        - First 500 characters (head)
        - Last 1,000 characters (tail)
        - All lines containing exit code, fatal, error, or failure keywords
        - Compaction marker reporting truncated character count
        """
        # Construct >10KB payload (approx 12KB)
        head_content = "HEAD_START_" + ("H" * 479) + "_HEAD_END_"  # 500 chars
        self.assertEqual(len(head_content), 500)

        tail_content = "_TAIL_START_" + ("T" * 979) + "_TAIL_END"  # 1000 chars
        self.assertEqual(len(tail_content), 1000)

        middle_lines = [
            "Normal trace line: initializing connection pool...",
            "Normal trace line: loading cached fixtures...",
            "[CRITICAL_ERROR] Database connection pool timed out on replica-3",
            "Normal trace line: retrying pool connection...",
            "FATAL: unhandled kernel exception in worker sub-process",
            "Normal trace line: flushing pending telemetry buffers...",
            "Process exited with exit code: 137 (OOM Killer invoked)",
            "Normal trace line: writing crash snapshot...",
            "Detected failure in post-flight validation pipeline",
            "Normal trace line: teardown complete.",
        ]
        # Pad with 10,000 characters of ordinary log noise
        padding_filler = "LOG_FILLER_NOISE: " + ("x" * 80) + "\n"
        middle_noise = padding_filler * 100

        full_middle = "\n".join(middle_lines) + "\n" + middle_noise
        large_output = f"{head_content}\n{full_middle}\n{tail_content}"
        self.assertGreater(len(large_output), 10_000)

        compacted = compact_output(large_output, exit_code=0)

        # 1. Substantially smaller than original
        self.assertLess(len(compacted), len(large_output))

        # 2. First 500 characters strictly preserved
        self.assertTrue(
            compacted.startswith(head_content),
            "Compacted output must start with the exact first 500 characters.",
        )

        # 3. Last 1000 characters strictly preserved
        self.assertTrue(
            compacted.endswith(tail_content),
            "Compacted output must end with the exact last 1000 characters.",
        )

        # 4. Error, fatal, failure, and exit code lines preserved
        self.assertIn("[CRITICAL_ERROR] Database connection pool timed out on replica-3", compacted)
        self.assertIn("FATAL: unhandled kernel exception in worker sub-process", compacted)
        self.assertIn("Process exited with exit code: 137 (OOM Killer invoked)", compacted)
        self.assertIn("Detected failure in post-flight validation pipeline", compacted)

        # 5. Compactor marker present
        self.assertIn("[... AGYIS Compactor:", compacted)
        self.assertIn("characters truncated", compacted)

        # 6. Non-error middle filler omitted
        self.assertNotIn(middle_noise, compacted)

    def test_large_output_payload_processing_and_savings(self) -> None:
        """Verifies process_payload records accurate metrics for >10KB compaction."""
        head = "H" * HEAD_CHARS
        tail = "T" * TAIL_CHARS
        noise = "N" * 15000
        large_output = head + noise + tail
        self.assertEqual(len(large_output), 16500)

        payload = {
            "conversationId": "test-conv-large",
            "stepIdx": 42,
            "toolCall": {"name": "run_command"},
            "output": large_output,
            "exitCode": 0,
        }
        record = process_payload(payload, state_dir=self.state_dir)
        self.assertTrue(record["wasCompacted"])
        self.assertEqual(record["originalChars"], 16500)
        self.assertGreater(record["savedChars"], 14000)
        self.assertEqual(record["compactedChars"], len(record["compactedOutput"]))

        # Check cached state files
        conv_file = self.state_dir / "compactor_test-conv-large.json"
        last_file = self.state_dir / "last_compaction.json"
        txt_file = self.state_dir / "last_compacted_output.txt"
        log_file = self.state_dir / "compactor_diagnostics.log"

        self.assertTrue(conv_file.exists())
        self.assertTrue(last_file.exists())
        self.assertTrue(txt_file.exists())
        self.assertTrue(log_file.exists())

        saved_data = json.loads(conv_file.read_text(encoding="utf-8"))
        self.assertEqual(saved_data["conversationId"], "test-conv-large")
        self.assertEqual(saved_data["stepIdx"], 42)
        self.assertTrue(saved_data["wasCompacted"])

    # -------------------------------------------------------------------------
    # 3. Failing Output (Non-Zero Exit Code) -> Full Error Preserved
    # -------------------------------------------------------------------------
    def test_failing_output_preserved_full(self) -> None:
        """
        When exit code is non-zero or error status is detected, the entire output
        must be preserved without any compaction or truncation.
        """
        head = "H" * HEAD_CHARS
        tail = "T" * TAIL_CHARS
        noise = "DETAILED_TRACEBACK_LINE_" * 500  # ~12KB
        failing_output = f"{head}\n{noise}\n{tail}"
        self.assertGreater(len(failing_output), 12000)

        # Exit code 1
        res1 = compact_output(failing_output, exit_code=1)
        self.assertEqual(res1, failing_output)

        # Exit code 127 (command not found)
        res127 = compact_output(failing_output, exit_code=127)
        self.assertEqual(res127, failing_output)

        # Exit code 255 (SSH failure)
        res255 = compact_output(failing_output, exit_code=255)
        self.assertEqual(res255, failing_output)

        # is_error flag True
        res_err = compact_output(failing_output, exit_code=0, is_error=True)
        self.assertEqual(res_err, failing_output)

    def test_failing_output_via_payload_variants(self) -> None:
        """Verifies failure detection across different PostToolUse payload formats."""
        large_error = "Traceback (most recent call last):\n" + ("  File 'app.py', line 12\n" * 400)
        self.assertGreater(len(large_error), 10000)

        # 1. Payload with explicit error string
        p1 = {"output": large_error, "error": "exit status 1"}
        r1 = process_payload(p1, state_dir=self.state_dir)
        self.assertFalse(r1["wasCompacted"])
        self.assertEqual(r1["compactedOutput"], large_error)
        self.assertEqual(r1["exitCode"], 1)

        # 2. Payload with exit_code in arguments
        p2 = {"output": large_error, "exit_code": 2}
        r2 = process_payload(p2, state_dir=self.state_dir)
        self.assertFalse(r2["wasCompacted"])
        self.assertEqual(r2["compactedOutput"], large_error)

        # 3. Payload with status = ERROR
        p3 = {"output": large_error, "status": "ERROR"}
        r3 = process_payload(p3, state_dir=self.state_dir)
        self.assertFalse(r3["wasCompacted"])
        self.assertEqual(r3["compactedOutput"], large_error)

        # 4. Text containing exit code failure pattern on command execution tool
        text_with_exit_code = f"{large_error}\nCommand failed with exit code: 1"
        p4 = {"toolCall": {"name": "run_command", "args": {"CommandLine": "cmd"}}, "output": text_with_exit_code}
        r4 = process_payload(p4, state_dir=self.state_dir)
        self.assertFalse(r4["wasCompacted"])
        self.assertEqual(r4["exitCode"], 1)
        self.assertTrue(r4["isError"])

        # 5. Non-command read_file (>32KB) containing exit code text must still compact
        huge_read = ("x" * 35000) + "\nCommand failed with exit code: 1"
        p5 = {"toolCall": {"name": "read_file", "args": {"AbsolutePath": "/tmp/app.log"}}, "output": huge_read}
        r5 = process_payload(p5, state_dir=self.state_dir)
        self.assertTrue(r5["wasCompacted"])
        self.assertEqual(r5["exitCode"], 0)
        self.assertFalse(r5["isError"])

    # -------------------------------------------------------------------------
    # 4. Edge Cases: Empty Input, Invalid JSON, Boundary Lengths
    # -------------------------------------------------------------------------
    def test_edge_cases_empty_and_none(self) -> None:
        """Verifies empty strings and None values produce empty output without errors."""
        self.assertEqual(compact_output(""), "")
        self.assertEqual(compact_output(None), "")

        # Empty payload
        record = process_payload({}, state_dir=self.state_dir)
        self.assertFalse(record["wasCompacted"])
        self.assertEqual(record["compactedOutput"], "")

    def test_edge_case_boundary_2049(self) -> None:
        """An output of 2,049 chars with exit_code=0 is the first length compacted."""
        head = "H" * HEAD_CHARS
        tail = "T" * TAIL_CHARS
        middle = "M" * (2049 - HEAD_CHARS - TAIL_CHARS)
        output_2049 = head + middle + tail
        self.assertEqual(len(output_2049), 2049)

        compacted = compact_output(output_2049, exit_code=0)
        self.assertTrue(compacted.startswith(head))
        self.assertTrue(compacted.endswith(tail))
        self.assertIn("characters truncated", compacted)

    def test_transcript_fallback_lookup(self) -> None:
        """When output is missing from payload, reads step content from transcript file."""
        transcript_file = self.state_dir / "transcript.jsonl"
        large_tool_content = "STEP_HEAD_" + ("Z" * 12000) + "_STEP_TAIL"
        step_payload = {
            "step_index": 7,
            "type": "GENERIC",
            "content": large_tool_content,
        }
        transcript_file.write_text(json.dumps(step_payload) + "\n", encoding="utf-8")

        payload = {
            "conversationId": "test-transcript-fallback",
            "stepIdx": 7,
            "transcriptPath": str(transcript_file),
            "exitCode": 0,
        }
        record = process_payload(payload, state_dir=self.state_dir)
        self.assertTrue(record["wasCompacted"])
        self.assertEqual(record["originalChars"], len(large_tool_content))
        self.assertTrue(record["compactedOutput"].startswith("STEP_HEAD_"))

    # -------------------------------------------------------------------------
    # 5. CLI Subprocess & PostToolUse Contract Compliance
    # -------------------------------------------------------------------------
    def test_cli_post_tool_use_contract_success(self) -> None:
        """PostToolUse contract emits overwriteResult when output is compacted."""
        payload = json.dumps({
            "conversationId": "cli-test-ok",
            "stepIdx": 1,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok"}},
            "output": "A" * 15000,
            "exitCode": 0,
        })
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                res = json.loads(mock_out.getvalue().strip())
                self.assertIn("overwriteResult", res)
                self.assertTrue(len(res["overwriteResult"]) < 15000)

    def test_cli_post_tool_use_error_preservation(self) -> None:
        """run_command with non-zero exit code preserves output and emits `{}`."""
        payload = json.dumps({
            "conversationId": "cli-test-err",
            "stepIdx": 2,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "false"}},
            "output": "Error: " + ("E" * 5000),
            "exitCode": 1,
        })
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    def test_cli_post_tool_use_read_file_verbatim(self) -> None:
        """read_file output <= 32KB is preserved verbatim and emits `{}`."""
        payload = json.dumps({
            "conversationId": "cli-test-read-verbatim",
            "stepIdx": 3,
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/foo.txt"}},
            "output": "F" * 15000,
            "exitCode": 0,
        })
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    def test_cli_post_tool_use_read_file_compacted(self) -> None:
        """read_file output > 32KB is compacted and emits overwriteResult."""
        payload = json.dumps({
            "conversationId": "cli-test-read-compacted",
            "stepIdx": 4,
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/large.txt"}},
            "output": "F" * 40000,
            "exitCode": 0,
        })
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(payload)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                res = json.loads(mock_out.getvalue().strip())
                self.assertIn("overwriteResult", res)
                self.assertTrue(len(res["overwriteResult"]) < 40000)

    def test_cli_post_tool_use_contract_empty_stdin(self) -> None:
        """Empty stdin must gracefully output `{}` with exit code 0."""
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO("")), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    def test_cli_post_tool_use_contract_invalid_json(self) -> None:
        """Malformed JSON on stdin must gracefully output `{}` with exit code 0."""
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO("<<<MALFORMED_JSON_PAYLOAD>>>{")), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    def test_cli_post_tool_use_contract_non_dict_json(self) -> None:
        """Non-dict JSON (e.g. array or primitive) must output `{}` with exit code 0."""
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO("[1, 2, 3]")), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    # -------------------------------------------------------------------------
    # 7. Milestone 4 Enhancements: Pre-slicing, Diagnostic Bounds, JSON Brackets
    # -------------------------------------------------------------------------
    def test_preslice_on_large_middle_segment(self) -> None:
        """
        When middle segment exceeds PRESLICE_THRESHOLD (200KB), it must be
        pre-sliced into head (100KB) and tail (100KB) chunks before line splitting,
        preserving diagnostic error lines from the boundaries while ignoring deep middle lines.
        """
        head = "H" * HEAD_CHARS
        tail = "T" * TAIL_CHARS

        # Create middle of 300KB
        early_error = "ERROR: early failure in disassembly pipeline\n"
        deep_center_error = "FATAL: deep skipped center failure\n"
        late_error = "FAILURE: late validation failure\n"

        chunk_head = "A" * (100_000 - len(early_error))
        chunk_center_1 = "B" * 50_000
        chunk_center_2 = "B" * 50_000
        chunk_tail = "C" * (100_000 - len(late_error))

        middle = (
            early_error
            + chunk_head
            + chunk_center_1
            + deep_center_error
            + chunk_center_2
            + late_error
            + chunk_tail
        )
        self.assertGreater(len(middle), 200_000)

        output = f"{head}{middle}{tail}"
        compacted = compact_output(output, exit_code=0)

        # Early and late errors preserved from 100KB slices
        self.assertIn("ERROR: early failure in disassembly pipeline", compacted)
        self.assertIn("FAILURE: late validation failure", compacted)
        # Deep center error was skipped by 200KB pre-slicing
        self.assertNotIn("FATAL: deep skipped center failure", compacted)
        self.assertIn("[... AGYIS Compactor:", compacted)

    def test_bounding_preserved_diagnostic_error_lines_to_max_50(self) -> None:
        """
        When middle contains >50 lines with error keywords, only the first
        MAX_PRESERVED_DIAGNOSTIC_LINES (50) lines must be preserved.
        """
        head = "H" * HEAD_CHARS
        tail = "T" * TAIL_CHARS

        # Generate 80 diagnostic error lines
        error_lines = [f"ERROR line {i:02d}: critical fault detected" for i in range(80)]
        middle = "\n".join(error_lines) + "\n" + ("X" * 3000)

        compacted = compact_output(f"{head}\n{middle}\n{tail}", exit_code=0)

        # Compaction banner reports exactly 50 diagnostic lines
        self.assertIn("50 diagnostic lines preserved", compacted)
        self.assertIn("ERROR line 00: critical fault detected", compacted)
        self.assertIn("ERROR line 49: critical fault detected", compacted)
        self.assertNotIn("ERROR line 50: critical fault detected", compacted)
        self.assertNotIn("ERROR line 79: critical fault detected", compacted)

    def test_structural_json_bracket_preservation(self) -> None:
        """
        When original output has outer JSON object '{ ... }' or array '[ ... ]'
        brackets, the compacted output must maintain valid outer structural brackets.
        """
        # Object format
        obj_inner = ", ".join(f'"key_{i}": "value_{i}"' for i in range(500))
        json_obj = "{\n" + obj_inner + "\n}"
        self.assertGreater(len(json_obj), 2048)

        compacted_obj = compact_output(json_obj, exit_code=0)
        self.assertTrue(compacted_obj.strip().startswith("{"), "Compacted JSON object must start with '{'")
        self.assertTrue(compacted_obj.strip().endswith("}"), "Compacted JSON object must end with '}'")

        # Array format
        arr_inner = ", ".join(f'"item_{i}"' for i in range(500))
        json_arr = "[\n" + arr_inner + "\n]"
        self.assertGreater(len(json_arr), 2048)

        compacted_arr = compact_output(json_arr, exit_code=0)
        self.assertTrue(compacted_arr.strip().startswith("["), "Compacted JSON array must start with '['")
        self.assertTrue(compacted_arr.strip().endswith("]"), "Compacted JSON array must end with ']'")

        # Test outer bracket restoration when head/tail lack them
        output_brackets = "  {  " + ("x" * 3000) + "  }  "
        compacted_brackets = compact_output(output_brackets, exit_code=0, head_chars=2, tail_chars=2)
        self.assertTrue(compacted_brackets.strip().startswith("{"))
        self.assertTrue(compacted_brackets.strip().endswith("}"))


def _make_python_code(func_count: int = 24) -> str:
    blocks = ['"""Sample service module."""\n', "import os\n", "from pathlib import Path\n\n"]
    for i in range(func_count):
        blocks.append(
            f"def compute_metric_{i}(alpha: int, beta: int) -> int:\n"
            f'    """Computes metric variant {i}."""\n'
            + "".join(f"    v_{k} = alpha * {k + 1} + beta\n" for k in range(22))
            + "    return v_0\n\n"
        )
    return "".join(blocks)


class TestOutputCompactorV22(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.ws_dir = self.root / "workspace"
        self.db_dir = self.root / "conversations"
        self.state_dir.mkdir()
        self.ws_dir.mkdir()
        self.db_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unsliced_ast_fold_vs_explicit_slice_raw_up_to_32kb(self) -> None:
        py_file = self.ws_dir / "big_service.py"
        code = _make_python_code(func_count=26)
        self.assertGreater(len(code), 16_384)
        self.assertLess(len(code), 32_768)
        py_file.write_text(code, encoding="utf-8")

        # 1. Unsliced read > 16KB -> AST folds cleanly via Layer 3
        rec_unsliced = process_payload(
            {
                "conversationId": "c-v22-ast",
                "stepIdx": 1,
                "workspaceDir": str(self.ws_dir),
                "toolCall": {"name": "read_file", "args": {"Path": str(py_file)}},
                "output": code,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
            db_dir=self.db_dir,
        )
        self.assertTrue(rec_unsliced["wasCompacted"])
        self.assertEqual(rec_unsliced["compactionMode"], "ast_fold")
        self.assertIn("[AGYIS:AST_FOLD", rec_unsliced["compactedOutput"])
        self.assertIn("def compute_metric_0(alpha: int, beta: int) -> int:", rec_unsliced["compactedOutput"])
        self.assertLess(rec_unsliced["compactedChars"], len(code) // 3)

        # 2. Explicit slice > 16KB and <= 32KB NEVER AST-folds — passes 100% raw verbatim!
        rec_sliced = process_payload(
            {
                "conversationId": "c-v22-ast",
                "stepIdx": 2,
                "workspaceDir": str(self.ws_dir),
                "toolCall": {
                    "name": "read_file",
                    "args": {"Path": str(py_file), "StartLine": 1, "EndLine": 500},
                },
                "output": code,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
            db_dir=self.db_dir,
        )
        self.assertFalse(rec_sliced["wasCompacted"])
        self.assertEqual(rec_sliced["compactedOutput"], code)

        # 2b. StartLine-only and EndLine-only explicit slices NEVER AST-fold either!
        for step_no, extra_args in ((21, {"StartLine": 1}), (22, {"EndLine": 450})):
            rec_half = process_payload(
                {
                    "conversationId": "c-v22-ast",
                    "stepIdx": step_no,
                    "workspaceDir": str(self.ws_dir),
                    "toolCall": {"name": "view_file", "args": {"Path": str(py_file), **extra_args}},
                    "output": code,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
                db_dir=self.db_dir,
            )
            self.assertFalse(rec_half["wasCompacted"], f"Slice {extra_args} must not AST-fold")
            self.assertEqual(rec_half["compactedOutput"], code)

        # 3. Unchanged re-read of unsliced -> dedup stub; consecutive 3rd read -> force-hydrate raw!
        rec_dedup = process_payload(
            {
                "conversationId": "c-v22-ast",
                "stepIdx": 3,
                "workspaceDir": str(self.ws_dir),
                "toolCall": {"name": "read_file", "args": {"Path": str(py_file)}},
                "output": code,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
            db_dir=self.db_dir,
        )
        self.assertTrue(rec_dedup["wasCompacted"])
        self.assertEqual(rec_dedup["compactionMode"], "read_dedup")
        self.assertIn("[AGYIS:READ_DEDUP", rec_dedup["compactedOutput"])

        rec_force = process_payload(
            {
                "conversationId": "c-v22-ast",
                "stepIdx": 4,
                "workspaceDir": str(self.ws_dir),
                "toolCall": {"name": "read_file", "args": {"Path": str(py_file)}},
                "output": code,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
            db_dir=self.db_dir,
        )
        self.assertFalse(rec_force["wasCompacted"])
        self.assertEqual(rec_force["compactionMode"], "force_hydrate")
        self.assertEqual(rec_force["compactedOutput"], code)

    def test_policy_v2_toml_wiring_and_error_passthrough_contract(self) -> None:
        # Workspace policy.toml disables read_compactor -> 20KB Python passes raw verbatim
        agyis_dir = self.ws_dir / ".agyis"
        agyis_dir.mkdir()
        (agyis_dir / "policy.toml").write_text(
            "schema_version = 2\n\n[read_compactor]\nenabled = false\n",
            encoding="utf-8",
        )
        py_file = self.ws_dir / "disabled_pol.py"
        code = _make_python_code(func_count=26)
        py_file.write_text(code, encoding="utf-8")

        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(self.root / "empty_cfg")}):
            rec_off = process_payload(
                {
                    "conversationId": "c-pol-off",
                    "stepIdx": 1,
                    "workspaceDir": str(self.ws_dir),
                    "toolCall": {"name": "read_file", "args": {"Path": str(py_file)}},
                    "output": code,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
                db_dir=self.db_dir,
            )
        self.assertFalse(rec_off["wasCompacted"])
        self.assertEqual(rec_off["compactionMode"], "legacy_read")
        self.assertEqual(rec_off["compactedOutput"], code)

        # Policy v2 custom tuning: dedup_enabled = false + lower ast_fold_threshold_chars
        (agyis_dir / "policy.toml").write_text(
            "schema_version = 2\n\n[read_compactor]\nenabled = true\ndedup_enabled = false\n"
            "ast_fold_threshold_chars = 4096\n\n[mcp_pruner]\ndeny_servers = [\"cua-driver\"]\n",
            encoding="utf-8",
        )
        small_py = self.ws_dir / "small_tune.py"
        small_code = _make_python_code(func_count=8)
        self.assertGreater(len(small_code), 4096)
        self.assertLess(len(small_code), 16_384)
        small_py.write_text(small_code, encoding="utf-8")
        with patch.dict(os.environ, {"AGYIS_CONFIG_DIR": str(self.root / "empty_cfg")}):
            r_fold = process_payload(
                {
                    "conversationId": "c-pol-tune",
                    "stepIdx": 1,
                    "workspaceDir": str(self.ws_dir),
                    "toolCall": {"name": "read_file", "args": {"Path": str(small_py)}},
                    "output": small_code,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
                db_dir=self.db_dir,
            )
            self.assertEqual(r_fold["compactionMode"], "ast_fold")
            # Re-read with dedup_enabled=false must NOT emit READ_DEDUP
            r_nodedup = process_payload(
                {
                    "conversationId": "c-pol-tune",
                    "stepIdx": 2,
                    "workspaceDir": str(self.ws_dir),
                    "toolCall": {"name": "read_file", "args": {"Path": str(small_py)}},
                    "output": small_code,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
                db_dir=self.db_dir,
            )
            self.assertNotEqual(r_nodedup["compactionMode"], "read_dedup")
            # deny_servers=["cua-driver"] bypasses cua-driver pruning cleanly
            cua_raw = json.dumps({"elements": [{"role": "generic", "bounds": [0, 0, 0, 0]}]}, indent=2)
            r_cua_denied = process_payload(
                {
                    "conversationId": "c-pol-tune",
                    "stepIdx": 3,
                    "workspaceDir": str(self.ws_dir),
                    "toolCall": {"name": "mcp_cua_driver_snapshot"},
                    "output": cua_raw,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
            self.assertFalse(r_cua_denied["wasCompacted"])
            self.assertEqual(r_cua_denied["compactedOutput"], cua_raw)

        # Error pass-through (Probe 1): non-empty error field MUST emit `{}` on stdout
        err_payload = {
            "conversationId": "c-err-probe1",
            "stepIdx": 2,
            "toolCall": {"name": "read_file", "args": {"Path": str(py_file)}},
            "output": code,
            "error": "permission denied",
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(err_payload))), patch(
                "sys.stdout", new_callable=io.StringIO
            ) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

    def test_structured_tool_compactors_with_restorable_spills(self) -> None:
        # 1. grep_search (dedup + per-file groups + overflow counts + restorable spill)
        grep_lines = []
        for f_idx in range(24):
            for l_idx in range(5):
                line = f"src/mod_{f_idx:02d}.py:{l_idx + 10}:def handler_{f_idx}_{l_idx}(payload): return True"
                grep_lines.append(line)
                if l_idx == 0:
                    grep_lines.append(line)  # intentional duplicate
        grep_raw = "\n".join(grep_lines)
        rec_grep = process_payload(
            {
                "conversationId": "c-tools",
                "stepIdx": 10,
                "toolCall": {"name": "grep_search"},
                "output": grep_raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_grep["wasCompacted"])
        self.assertIn("[AGYIS:GREP_COMPACT matches=120 files=24", rec_grep["compactedOutput"])
        self.assertIn("omitted_matches=", rec_grep["compactedOutput"])
        spill_grep = rec_grep["compactedOutput"].split("spill=")[1].split("]")[0]
        self.assertEqual(Path(spill_grep).read_text(encoding="utf-8"), grep_raw)

        # 2. find_by_name
        find_paths = [f"packages/svc_{i // 10}/file_{i:03d}.ts" for i in range(90)] + [
            "packages/svc_0/file_000.ts"
        ]
        find_raw = "\n".join(find_paths)
        rec_find = process_payload(
            {
                "conversationId": "c-tools",
                "stepIdx": 11,
                "toolCall": {"name": "find_by_name"},
                "output": find_raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_find["wasCompacted"])
        self.assertIn("[AGYIS:FIND_COMPACT total=91 unique=90", rec_find["compactedOutput"])
        self.assertIn("omitted=55", rec_find["compactedOutput"])
        spill_find = rec_find["compactedOutput"].split("spill=")[1].split("]")[0]
        self.assertEqual(Path(spill_find).read_text(encoding="utf-8"), find_raw)

        # 3. list_dir (verifies files starting with 'd' are NOT misclassified as dirs)
        list_lines = ["alpha_dir/", "beta_dir/"] + [f"data_{i:03d}_payload_entry_name.json" for i in range(85)]
        list_raw = "\n".join(list_lines)
        rec_list = process_payload(
            {
                "conversationId": "c-tools",
                "stepIdx": 12,
                "toolCall": {"name": "list_dir"},
                "output": list_raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_list["wasCompacted"])
        self.assertIn("[AGYIS:LIST_DIR_COMPACT total=87 dirs=2 files=85", rec_list["compactedOutput"])
        self.assertIn("omitted=47", rec_list["compactedOutput"])
        spill_list = rec_list["compactedOutput"].split("spill=")[1].split("]")[0]
        self.assertEqual(Path(spill_list).read_text(encoding="utf-8"), list_raw)

        # 4. read_board (JSON format with duplicate seq & request_id stripping)
        board_obj = {
            "messages": [
                {
                    "seq": i,
                    "agent": f"worker-{i % 3}",
                    "text": f"Detailed status update #{i}: " + ("telemetry_block " * 25),
                    "time": "2026-12-26 01:00:00",
                    "request_id": f"req-uuid-{i:04d}-abcdef",
                }
                for i in range(1, 30)
            ],
            "head": 29,
            "note": "more messages available",
        }
        board_raw = json.dumps(board_obj)
        rec_board = process_payload(
            {
                "conversationId": "c-tools",
                "stepIdx": 13,
                "toolCall": {"name": "read_board"},
                "output": board_raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_board["wasCompacted"])
        self.assertIn("[AGYIS:BOARD_COMPACT head=29 messages=29 shown=20 omitted=9", rec_board["compactedOutput"])
        self.assertNotIn("req-uuid-", rec_board["compactedOutput"])
        self.assertIn("#29 @worker-2:", rec_board["compactedOutput"])
        spill_board = rec_board["compactedOutput"].split("spill=")[1].split("]")[0]
        self.assertEqual(Path(spill_board).read_text(encoding="utf-8"), board_raw)

        # 4b. read_board small-fetch passthrough & generous preview regressions
        def _run_board(cid: str, step: int, raw: str, args: dict | None = None) -> dict:
            return process_payload(
                {"conversationId": cid, "stepIdx": step, "toolCall": {"name": "read_board", "args": args or {}}, "output": raw, "exitCode": 0},
                state_dir=self.state_dir,
            )

        with self.subTest("read_board_1msg_4400b_raw_passthrough"):
            one_raw = json.dumps({"messages": [{"seq": 140, "agent": "reviewer", "text": "x" * 4350}], "head": 140})
            self.assertTrue(4096 < len(one_raw) <= 6144)
            rec_one = _run_board("c-tools-140", 140, one_raw, {"seqs": [140]})
            self.assertFalse(rec_one["wasCompacted"])
            self.assertEqual(rec_one["compactedOutput"], one_raw)
            hook_in = json.dumps({"conversationId": "c-tools-140", "stepIdx": 141, "toolCall": {"name": "read_board", "args": {"seqs": [140]}}, "output": one_raw, "exitCode": 0})
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}), patch("sys.stdin", io.StringIO(hook_in)), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                compactor_main()
                self.assertEqual(mock_out.getvalue().strip(), "{}")

        with self.subTest("read_board_2msg_under_6kb_raw_passthrough"):
            two_raw = json.dumps({"messages": [{"seq": 140, "agent": "a", "text": "a" * 2800}, {"seq": 141, "agent": "b", "text": "b" * 2800}], "head": 141})
            self.assertTrue(4096 < len(two_raw) <= 6144)
            rec_two = _run_board("c-tools-2m", 142, two_raw)
            self.assertFalse(rec_two["wasCompacted"])
            self.assertEqual(rec_two["compactedOutput"], two_raw)

        with self.subTest("read_board_under_4kb_multi_msg_raw_passthrough"):
            small_raw = json.dumps({"messages": [{"seq": i, "agent": "w", "text": f"m{i} " + ("k" * 800)} for i in range(1, 5)], "head": 4})
            self.assertTrue(2048 < len(small_raw) <= 4096)
            rec_small = _run_board("c-tools-4k", 143, small_raw)
            self.assertFalse(rec_small["wasCompacted"])
            self.assertEqual(rec_small["compactedOutput"], small_raw)

        with self.subTest("read_board_1msg_over_6kb_generous_preview_compaction"):
            huge_body = ("alpha_segment " * 70) + "MARKER_PAST_1000 " + ("omega_segment " * 450)
            huge_raw = json.dumps({"messages": [{"seq": 142, "agent": "lead", "text": huge_body}], "head": 142})
            self.assertGreater(len(huge_raw), 6144)
            rec_huge = _run_board("c-tools-huge", 144, huge_raw)
            self.assertTrue(rec_huge["wasCompacted"])
            self.assertIn("[AGYIS:BOARD_COMPACT head=142 messages=1 shown=1 omitted=0", rec_huge["compactedOutput"])
            self.assertIn("MARKER_PAST_1000", rec_huge["compactedOutput"])
            msg_line = rec_huge["compactedOutput"].splitlines()[1]
            self.assertTrue(1400 < len(msg_line) <= 1530)
            self.assertEqual(Path(rec_huge["compactedOutput"].split("spill=")[1].split("]")[0]).read_text(encoding="utf-8"), huge_raw)

        with self.subTest("read_board_bulk_over_4kb_tight_compaction"):
            bulk3_raw = json.dumps({"messages": [{"seq": i, "agent": f"w-{i}", "text": f"msg{i} " + ("payload " * 200)} for i in range(1, 4)], "head": 3})
            self.assertTrue(4096 < len(bulk3_raw) <= 6144)
            rec_bulk3 = _run_board("c-tools-bulk3", 145, bulk3_raw)
            self.assertTrue(rec_bulk3["wasCompacted"])
            self.assertIn("[AGYIS:BOARD_COMPACT head=3 messages=3 shown=3 omitted=0", rec_bulk3["compactedOutput"])
            self.assertLessEqual(len(rec_bulk3["compactedOutput"].splitlines()[1]), 160)

        # 5. search_web (URL dedup + overflow count + restorable spill)
        web_obj = {
            "results": [
                {
                    "title": f"Result Title {i}",
                    "url": f"https://docs.example.com/page-{i % 14}",
                    "snippet": f"Comprehensive engineering documentation snippet {i}. " + ("details " * 40),
                }
                for i in range(20)
            ]
        }
        web_raw = json.dumps(web_obj)
        rec_web = process_payload(
            {
                "conversationId": "c-tools",
                "stepIdx": 14,
                "toolCall": {"name": "search_web"},
                "output": web_raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_web["wasCompacted"])
        self.assertIn("[AGYIS:WEB_COMPACT results=20 unique=14 shown=8 omitted=6", rec_web["compactedOutput"])
        spill_web = rec_web["compactedOutput"].split("spill=")[1].split("]")[0]
        self.assertEqual(Path(spill_web).read_text(encoding="utf-8"), web_raw)

    def test_mcp_pruner_cua_driver_lossless(self) -> None:
        cua_snapshot = {
            "window_id": "win-99",
            "app": "Chromium",
            "elements": [
                {
                    "ref": "e101",
                    "role": "button",
                    "name": "Deploy Release",
                    "bounds": {"x": 120, "y": 48, "width": 140, "height": 36},
                    "aria-label": "",
                    "aria-description": None,
                    "aria-hidden": False,
                    "aria-disabled": False,
                    "aria-expanded": True,
                },
                {
                    "role": "generic",
                    "bounds": {"x": 0, "y": 0, "width": 0, "height": 0},
                    "aria-hidden": False,
                    "aria-live": "",
                    "children": [
                        {"role": "none", "bounds": [0, 0, 0, 0], "aria-label": None},
                    ],
                },
            ],
        }
        raw = json.dumps(cua_snapshot, indent=2)
        pruned_str, was_pruned = prune_cua_driver(raw)
        self.assertTrue(was_pruned)
        parsed = json.loads(pruned_str)
        self.assertEqual(len(parsed["elements"]), 1)
        btn = parsed["elements"][0]
        self.assertEqual(btn["ref"], "e101")
        self.assertEqual(btn["role"], "button")
        self.assertEqual(btn["name"], "Deploy Release")
        self.assertEqual(btn["bounds"], {"x": 120, "y": 48, "width": 140, "height": 36})
        self.assertTrue(btn["aria-expanded"])
        self.assertNotIn("aria-hidden", btn)
        self.assertNotIn("aria-description", btn)

        # Direct mcp_cua_driver_* dispatch via process_payload
        rec = process_payload(
            {
                "conversationId": "c-mcp-cua",
                "stepIdx": 1,
                "toolCall": {"name": "mcp_cua_driver_snapshot"},
                "output": raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec["wasCompacted"])
        self.assertEqual(rec["compactionMode"], "mcp_cua-driver")
        self.assertIn("Deploy Release", rec["compactedOutput"])

        # Text accessibility snapshot pruning strips empty aria attrs & zero-box lines
        cua_text = (
            'button [e12] "Save" [10,20,80,30] aria-hidden=false aria-label="" aria-description=null\n'
            "generic [0,0,0,0]\n"
            'textbox [e13] "Title" [10,60,200,30] aria-disabled=false\n'
        )
        pruned_txt, was_txt = prune_cua_driver(cua_text)
        self.assertTrue(was_txt)
        self.assertIn('button [e12] "Save" [10,20,80,30]', pruned_txt)
        self.assertIn('textbox [e13] "Title" [10,60,200,30]', pruned_txt)
        self.assertNotIn("generic [0,0,0,0]", pruned_txt)
        self.assertNotIn("aria-hidden=false", pruned_txt)

    def test_mcp_pruner_chrome_devtools_lossless(self) -> None:
        devtools_payload = {
            "url": "https://app.example.test/dashboard",
            "dom": {
                "tag": "div",
                "selector": "#main-panel",
                "text": "Active Jobs: 4",
                "documentURL": "https://app.example.test/dashboard",
                "computedStyle": {"display": "block", "margin": "0px", "color": "rgb(10, 20, 30)"},
                "style": {"margin": "0px", "padding": "0px", "background": "transparent", "color": "#112233"},
                "matchedCSSRules": [{"rule": f".r{i} {{ color: red }}"} for i in range(40)],
                "childNodeCount": 0,
            },
            "console": [{"level": "error", "message": "UnhandledPromiseRejection: timeout"}],
            "network": [
                {
                    "url": "https://app.example.test/api/jobs",
                    "method": "GET",
                    "status": 503,
                    "statusText": "Service Unavailable",
                    "requestHeaders": {
                        "content-type": "application/json",
                        "sec-ch-ua": '"Chromium";v="130"',
                        "cookie": "session=" + ("x" * 600),
                    },
                }
            ],
        }
        raw = json.dumps(devtools_payload, indent=2)
        pruned_str, was_pruned = prune_chrome_devtools(raw)
        self.assertTrue(was_pruned)
        self.assertLess(len(pruned_str), len(raw) // 2)
        parsed = json.loads(pruned_str)
        self.assertEqual(parsed["dom"]["selector"], "#main-panel")
        self.assertEqual(parsed["dom"]["text"], "Active Jobs: 4")
        self.assertEqual(parsed["dom"]["style"], {"color": "#112233"})
        self.assertNotIn("computedStyle", parsed["dom"])
        self.assertNotIn("matchedCSSRules", parsed["dom"])
        self.assertEqual(parsed["console"][0]["message"], "UnhandledPromiseRejection: timeout")
        self.assertEqual(parsed["network"][0]["status"], 503)
        self.assertNotIn("cookie", parsed["network"][0]["requestHeaders"])

        # Dispatch via call_mcp_tool ServerName="chrome-devtools"
        rec = process_payload(
            {
                "conversationId": "c-mcp-dt",
                "stepIdx": 2,
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {"ServerName": "chrome-devtools", "ToolName": "inspect_page"},
                },
                "output": raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec["wasCompacted"])
        self.assertEqual(rec["compactionMode"], "mcp_chrome-devtools")

        # HTML/text devtools pruning collapses large <style>/<svg> & comments while preserving text
        html_snap = (
            '<div id="status">Deploy OK</div>'
            "<!-- verbose internal template comment -->"
            f"<style>{'.cls { color: red; }\n' * 30}</style>"
            f"<svg>{'<path d="M0 0 L10 10"/>\n' * 30}</svg>"
        )
        pruned_html, was_html = prune_chrome_devtools(html_snap)
        self.assertTrue(was_html)
        self.assertIn('<div id="status">Deploy OK</div>', pruned_html)
        self.assertNotIn("verbose internal template comment", pruned_html)
        self.assertLess(len(pruned_html), len(html_snap) // 2)

    def test_mcp_pruner_google_workspace_lossless(self) -> None:
        gws_payload = {
            "kind": "gmail#message",
            "etag": '"etag-99999999"',
            "id": "msg_abc123",
            "threadId": "thr_xyz789",
            "snippet": "Release v2.2 checklist approved.",
            "payload": {
                "headers": [
                    {"name": "From", "value": "lead@example.org"},
                    {"name": "Subject", "value": "v2.2 Go/No-Go"},
                    {"name": "Received", "value": "by mx.google.com " + ("x" * 300)},
                    {"name": "DKIM-Signature", "value": "v=1; a=rsa-sha256; " + ("y" * 300)},
                    {"name": "X-Google-Smtp-Source", "value": "AGHT+123456"},
                ],
                "body": {"size": 0},
                "parts": [
                    {"mimeType": "text/plain", "text": "All Wave 1 tests passed."},
                ],
            },
            "doc": {
                "documentId": "doc_456",
                "title": "Design Spec",
                "namedStyles": {"styles": [{"padding": "z" * 400}]},
                "body": {
                    "content": [
                        {
                            "paragraph": {
                                "paragraphStyle": {"lineSpacing": 115},
                                "elements": [
                                    {"textRun": {"content": "Architecture overview\n", "textStyle": {"bold": False}}}
                                ],
                            }
                        }
                    ]
                },
            },
            "sheet": {
                "spreadsheetId": "sheet_789",
                "range": "Metrics!A1:B2",
                "defaultFormat": {"backgroundColor": {"red": 1}},
                "values": [["metric", "value"], ["read_share", "31%"]],
            },
        }
        raw = json.dumps(gws_payload, indent=2)
        pruned_str, was_pruned = prune_google_workspace(raw)
        self.assertTrue(was_pruned)
        self.assertLess(len(pruned_str), len(raw) // 2)
        parsed = json.loads(pruned_str)
        self.assertEqual(parsed["id"], "msg_abc123")
        self.assertEqual(parsed["threadId"], "thr_xyz789")
        self.assertNotIn("etag", parsed)
        self.assertNotIn("kind", parsed)
        hdr_names = [h["name"] for h in parsed["payload"]["headers"]]
        self.assertEqual(hdr_names, ["From", "Subject"])
        self.assertEqual(parsed["doc"]["documentId"], "doc_456")
        self.assertNotIn("namedStyles", parsed["doc"])
        self.assertEqual(parsed["sheet"]["spreadsheetId"], "sheet_789")
        self.assertEqual(parsed["sheet"]["values"], [["metric", "value"], ["read_share", "31%"]])
        self.assertNotIn("defaultFormat", parsed["sheet"])

        # Direct mcp_google_workspace_* dispatch via process_payload
        rec = process_payload(
            {
                "conversationId": "c-mcp-gws",
                "stepIdx": 3,
                "toolCall": {"name": "mcp_google_workspace_gmail_get_message"},
                "output": raw,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec["wasCompacted"])
        self.assertEqual(rec["compactionMode"], "mcp_google_workspace")

        # Error payload on google_workspace stays strictly verbatim
        rec_err = process_payload(
            {
                "conversationId": "c-mcp-gws-err",
                "stepIdx": 4,
                "toolCall": {"name": "mcp_google_workspace_gmail_get_message"},
                "output": raw,
                "error": "401 Unauthorized",
            },
            state_dir=self.state_dir,
        )
        self.assertFalse(rec_err["wasCompacted"])
        self.assertEqual(rec_err["compactedOutput"], raw)


def _safety_pair(idx_base: int, retries_rem: int) -> list[dict]:
    return [
        {
            "step_index": idx_base,
            "type": "PLANNER_RESPONSE",
            "status": "ERROR",
            "error": "Model output blocked by content safety filters.",
        },
        {
            "step_index": idx_base + 1,
            "type": "ERROR_MESSAGE",
            "content": f"Model output blocked by content safety filters. Retries remaining: {retries_rem}",
        },
    ]


class TestCompactorV21Fixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_bug1_re_cli_8kb_budget_and_rule_bar_stripping(self) -> None:
        # 6KB RE disasm output must stay completely uncompacted (<= 8192)
        disasm_6k = "0x140001000: mov rax, rbx\n" * 240
        self.assertGreater(len(disasm_6k), 2048)
        self.assertLessEqual(len(disasm_6k), RE_CLI_MAX_OUTPUT_CHARS)

        for cmd in (
            "agyis re disasm target.exe 0x140001000",
            "psl re xrefs 0x140001000",
            "python3 -m harness.cli re scan target.exe",
            "harness re read 0x140001000",
        ):
            rec = process_payload(
                {
                    "conversationId": "c-re-8k",
                    "stepIdx": 1,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                    "output": disasm_6k,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
            self.assertFalse(rec["wasCompacted"], f"Expected verbatim <=8KB for: {cmd}")
            self.assertEqual(rec["compactedOutput"], disasm_6k)

        # >8KB RE disasm compacts with 3000/3000 head/tail budget
        big_disasm = ("H" * 3100) + "\n" + ("M" * 5000) + "\n" + ("T" * 3100)
        rec_big = process_payload(
            {
                "conversationId": "c-re-big",
                "stepIdx": 2,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis re disasm foo 0x1000"}},
                "output": big_disasm,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_big["wasCompacted"])
        self.assertIn("[... AGYIS Compactor:", rec_big["compactedOutput"])
        self.assertTrue(rec_big["compactedOutput"].startswith("H" * 3000))
        self.assertTrue(rec_big["compactedOutput"].endswith("T" * 3000))

        # agyis re find strips standalone horizontal rule-bar lines when not an error
        rule_bar = "━" * 40
        dash_bar = "─" * 20
        find_out = "\n".join([rule_bar, "hit 1: alpha", dash_bar, "hit 2: beta", rule_bar])
        rec_find = process_payload(
            {
                "conversationId": "c-re-find",
                "stepIdx": 3,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis re find alpha"}},
                "output": find_out,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertNotIn(rule_bar, rec_find["compactedOutput"])
        self.assertNotIn(dash_bar, rec_find["compactedOutput"])
        self.assertIn("hit 1: alpha", rec_find["compactedOutput"])
        self.assertIn("hit 2: beta", rec_find["compactedOutput"])

        # Error output from agyis re find preserves rule bars verbatim
        rec_find_err = process_payload(
            {
                "conversationId": "c-re-find-err",
                "stepIdx": 4,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis re find alpha"}},
                "output": find_out,
                "exitCode": 1,
            },
            state_dir=self.state_dir,
        )
        self.assertIn(rule_bar, rec_find_err["compactedOutput"])
        self.assertEqual(rec_find_err["compactedOutput"], find_out)

    def test_bug2_json_error_after_headers_and_ok_false(self) -> None:
        wrapped_output = (
            "Created At: 2026-12-20T15:00:00Z\n"
            "Completed At: 2026-12-20T15:00:01Z\n"
            "Duration: 1.0s\n"
            "A pre-tool hook changed the arguments of this tool call before it ran\n"
            '{"ok": false, "message": "not found", "padding": "' + ("x" * 3000) + '"}'
        )
        _, exit_code, is_error = extract_output_and_status(
            {"toolCall": {"name": "call_mcp_tool"}, "output": wrapped_output},
            tool_name="call_mcp_tool",
        )
        self.assertTrue(is_error)
        self.assertEqual(exit_code, 1)

        content_wrapped = (
            "Encountered error in step execution: "
            '{"ok": false, "error": "boom"}'
        )
        _, exit_code2, is_error2 = extract_output_and_status(
            {"toolCall": {"name": "read_file"}, "content": content_wrapped},
            tool_name="read_file",
        )
        self.assertTrue(is_error2)
        self.assertEqual(exit_code2, 1)

    def test_bug3_step_or_tool_error_across_all_tools(self) -> None:
        big_pad = "Z" * 4000
        for tool_name, prefix in (
            ("read_file", "Encountered error in step execution: file missing\n"),
            ("call_mcp_tool", "Encountered error in tool execution: rpc timeout\n"),
            ("mcp_rea_read_bytes", "Encountered error in step execution: bad va\n"),
            ("grep_search", "Encountered error in tool execution: invalid regex\n"),
        ):
            rec = process_payload(
                {
                    "conversationId": f"c-err-{tool_name}",
                    "stepIdx": 1,
                    "toolCall": {"name": tool_name},
                    "output": prefix + big_pad,
                },
                state_dir=self.state_dir,
            )
            self.assertTrue(rec["isError"], tool_name)
            self.assertEqual(rec["exitCode"], 1, tool_name)
            self.assertFalse(rec["wasCompacted"], tool_name)

    def test_bug4_mcp_content_list_unpacking(self) -> None:
        payload_top = {
            "toolCall": {"name": "mcp_rea_probe"},
            "content": [
                {"type": "text", "text": "line-one"},
                {"type": "text", "text": "line-two"},
            ],
        }
        raw_top, _, is_err_top = extract_output_and_status(payload_top, tool_name="mcp_rea_probe")
        self.assertFalse(is_err_top)
        self.assertEqual(raw_top, "line-one\nline-two")
        self.assertNotIn("'type': 'text'", raw_top)

        payload_nested = {
            "toolCall": {"name": "call_mcp_tool"},
            "toolResult": {
                "content": [
                    {"type": "text", "text": "alpha"},
                    {"type": "image", "data": "ignored"},
                    {"type": "text", "text": "beta"},
                ]
            },
        }
        raw_nested, _, is_err_nested = extract_output_and_status(payload_nested, tool_name="call_mcp_tool")
        self.assertFalse(is_err_nested)
        self.assertEqual(raw_nested, "alpha\nbeta")

    def test_bug5_transcript_prefers_full_and_honors_error_status(self) -> None:
        t_compact = self.state_dir / "transcript.jsonl"
        t_full = self.state_dir / "transcript_full.jsonl"
        t_compact.write_text(
            json.dumps({"step_index": 5, "status": "DONE", "content": "truncated snippet"}) + "\n",
            encoding="utf-8",
        )
        full_body = "FULL_ERROR_TRACE_" + ("E" * 3500)
        t_full.write_text(
            json.dumps({
                "step_index": 5,
                "status": "ERROR",
                "error": "tool crashed",
                "content": full_body,
            }) + "\n",
            encoding="utf-8",
        )

        rec = process_payload(
            {
                "conversationId": "c-transcript-full",
                "stepIdx": 5,
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}},
                "transcriptPath": str(t_compact),
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(rec["originalChars"], len(full_body))
        self.assertTrue(rec["isError"])
        self.assertEqual(rec["exitCode"], 1)
        self.assertFalse(rec["wasCompacted"])

    def test_mcp_never_hits_raw_2kb_slicer_and_routes_lazily(self) -> None:
        big_mcp_out = "M" * 5000

        # 1. Fail-open when mcp_pruner is absent (ImportError)
        with patch.dict(sys.modules, {"harness.hooks.mcp_pruner": None}):
            rec_missing = process_payload(
                {
                    "conversationId": "c-mcp-missing",
                    "stepIdx": 1,
                    "toolCall": {"name": "mcp_rea_disasm"},
                    "output": big_mcp_out,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
            self.assertFalse(rec_missing["wasCompacted"])
            self.assertEqual(rec_missing["compactedOutput"], big_mcp_out)
            self.assertNotIn("[... AGYIS Compactor:", rec_missing["compactedOutput"])

        # 2. Lazily invokes prune_mcp_payload when present
        calls: list[dict] = []
        fake_mod = types.ModuleType("harness.hooks.mcp_pruner")

        def _fake_prune(payload, *, raw_output, exit_code=0, is_error=False, state_dir=None):
            calls.append({"raw_output": raw_output, "exit_code": exit_code, "is_error": is_error})
            return {
                "output": "[pruned-mcp]",
                "was_pruned": True,
                "orig_chars": len(raw_output),
                "pruned_chars": len("[pruned-mcp]"),
                "saved_chars": len(raw_output) - len("[pruned-mcp]"),
                "spill_avoided": False,
            }

        fake_mod.prune_mcp_payload = _fake_prune
        with patch.dict(sys.modules, {"harness.hooks.mcp_pruner": fake_mod}):
            rec_pruned = process_payload(
                {
                    "conversationId": "c-mcp-pruned",
                    "stepIdx": 2,
                    "toolCall": {"name": "call_mcp_tool"},
                    "output": big_mcp_out,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
        self.assertEqual(len(calls), 1)
        self.assertTrue(rec_pruned["wasCompacted"])
        self.assertEqual(rec_pruned["compactedOutput"], "[pruned-mcp]")

    def test_one_strike_safety_retry_breaker_dedup_and_escalation(self) -> None:
        brain = self.state_dir / "brain_s1"
        logs = brain / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        tp = logs / "transcript.jsonl"
        cid = "cid-safety-1strike"

        # Streak 1 -> fires immediately with singular message
        steps = [{"type": "USER_INPUT", "content": "check"}, *_safety_pair(1, 4)]
        tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

        out1 = evaluate_safety_retry_advisory(conv_id=cid, brain_path=brain, state_dir=self.state_dir)
        self.assertEqual(len(out1), 1)
        msg1 = out1[0]["systemMessage"]["systemMessage"]
        self.assertTrue(msg1.startswith("[AGYIS:SAFETY "))
        self.assertIn("streak=1", msg1)
        self.assertIn("retries_remaining=4", msg1)

        # Repeated check at same step/streak -> deduplicated
        out1_dup = evaluate_safety_retry_advisory(conv_id=cid, brain_path=brain, state_dir=self.state_dir)
        self.assertEqual(out1_dup, [])

        # Escalation to streak 2 -> fires again with incremented streak
        steps.extend(_safety_pair(3, 3))
        tp.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

        out2 = evaluate_safety_retry_advisory(conv_id=cid, brain_path=brain, state_dir=self.state_dir)
        self.assertEqual(len(out2), 1)
        msg2 = out2[0]["systemMessage"]["systemMessage"]
        self.assertTrue(msg2.startswith("[AGYIS:SAFETY "))
        self.assertIn("streak=2", msg2)
        self.assertIn("retries_remaining=3", msg2)

    def test_spilled_mcp_file_emits_overwrite_result_end_to_end(self) -> None:
        from harness.hooks.composite_dispatch import run_post_tool_use

        # Build a >17 KiB REA binary_session JSON envelope on disk inside an allowed spill root
        steps_dir = self.state_dir / ".system_generated" / "steps" / "42"
        steps_dir.mkdir(parents=True)
        spill_file = steps_dir / "output.txt"
        big_session = {
            "evidence_id": "ev_0123456789abcdef",
            "analysis_profile": {"name": "default"},
            "provider": {"name": "ghidra", "version": "11.3"},
            "predicate_type": "rea.binary_session",
            "authority": "ghidra",
            "confidence": "observed",
            "environment": {"os": "linux"},
            "limitations": ["This session uses Ghidra 11.3"],
            "normalized_result": {
                "open": True,
                "path": "/tmp/app_target.exe",
                "format": "pe",
                "arch": "x86_64",
                "provider": {"name": "ghidra", "version": "11.3"},
                "investigation": {"evidence_records": 14, "unknown_heads": 0, "persistence": "memory"},
                "activity": "idle",
                "cleanup_pending": False,
                "tool_availability": [{"name": f"tool_{i}", "desc": "x" * 200} for i in range(80)],
            },
        }
        spill_text = json.dumps(big_session)
        self.assertGreater(len(spill_text), 17_000)
        spill_file.write_text(spill_text, encoding="utf-8")

        stub_output = f"The output was large and was saved to: {spill_file.as_uri()}"
        self.assertLess(len(stub_output), 200)

        payload = {
            "conversationId": "c-spill-e2e",
            "stepIdx": 42,
            "artifactDirectoryPath": str(self.state_dir),
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "rea", "ToolName": "binary_session"},
            },
            "output": stub_output,
            "exitCode": 0,
        }

        rec = process_payload(payload, state_dir=self.state_dir)
        self.assertTrue(rec["wasCompacted"])
        self.assertEqual(rec["originalChars"], len(spill_text))
        self.assertGreater(rec["savedChars"], 15_000)
        self.assertIn("[rea:binary_session", rec["compactedOutput"])

        # Verify composite_dispatch.run_post_tool_use emits overwriteResult even though
        # len(compacted) > len(short_stub_output)
        with patch.dict("os.environ", {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            res = run_post_tool_use(json.dumps(payload))
        self.assertIn("overwriteResult", res)
        self.assertIn("[rea:binary_session", res["overwriteResult"])
        self.assertLess(len(res["overwriteResult"]), 1_000)

    def test_fleet_readonly_commands_use_8kb_budget_and_mutating_stay_2kb(self) -> None:
        # Realistic ~4.5 KB single-message fleet read JSON payload
        payload_body = json.dumps(
            {
                "fleet_id": "fleet_c4d8328a9c",
                "messages": [
                    {
                        "seq": 344,
                        "sender": "reviewer-1",
                        "role": "reviewer",
                        "verdict": "PASS",
                        "body": "Verified diff and hermetic suite. " * 125,
                    }
                ],
            },
            indent=2,
        )
        self.assertGreater(len(payload_body), 4000)
        self.assertLess(len(payload_body), 5500)
        self.assertLessEqual(len(payload_body), RE_CLI_MAX_OUTPUT_CHARS)

        # Read-only fleet commands (including pre-tool hook prefixes and python -m invocation)
        # must pass through uncompacted at the 8 KiB budget.
        for cmd in (
            "agyis fleet read --fleet fleet_c4d8328a9c --seqs 344 --json",
            'export PATH="/usr/bin:$PATH"; agyis fleet read --fleet fleet_c4d8328a9c --seqs 344 --json',
            "export PAGER=cat; ./agyis fleet read --fleet fleet_c4d8328a9c --seqs 344 --json",
            "python3 -m harness.cli fleet read --fleet fleet_c4d8328a9c --seqs 344 --json",
            "agyis fleet board-status --fleet fleet_c4d8328a9c --json",
            "agyis fleet status --json",
        ):
            rec = process_payload(
                {
                    "conversationId": "c-fleet-ro",
                    "stepIdx": 10,
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                    "output": payload_body,
                    "exitCode": 0,
                },
                state_dir=self.state_dir,
            )
            self.assertFalse(rec["wasCompacted"], f"Expected uncompacted output for: {cmd}")
            self.assertNotIn("[... AGYIS Compactor:", rec["compactedOutput"], cmd)
            self.assertEqual(rec["compactedOutput"], payload_body, cmd)

        # Oversized ~14 KB fleet read dump must still compact cleanly using the 8 KiB (3000/3000) budget.
        big_fleet = ("H" * 3100) + "\n" + ("M" * 8000) + "\n" + ("T" * 3100)
        self.assertGreater(len(big_fleet), 14_000)
        rec_big = process_payload(
            {
                "conversationId": "c-fleet-big",
                "stepIdx": 11,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agyis fleet read --fleet fleet_c4d8328a9c --json"},
                },
                "output": big_fleet,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_big["wasCompacted"])
        self.assertIn("[... AGYIS Compactor:", rec_big["compactedOutput"])
        self.assertTrue(rec_big["compactedOutput"].startswith("H" * 3000))
        self.assertTrue(rec_big["compactedOutput"].endswith("T" * 3000))

        # Mutating fleet commands must NOT be exempted and must remain capped at 2,048 chars.
        rec_post = process_payload(
            {
                "conversationId": "c-fleet-post",
                "stepIdx": 12,
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agyis fleet post --fleet fleet_c4d8328a9c --text 'status update'"},
                },
                "output": payload_body,
                "exitCode": 0,
            },
            state_dir=self.state_dir,
        )
        self.assertTrue(rec_post["wasCompacted"])
        self.assertIn("[... AGYIS Compactor:", rec_post["compactedOutput"])
        self.assertLess(len(rec_post["compactedOutput"]), 2048)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.hooks.output_compactor_hook import (
    DIFF_MAX_OUTPUT_CHARS,
    MAX_OUTPUT_CHARS,
    READ_FILE_MAX_OUTPUT_CHARS,
    compact_output,
    extract_output_and_status,
    main as compactor_main,
    process_payload,
)

class TestCompactorBrandingUnifiedAgyis(unittest.TestCase):
    """Unified [AGYIS] compactor banner and warning prefix contracts."""

    def test_compactor_banners_and_warning(self) -> None:
        long_text = "\n".join(
            [f"line {i}" for i in range(120)] + ["fatal: test failure detected"] + [f"tail {i}" for i in range(120)]
        )
        compacted_diag = compact_output(long_text, max_chars=400)
        self.assertIn("[... AGYIS Compactor:", compacted_diag)
        self.assertNotIn("PSL Compactor", compacted_diag)

        plain_long = "\n".join(f"plain line {i}" for i in range(250))
        compacted_plain = compact_output(plain_long, max_chars=400)
        self.assertIn("[... AGYIS Compactor:", compacted_plain)

        with tempfile.TemporaryDirectory() as tmp:
            bad_transcript = Path(tmp) / "transcript.jsonl"
            bad_transcript.write_text("{corrupt json\n", encoding="utf-8")
            err = io.StringIO()
            with patch("sys.stderr", err):
                extract_output_and_status({"transcriptPath": str(bad_transcript), "stepIdx": 1})
            self.assertIn("[AGYIS COMPACTOR] Warning:", err.getvalue())



class TestCompactorLineSnappingAndDiffVariants(unittest.TestCase):
    """Compactor line snapping, diff threshold, and static error filtering."""

    def test_compactor_snaps_lines_raises_diff_threshold_and_skips_static_errors(self) -> None:
        # 1. Line-boundary snapping: '- \'!e2e/**\'' must never be cut mid-line
        lines = [f"item_{i:03d}: " + ("a" * 35) for i in range(12)]
        lines.append("- '!e2e/**'")
        lines.extend(f"tail_{i:03d}: " + ("b" * 35) for i in range(40))
        text = "\n".join(lines)
        self.assertGreater(len(text), MAX_OUTPUT_CHARS)
        compacted = compact_output(text, exit_code=0)
        head_section = compacted.split("\n\n[... AGYIS Compactor:")[0]
        tail_section = compacted.split("characters truncated ...]\n\n")[-1]
        for line in head_section.splitlines() + tail_section.splitlines():
            self.assertIn(line, lines, f"Sliced line detected: {line!r}")

        # 2. Unified diff threshold: 4KB diff is preserved verbatim; >8KB diff compacts cleanly
        diff_body = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,5 +1,5 @@\n"
        diff_4k = diff_body + ("+    value = 12345\n" * 240)
        self.assertGreater(len(diff_4k), MAX_OUTPUT_CHARS)
        self.assertLess(len(diff_4k), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(diff_4k, exit_code=0), diff_4k)

        diff_10k = (
            diff_body
            + ("+    x = 1\n" * 300)
            + "+    raise ValueError('static diff error')\n"
            + "-    logger.error('static failed line')\n"
            + "- '!e2e/**' # failed\n"
            + "## Error Handling\n"
            + "> Note: failure mode\n"
            + 'error_msg: "failed to parse"\n'
            + 'echo "::error::Version mismatch"\n'
            + ("+    y = 2\n" * 600)
        )
        self.assertGreater(len(diff_10k), DIFF_MAX_OUTPUT_CHARS)
        comp_diff = compact_output(diff_10k, exit_code=0)
        self.assertLess(len(comp_diff), len(diff_10k))
        self.assertNotIn("diagnostic lines preserved", comp_diff)
        self.assertNotIn("static diff error", comp_diff)
        self.assertNotIn("Version mismatch", comp_diff)

        # Real runtime error in non-static CLI output is still preserved
        cli_log = (
            ("header line\n" * 80)
            + "ERROR: real runtime failure detected\n"
            + "- '!e2e/**' # failed bullet\n"
            + ("footer line\n" * 160)
        )
        comp_cli = compact_output(cli_log, exit_code=0)
        self.assertIn("ERROR: real runtime failure detected", comp_cli)
        self.assertNotIn("- '!e2e/**' # failed bullet", comp_cli)


    def test_unified_diff_detection_single_marker_variants(self) -> None:
        # Headerless unified diff with ---/+++ and @@ hunk (no 'diff --git') -> 8KB threshold
        headerless_diff = (
            "--- a/src/foo.ts\n+++ b/src/foo.ts\n@@ -1,2 +1,2 @@\n"
            + ("+export const item = 42;\n" * 150)
        )
        self.assertGreater(len(headerless_diff), 3000)
        self.assertLess(len(headerless_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(headerless_diff, exit_code=0), headerless_diff)

        # Pair-only diff header (---/+++ without @@ or 'diff --git') -> 8KB threshold
        pair_only_diff = (
            "--- a/src/bar.ts\n+++ b/src/bar.ts\n"
            + ("+export const pairOnly = true;\n" * 120)
        )
        self.assertGreater(len(pair_only_diff), 3000)
        self.assertLess(len(pair_only_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(pair_only_diff, exit_code=0), pair_only_diff)

        # Binary git diff with 'diff --git' only (no ---/+++ pair) -> 8KB threshold
        binary_diff = (
            "diff --git a/bin.dat b/bin.dat\nGIT binary patch\nliteral 2048\n"
            + ("zcmV+b0{{R300000\n" * 200)
        )
        self.assertGreater(len(binary_diff), 3000)
        self.assertLess(len(binary_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(binary_diff, exit_code=0), binary_diff)

        # Normal non-diff 3,500-char stdout still compacts at MAX_OUTPUT_CHARS (2048)
        plain_stdout = ("plain log line: status ok\n" * 140)[:3500]
        self.assertGreater(len(plain_stdout), MAX_OUTPUT_CHARS)
        compacted_plain = compact_output(plain_stdout, exit_code=0)
        self.assertLess(len(compacted_plain), len(plain_stdout))
        self.assertIn("[... AGYIS Compactor:", compacted_plain)



class TestOutputCompactorThresholdsAndOverwrite(unittest.TestCase):
    """Output compactor overwriteResult and read_file threshold contracts."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_output_compactor_thresholds_and_overwrite(self) -> None:
        self.assertEqual(READ_FILE_MAX_OUTPUT_CHARS, 32768)

        # >2KB run_command success -> overwriteResult emitted
        run_payload = {
            "conversationId": "comp-run",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "cat big.txt"}},
            "output": "A" * 5000,
            "exitCode": 0,
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(run_payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                compactor_main()
                res = json.loads(out.getvalue().strip())
                self.assertIn("overwriteResult", res)
                self.assertLess(len(res["overwriteResult"]), 5000)

        # run_command failure -> {} emitted verbatim
        err_payload = {
            "conversationId": "comp-err",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "false"}},
            "output": "Error: " + ("E" * 5000),
            "exitCode": 1,
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(err_payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                compactor_main()
                self.assertEqual(out.getvalue().strip(), "{}")

        # read_file <=32KB -> {} emitted verbatim
        rf_small_payload = {
            "conversationId": "comp-rf-small",
            "toolCall": {"name": "read_file", "args": {"Path": "/foo.txt"}},
            "output": "F" * 20000,
            "exitCode": 0,
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(rf_small_payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                compactor_main()
                self.assertEqual(out.getvalue().strip(), "{}")

        # read_file >32KB -> overwriteResult emitted
        rf_big_payload = {
            "conversationId": "comp-rf-big",
            "toolCall": {"name": "read_file", "args": {"Path": "/large.txt"}},
            "output": "F" * 40000,
            "exitCode": 0,
        }
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}):
            with patch("sys.stdin", io.StringIO(json.dumps(rf_big_payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                compactor_main()
                res = json.loads(out.getvalue().strip())
                self.assertIn("overwriteResult", res)
                self.assertLess(len(res["overwriteResult"]), 40000)



class TestCompactorReadonlyAgyisAndHeadings(unittest.TestCase):
    """Read-only agyis 8192 threshold and heading/verdict preservation."""

    def test_compactor_8192_readonly_agyis_and_preserves_headings_verdicts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            body_4k = "line\n" * 800  # ~4000 chars (>2048, <8192)
            for cmd in (
                "agyis status",
                "agyis doctor",
                "agyis audit aff --tests",
                "agyis rules --lint",
                "agyis crosstalk list",
                "agyis ext list",
                'agyis doctor --json && echo "use --heal"',
            ):
                rec = process_payload(
                    {
                        "conversationId": "root-or-child",
                        "isSubagent": True,
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                        "output": body_4k,
                        "exitCode": 0,
                    },
                    state_dir=sd,
                )
                self.assertFalse(rec["wasCompacted"], f"Expected unmodified <=8192 for {cmd}")

            large = (
                "intro\n" * 120
                + "## Findings Summary\n"
                + "filler detail line\n" * 450
                + "Verdict: PASS (42/42 checks)\n"
                + "tail\n" * 120
            )
            compacted = compact_output(large, exit_code=0, max_chars=2048)
            self.assertIn("## Findings Summary", compacted)
            self.assertIn("Verdict: PASS (42/42 checks)", compacted)



class TestOutputCompactorCommandOnlyErrorRegex(unittest.TestCase):
    """Command-only error regex gate for output compactor."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_output_compactor_command_only_error_regex_gate(self) -> None:
        huge_log = ("line ok\n" * 5500) + "Command failed with exit code: 2"
        state_dir = self.root / "compactor"
        read_res = process_payload(
            {"toolCall": {"name": "read_file", "args": {"AbsolutePath": "/tmp/x.log"}}, "output": huge_log},
            state_dir=state_dir,
        )
        self.assertTrue(read_res["wasCompacted"])
        self.assertFalse(read_res["isError"])
        self.assertEqual(read_res["exitCode"], 0)

        cmd_res = process_payload(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}}, "output": huge_log},
            state_dir=state_dir,
        )
        self.assertFalse(cmd_res["wasCompacted"])
        self.assertTrue(cmd_res["isError"])
        self.assertEqual(cmd_res["exitCode"], 2)


if __name__ == "__main__":
    unittest.main()
