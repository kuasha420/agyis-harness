#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic integration tests for v2.2 output_compactor_hook & mcp_compactor."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks.mcp_compactor import (
    prune_chrome_devtools,
    prune_cua_driver,
    prune_google_workspace,
)
from harness.hooks.output_compactor_hook import main as compactor_main, process_payload
from harness.policy.models import ReadCompactorPolicy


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


if __name__ == "__main__":
    unittest.main()
