# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Issue #152 safety classifier, telemetry, liveness, hooks, and skills."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pytest

pytestmark = pytest.mark.unit

from harness.commands.subagents import cmd_subagents
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.subagents.context import estimate_subagent_context
from harness.subagents.liveness import probe_subagent_liveness
from harness.subagents.prompt_templates import ROLE_PLAYBOOKS
from harness.trajectory.safety_classifier import (
    classify_transcript_errors,
    inspect_safety_retry_tail,
)
from harness.trajectory.sqlite_step_parser import is_sdk_injection_text
from pipeline.analyze_live_session import analyze_transcript, print_report
from pipeline.classify_failures import generate_markdown_report, run_classification_audit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _safety_pair(idx_base: int, retries_rem: int, *, output_tokens: int = 0, thought_tokens: int = 0, content: str = "", thinking: str = "") -> list[dict]:
    return [
        {
            "step_index": idx_base,
            "type": "PLANNER_RESPONSE",
            "status": "ERROR",
            "error": "Model output blocked by content safety filters.",
            "output_tokens": output_tokens,
            "thought_tokens": thought_tokens,
            "content": content,
            "thinking": thinking,
        },
        {
            "step_index": idx_base + 1,
            "type": "ERROR_MESSAGE",
            "content": f"Model output blocked by content safety filters. Retries remaining: {retries_rem}",
        },
    ]


class TestSafetyClassifier(unittest.TestCase):
    def test_paired_dedup_recovered_vs_exhausted_episodes(self) -> None:
        steps: list[dict] = [{"type": "USER_INPUT", "content": "Analyze binary"}]
        # Episode 1: streak of 4, then recovers via DONE
        for i, rem in enumerate((4, 3, 2, 1)):
            steps.extend(_safety_pair(1 + i * 2, rem, output_tokens=100, thought_tokens=0))
        steps.append({"type": "PLANNER_RESPONSE", "status": "DONE", "content": "Recovered cleanly."})
        # Episode 2: streak of 5 hitting Retries remaining: 0 + another failed attempt -> exhausted
        for i, rem in enumerate((4, 3, 2, 1, 0)):
            steps.extend(_safety_pair(10 + i * 2, rem, output_tokens=200, thought_tokens=50, content="partial"))
        steps.append({"step_index": 20, "type": "ERROR_MESSAGE", "content": "Model output blocked by content safety filters."})

        res = classify_transcript_errors(steps)
        self.assertEqual(res.safety_filter_blocks, 10)  # 4 + 5 + 1 unpaired
        self.assertEqual(res.safety_filter_episodes, 2)
        self.assertEqual(res.safety_max_consecutive_streak, 6)
        self.assertEqual(res.safety_trailing_streak, 6)
        self.assertEqual(res.safety_retries_remaining, 0)
        self.assertEqual(res.safety_retries_exhausted_episodes, 1)

    def test_discarded_tokens_no_double_counting(self) -> None:
        steps = [
            # Case 1: both positive, non-empty content -> sum
            {"type": "PLANNER_RESPONSE", "status": "ERROR", "error": "blocked by content safety filters", "output_tokens": 120, "thought_tokens": 80, "content": "abc"},
            # Case 2: empty content, both positive -> max
            {"type": "PLANNER_RESPONSE", "status": "ERROR", "error": "blocked by content safety filters", "output_tokens": 300, "thought_tokens": 250, "content": ""},
            # Case 3: absent/0 -> estimate_tokens fallback
            {"type": "PLANNER_RESPONSE", "status": "ERROR", "error": "blocked by content safety filters", "thinking": "x" * 40, "content": "y" * 20},
        ]
        res = classify_transcript_errors(steps)
        self.assertEqual(res.safety_filter_blocks, 3)
        self.assertEqual(res.safety_discarded_output_tokens, (120 + 80) + 300 + (10 + 5))
        self.assertEqual(res.safety_discarded_thinking_tokens, 80 + 250 + 10)

    def test_strict_separation_and_false_positive_guards(self) -> None:
        steps = [
            {"type": "USER_INPUT", "content": "Why did we get HTTP 429 or content safety filters earlier?"},
            {"type": "PLANNER_RESPONSE", "status": "DONE", "content": "Prose mentioning RESOURCE_EXHAUSTED, 429, and content safety filters."},
            {"type": "GENERIC", "content": "A pre-tool hook changed the arguments of this tool call before it ran"},
            {"type": "ERROR_MESSAGE", "content": "tool call denied by pre-tool hook: forbidden path"},
            {"type": "ERROR_MESSAGE", "content": "RESOURCE_EXHAUSTED: HTTP 429 quota exceeded"},
            {"type": "ERROR_MESSAGE", "content": "Output token limit exceeded. Retries remaining: 3"},
            {"type": "ERROR_MESSAGE", "content": "The stream was interrupted."},
            {"type": "SYSTEM_MESSAGE", "source": "system_sdk", "content": "[AGYIS SAFETY RETRY WARNING: 2 consecutive retries]"},
        ]
        res = classify_transcript_errors(steps)
        self.assertEqual(res.safety_filter_blocks, 0)
        self.assertEqual(res.quota_429_errors, 1)
        self.assertEqual(res.pre_tool_hook_denials, 1)
        self.assertEqual(res.other_model_errors, 2)


class TestTailLivenessHookAndPipelines(unittest.TestCase):
    def test_tail_liveness_context_and_hook_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            ws.mkdir(parents=True)
            root_cid = "root-1111"
            sub_cid = "sub-2222"
            (brain / root_cid / ".system_generated" / "logs").mkdir(parents=True)
            sub_logs = brain / sub_cid / ".system_generated" / "logs"
            sub_logs.mkdir(parents=True)

            (brain / root_cid / ".system_generated" / "logs" / "transcript.jsonl").write_text(
                json.dumps({"type": "USER_INPUT", "conversation_id": root_cid, "content": "Investigate"}) + "\n",
                encoding="utf-8",
            )
            sub_tp = sub_logs / "transcript.jsonl"
            sub_steps = [
                {"type": "USER_INPUT", "conversation_id": sub_cid, "parent_conversation_id": root_cid, "role": "investigator", "content": "[AGYIS-ROLE: investigator]"},
                *_safety_pair(1, 4),
                *_safety_pair(3, 3),
            ]
            sub_tp.write_text("\n".join(json.dumps(s) for s in sub_steps) + "\n", encoding="utf-8")

            tail_info = inspect_safety_retry_tail(sub_tp)
            self.assertTrue(tail_info["safety_warning"])
            self.assertEqual(tail_info["safety_retry_streak"], 2)
            self.assertEqual(tail_info["safety_retries_remaining"], 3)

            statuses = probe_subagent_liveness(workspace_dir=ws, brain_dir=brain, conv_id=root_cid)
            self.assertEqual(len(statuses), 1)
            self.assertTrue(statuses[0].safety_warning)
            self.assertEqual(statuses[0].safety_retry_streak, 2)
            self.assertEqual(statuses[0].safety_retries_remaining, 3)

            ctx = estimate_subagent_context(sub_tp)
            self.assertTrue(ctx.safety_warning)
            self.assertEqual(ctx.safety_retry_streak, 2)

            buf = io.StringIO()
            with redirect_stdout(buf):
                cmd_subagents(argparse.Namespace(liveness=True, json=False, workspace=ws, brain_dir=brain, session=root_cid, all=False, stale_threshold=300, dead_threshold=1800))
            self.assertIn("SAFETY RETRY WARNING", buf.getvalue())

            # PreInvocation hook emits compact [AGYIS:SAFETY ...] once, then dedupes
            payload = {"conversation_id": sub_cid, "artifactDirectoryPath": str(brain / sub_cid), "workspace_path": str(ws), "step_count": 5}
            out1 = evaluate_pre_invocation(payload, workspace_dir=ws)
            msgs1 = [s["systemMessage"]["systemMessage"] for s in out1["injectSteps"]]
            self.assertTrue(any("[AGYIS:SAFETY " in m for m in msgs1))
            out2 = evaluate_pre_invocation(payload, workspace_dir=ws)
            msgs2 = [s["systemMessage"]["systemMessage"] for s in out2["injectSteps"]]
            self.assertFalse(any("[AGYIS:SAFETY " in m for m in msgs2))
            self.assertTrue(is_sdk_injection_text("[AGYIS SAFETY RETRY WARNING: 2 consecutive]"))

    def test_analyze_live_session_and_classify_failures(self) -> None:
        steps = [
            {"type": "USER_INPUT", "content": "hi"},
            *_safety_pair(1, 4),
            {"type": "ERROR_MESSAGE", "content": "RESOURCE_EXHAUSTED: 429"},
        ]
        summary = analyze_transcript(steps)
        self.assertEqual(summary["error_classification"]["safety_filter_blocks"], 1)
        self.assertEqual(summary["error_classification"]["quota_429_errors"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            db_path = tpath / "telemetry.db"
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE sessions (session_id TEXT PRIMARY KEY, total_steps INTEGER, tool_call_count INTEGER, tool_error_count INTEGER, intervention_count INTEGER, model TEXT, workspace_path TEXT);
                CREATE TABLE steps (id INTEGER PRIMARY KEY, session_id TEXT, step_index INTEGER, step_type TEXT, status TEXT, content_snippet TEXT, tool_count INTEGER);
                CREATE TABLE tool_calls (id INTEGER PRIMARY KEY, session_id TEXT, tool_name TEXT, command_line TEXT, status TEXT, exit_code INTEGER, error_snippet TEXT, is_loop_candidate INTEGER DEFAULT 0);
                CREATE TABLE user_interventions (id INTEGER PRIMARY KEY, session_id TEXT, intervention_type TEXT);
                INSERT INTO sessions VALUES ('s1', 5, 1, 1, 0, 'gemini', '/ws');
                INSERT INTO steps VALUES (1, 's1', 0, 'ERROR_MESSAGE', 'ERROR', 'blocked by content safety filters. Retries remaining: 4', 0);
                INSERT INTO steps VALUES (2, 's1', 1, 'ERROR_MESSAGE', 'ERROR', 'RESOURCE_EXHAUSTED 429', 0);
                INSERT INTO tool_calls VALUES (1, 's1', 'run_command', 'ls', 'ERROR', 1, 'tool call denied by pre-tool hook: blocked', 0);
            """)
            conn.commit()
            conn.close()

            audit = run_classification_audit(db_path)
            self.assertEqual(audit["error_classification"]["safety_filter_blocks"], 1)
            self.assertEqual(audit["error_classification"]["quota_429_errors"], 1)
            self.assertEqual(audit["error_classification"]["pre_tool_hook_denials"], 1)
            md_out = tpath / "report.md"
            generate_markdown_report(audit, md_out)
            self.assertIn("Output Safety Classifier Blocks", md_out.read_text(encoding="utf-8"))

            buf = io.StringIO()
            with redirect_stdout(buf):
                print_report({
                    "session_id": "s1234567890",
                    "coordinator": {"full_transcript": summary, "compacted_transcript": summary, "compaction_savings_chars": 0, "compaction_savings_pct": 0.0},
                    "subagents": [],
                    "collective_pipeline": {"total_steps": 4, "total_tools": 0, "total_tokens": 10, "offload_step_pct": 0.0, "offload_tool_pct": 0.0, "offload_token_pct": 0.0},
                })
            self.assertIn("Output Safety Classifier", buf.getvalue())


class TestSkillAndPromptHardening(unittest.TestCase):
    def test_investigator_playbook_and_skills_contain_hardening(self) -> None:
        inv_pb = ROLE_PLAYBOOKS["investigator"]
        joined_inv = " ".join(inv_pb.invariants)
        self.assertIn("agyis re find/addr/xrefs/disasm/scan", joined_inv)
        self.assertIn("Actor", joined_inv)
        self.assertIn("scratch/", joined_inv)

        re_skill = REPO_ROOT / "harness" / "skills" / "re-ops" / "SKILL.md"
        re_text = re_skill.read_text(encoding="utf-8")
        self.assertLessEqual(re_skill.stat().st_size, 24576)
        self.assertIn("agyis re scan", re_text)
        self.assertIn("Cleanroom Terminology & Output Safety Hygiene", re_text)

        inv_md = (REPO_ROOT / "harness" / "skills" / "specialist-roles" / "references" / "investigator.md").read_text(encoding="utf-8")
        self.assertIn("agyis re scan", inv_md)
        self.assertIn("Neutral Vocabulary Pinning", inv_md)

        resume_md = (REPO_ROOT / "harness" / "skills" / "resume" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Output Safety Classifier Retry Exhaustion", resume_md)
        self.assertIn("safety_retry_streak", resume_md)

        audit_md = (REPO_ROOT / "harness" / "skills" / "agyis-audit-toolkit" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("safety_filter_blocks", audit_md)
        self.assertIn("quota_429_errors", audit_md)


if __name__ == "__main__":
    unittest.main()
