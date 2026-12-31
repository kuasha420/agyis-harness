#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Wave 2.2 output_compactor_hook.py fixes and 1-strike safety breaker."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from harness.hooks.compaction_advisory import evaluate_safety_retry_advisory
from harness.hooks.output_compactor_hook import (
    RE_CLI_MAX_OUTPUT_CHARS,
    extract_output_and_status,
    process_payload,
)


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


if __name__ == "__main__":
    unittest.main()
