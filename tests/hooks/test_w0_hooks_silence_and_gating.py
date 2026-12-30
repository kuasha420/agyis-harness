# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Contract Suite for v2.2 Wave 0 Author A:
- Zero nominal hook output & deleted 20-step periodic role re-anchors
- Explicit Turn-0 [AGYIS-ROLE: <role>] activation + single post-/compact restore
- Zero keyword/prose/worktree-path hijacking & strict per-CID isolation
- Single deduplicated checkpoint-horizon injection path
- One-shot Red-Zone bucket transitions (90% -> 95% -> 98%)
- Strict workspace-scoped RE gating (eliminates empty test.bin dirtyroom.db & grep misfires)
- Zero back-to-back Regent UI strip duplication across SessionStart + PreInvocation
- Dropped legacy psl_stage_transition_payload.json fallback in harness.subagents.truth
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks.anti_loop_hook import check_anti_loop
from harness.hooks.fence_gates import check_pre_tool_use
from harness.hooks.post_invocation_hook import evaluate_post_invocation
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.pre_invocation_steps import _has_indexed_re_workspace
from harness.hooks.role_pinning import (
    check_pillar_1_intent,
    classify_agent_role_details,
    load_sticky_role_state,
)
from harness.hooks.session_start_hook import evaluate_session_start
from harness.hooks.wire_compat import drain_pending_advisories
from harness.subagents import truth as truth_mod
from harness.subagents.routing import build_stage_transition_payload
from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
)
from harness.trajectory.wakeup_envelope import (
    _collect_re_working_set,
    _format_re_working_set_block,
    format_wakeup_prompt_block,
    write_wakeup_envelope,
)


def _create_empty_testbin_dirtyroom(ws: Path) -> Path:
    """Reproduces the exact non-RE dirtyroom.db schema holding only a leftover 0-function test.bin row."""
    dr = ws / ".dirtyroom"
    (dr / "ghidra").mkdir(parents=True, exist_ok=True)
    sym_dir = dr / "symbols"
    sym_dir.mkdir(parents=True, exist_ok=True)
    db_path = sym_dir / "dirtyroom.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT, path TEXT, bits INTEGER, arch TEXT, format TEXT);
            CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, va TEXT);
            CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, value TEXT);
            CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT);
            CREATE TABLE annotations (id INTEGER PRIMARY KEY, binary_id INTEGER, va TEXT, note TEXT);
            CREATE TABLE structs (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT);
            CREATE TABLE unknowns (id INTEGER PRIMARY KEY, binary_id INTEGER, status TEXT, summary TEXT);
            CREATE TABLE working_set (id INTEGER PRIMARY KEY, binary_id INTEGER, va TEXT);
            CREATE TABLE packets (id INTEGER PRIMARY KEY, binary_id INTEGER, opcode TEXT);
            INSERT INTO binaries (id, name, path, bits, arch, format) VALUES (1, 'test.bin', '/tmp/test.bin', 64, 'unknown', 'bin');
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


class TestWave0HooksSilenceAndGating(unittest.TestCase):
    """End-to-end hermetic contract suite for Wave 0 deliverables."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True)
        self.app_dir = self.root / "app"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.state_dir = self.root / "state"
        for d in (self.brain_dir, self.db_dir, self.state_dir):
            d.mkdir(parents=True)

        self._env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "USERPROFILE": str(self.root),
                "AGYIS_APP_DATA_DIR": str(self.app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
                "AGYIS_BRAIN_DIR": str(self.brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(self.brain_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
                "AGYIS_RE_ACTIVE": "",
            },
            clear=True,
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_nominal_turns_and_deleted_cadence_are_silent(self) -> None:
        """Unpinned Turn 0 is silent; explicit Turn-0 pin fires once; steps 20/40/60 stay silent."""
        cid_unpinned = "10000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid_unpinned).mkdir(parents=True)
        res_unpinned = evaluate_pre_invocation(
            {"conversationId": cid_unpinned, "step_count": 0, "prompt": "Explain how hooks work"},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_unpinned, {"injectSteps": []})
        self.assertIsNone(load_sticky_role_state(self.brain_dir / cid_unpinned / ".agyis", cid_unpinned))

        # Quoted / backticked [AGYIS-ROLE: ...] references inside prose are ignored
        for quoted in (
            'Explain what "[AGYIS-ROLE: auditor]" does in docs',
            "Document `[AGYIS-ROLE: builder]` syntax in README",
            "Check '[AGYIS-ROLE: reviewer]' handling",
        ):
            with self.subTest(quoted=quoted):
                self.assertIsNone(check_pillar_1_intent({"prompt": quoted}))

        # Explicit Turn-0 marker activates once in compact 2-line format; steps 1..79 remain silent
        cid_pinned = "10000000-0000-4000-8000-000000000002"
        (self.brain_dir / cid_pinned).mkdir(parents=True)
        with patch.dict(os.environ, {"AGYIS_ROLE_PINNING_CADENCE": "10"}, clear=False):
            res_t0 = evaluate_pre_invocation(
                {"conversationId": cid_pinned, "step_count": 0, "prompt": "[AGYIS-ROLE: builder] Implement patch"},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            )
            self.assertEqual(len(res_t0["injectSteps"]), 1)
            msg_t0 = res_t0["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertLessEqual(len(msg_t0.splitlines()), 2)
            self.assertIn("[AGYIS:ROLE role=deep_execution stage=execution]", msg_t0)

            for step in (1, 10, 20, 40, 60, 79):
                res_step = evaluate_pre_invocation(
                    {"conversationId": cid_pinned, "step_count": step},
                    db_dir=self.db_dir,
                    workspace_dir=self.ws,
                )
                self.assertEqual(res_step, {"injectSteps": []}, f"Expected silence at step {step}")

    def test_zero_keyword_and_worktree_path_hijacking(self) -> None:
        """Prose keywords ('Audit', 'read-only', 'fix', '/plan') and swarm/builder worktree paths never hijack role."""
        hijack_prompts = [
            "Audit the hook telemetry carefully",
            "Inspect this read-only module and report findings",
            "Fix bug in pre_invocation_hook.py and add tests",
            "/plan the next milestone and orchestrate workers",
            "Perform root cause analysis (RCA) and code review",
        ]
        for text in hijack_prompts:
            with self.subTest(prompt=text):
                self.assertIsNone(check_pillar_1_intent({"prompt": text}))
                role, meta = classify_agent_role_details(
                    {"prompt": text, "cwd": "/tmp/worktrees/abc/swarm-w0-hooks-167808aa"},
                    workspace_dir=self.ws,
                )
                self.assertEqual(role, ROLE_FLIGHT_DIRECTOR)
                self.assertTrue(meta["is_fallback"])
                self.assertEqual(meta["source"], "root_fallback")

        for path_str in (
            "/tmp/worktrees/7dc416d7/swarm-w0-hooks-167808aa",
            "/tmp/worktrees/subagent-1-executioner-builder-deadbeef",
            "/tmp/worktrees/subagent-2-hammer-auditor-cafebabe",
        ):
            with self.subTest(path=path_str):
                role, meta = classify_agent_role_details(
                    {"workspacePaths": [path_str], "cwd": path_str},
                    workspace_dir=self.ws,
                )
                self.assertEqual(role, ROLE_FLIGHT_DIRECTOR)
                self.assertTrue(meta["is_fallback"])

    def test_strict_cid_isolation_between_coordinator_and_subagent(self) -> None:
        """Coordinator role, workspace session_role/plan files, and parent AGYIS_ROLE env never hijack child CID."""
        root_cid = "20000000-0000-4000-8000-000000000001"
        child_cid = "20000000-0000-4000-8000-000000000002"
        wal_child_cid = "20000000-0000-4000-8000-000000000003"
        for cid in (root_cid, child_cid, wal_child_cid):
            (self.brain_dir / cid).mkdir(parents=True)

        # Workspace declares coordinator role in unscoped legacy files + plan.json
        (self.ws / ".agents" / "artifacts").mkdir(parents=True)
        (self.ws / ".agents" / "session_role.json").write_text(
            json.dumps({"role": ROLE_FLIGHT_DIRECTOR}), encoding="utf-8"
        )
        (self.ws / ".agents" / "artifacts" / "plan.json").write_text(
            json.dumps({"role": ROLE_FLIGHT_DIRECTOR}), encoding="utf-8"
        )

        # WAL-lag child identified solely via [Message] sender=<root_cid> in prompt
        with patch.dict(
            os.environ,
            {"AGYIS_ROLE": ROLE_FLIGHT_DIRECTOR, "ANTIGRAVITY_AGENT_ROLE": ROLE_FLIGHT_DIRECTOR},
            clear=False,
        ):
            # Pin coordinator root CID
            res_root = evaluate_pre_invocation(
                {"conversationId": root_cid, "step_count": 0, "prompt": "[AGYIS-ROLE: coordinator] Direct Wave 0"},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            )
            self.assertIn("[AGYIS:ROLE role=flight_director", res_root["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Child CID with parentConversationId + plain prompt is NOT hijacked by parent env or workspace files
            role_child, meta_child = classify_agent_role_details(
                {"conversationId": child_cid, "parentConversationId": root_cid, "prompt": "Audit read-only code"},
                workspace_dir=self.ws,
            )
            self.assertEqual(role_child, ROLE_DEEP_EXECUTION)
            self.assertTrue(meta_child["is_child"])
            self.assertTrue(meta_child["is_fallback"])

            # Child CID with explicit [AGYIS-ROLE: reviewer] pins ONLY its own CID
            res_child = evaluate_pre_invocation(
                {
                    "conversationId": child_cid,
                    "parentConversationId": root_cid,
                    "step_count": 0,
                    "prompt": "[AGYIS-ROLE: reviewer] Review diff",
                },
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            )
            self.assertIn("[AGYIS:ROLE role=forensic_auditor", res_child["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertEqual(load_sticky_role_state(self.brain_dir / root_cid / ".agyis", root_cid)["role"], ROLE_FLIGHT_DIRECTOR)
            self.assertEqual(load_sticky_role_state(self.brain_dir / child_cid / ".agyis", child_cid)["role"], ROLE_FORENSIC_AUDITOR)

            # WAL-lag child carrying [Message] sender=<root_cid> is also isolated from parent env
            role_wal, meta_wal = classify_agent_role_details(
                {
                    "conversationId": wal_child_cid,
                    "prompt": f"[Message] timestamp=2026-12-25T19:00:00Z sender={root_cid} content=Work on slice",
                },
                workspace_dir=self.ws,
            )
            self.assertEqual(role_wal, ROLE_DEEP_EXECUTION)
            self.assertTrue(meta_wal["is_child"])
            self.assertTrue(meta_wal["is_fallback"])

    def test_deduplicated_checkpoint_horizon_single_injection_path(self) -> None:
        """anti_loop + fence_gates emit zero duplicate horizon advisories; PreInvocation is sole injection path."""
        cid = "30000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid).mkdir(parents=True)
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            al = check_anti_loop(
                "list_dir",
                {"DirectoryPath": str(self.ws)},
                conv_id=cid,
                state_dir=self.state_dir,
                step_count=80,
                role=ROLE_DEEP_EXECUTION,
            )
            fg = check_pre_tool_use(
                "edit_file",
                {"TargetFile": "harness/a.py"},
                conv_id=cid,
                state_dir=self.state_dir,
                step_count=80,
                role=ROLE_DEEP_EXECUTION,
            )
        self.assertEqual(al["decision"], "allow")
        self.assertEqual(fg["decision"], "allow")
        self.assertIn("[AGYIS:HORIZON step=80/80 tool=edit_file]", err_buf.getvalue())
        self.assertEqual(drain_pending_advisories(cid, state_dir=self.state_dir), [])

        res_pre = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 80, "role": ROLE_DEEP_EXECUTION},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_pre["injectSteps"]), 1)
        self.assertIn("[AGYIS:HORIZON step=80/80 action=verify_diff_and_checkpoint]", res_pre["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Non-executioner roles are strictly exempt from executioner horizon advisories
        for non_exec_role in (ROLE_FLIGHT_DIRECTOR, ROLE_FORENSIC_AUDITOR, ROLE_SWARM_ORCHESTRATOR):
            with self.subTest(role=non_exec_role):
                self.assertEqual(
                    evaluate_pre_invocation(
                        {"conversationId": f"cid-nonexec-{non_exec_role}", "step_count": 80, "role": non_exec_role},
                        db_dir=self.db_dir,
                        workspace_dir=self.ws,
                    ),
                    {"injectSteps": []},
                )

    def test_single_post_compact_restore_and_unpinned_silence(self) -> None:
        """Pinned session restores once per checkpoint; unpinned session stays silent unless wakeup envelope exists."""
        cid_pin = "40000000-0000-4000-8000-000000000001"
        cid_unpin = "40000000-0000-4000-8000-000000000002"
        cid_wake = "40000000-0000-4000-8000-000000000003"
        for cid in (cid_pin, cid_unpin, cid_wake):
            (self.brain_dir / cid).mkdir(parents=True)

        # Pinned session: single restore at cp=1, silent on subsequent turns in cp=1
        evaluate_pre_invocation(
            {"conversationId": cid_pin, "step_count": 0, "prompt": "[AGYIS-ROLE: builder] Start"},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        res_pc1 = evaluate_pre_invocation(
            {"conversationId": cid_pin, "checkpoint_index": 1, "step_count": 0, "isPostCompaction": True},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_pc1["injectSteps"]), 1)
        self.assertIn("[AGYIS:RESTORE role=deep_execution", res_pc1["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid_pin, "checkpoint_index": 1, "step_count": 1, "isPostCompaction": True},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )

        # Unpinned session without wakeup envelope -> 0 tokens on post-compaction
        res_unpin = evaluate_pre_invocation(
            {"conversationId": cid_unpin, "checkpoint_index": 1, "step_count": 0, "isPostCompaction": True},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_unpin, {"injectSteps": []})

        # Unpinned session WITH explicit wakeup envelope restores wakeup envelope once
        write_wakeup_envelope(workspace_dir=self.ws, conv_id=cid_wake, note="Resume Wave 0", state_dir=self.state_dir)
        res_wake1 = evaluate_pre_invocation(
            {"conversationId": cid_wake, "checkpoint_index": 1, "step_count": 0, "isPostCompaction": True},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(res_wake1["injectSteps"]), 1)
        self.assertIn("[AGYIS WAKE-UP ENVELOPE]", res_wake1["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn("Resume Wave 0", res_wake1["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid_wake, "checkpoint_index": 1, "step_count": 1, "isPostCompaction": True},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )

    def test_one_shot_red_zone_bucket_transitions_90_95_98(self) -> None:
        """Red-zone alerts fire once on entry (90%), then one-shot on 95% and 98% bucket crossings only."""
        cid = "50000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid).mkdir(parents=True)

        # 90.6% -> full 2-line [AGYIS:CTX zone=red ...]
        r90 = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 1, "tokens": 232_000, "role": ROLE_DEEP_EXECUTION},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(r90["injectSteps"]), 1)
        msg90 = r90["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertLessEqual(len(msg90.splitlines()), 2)
        self.assertIn("[AGYIS:CTX zone=red", msg90)

        # Staying inside 90-94% across steps 2, 10, 20, 30 -> 0 tokens
        for step, tok in ((2, 234_000), (10, 238_000), (20, 240_000), (30, 242_000)):
            self.assertEqual(
                evaluate_pre_invocation(
                    {"conversationId": cid, "step_count": step, "tokens": tok, "role": ROLE_DEEP_EXECUTION},
                    db_dir=self.db_dir,
                    workspace_dir=self.ws,
                ),
                {"injectSteps": []},
            )

        # Crossing 95% -> one-shot [AGYIS:CTX_BUCKET bucket=95%]
        r95 = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 31, "tokens": 244_000, "role": ROLE_DEEP_EXECUTION},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(r95["injectSteps"]), 1)
        self.assertIn("[AGYIS:CTX_BUCKET bucket=95%", r95["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid, "step_count": 41, "tokens": 249_000, "role": ROLE_DEEP_EXECUTION},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )

        # Crossing 98% -> one-shot [AGYIS:CTX_BUCKET bucket=98%]
        r98 = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 42, "tokens": 251_500, "role": ROLE_DEEP_EXECUTION},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(r98["injectSteps"]), 1)
        self.assertIn("[AGYIS:CTX_BUCKET bucket=98%", r98["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid, "step_count": 52, "tokens": 254_000, "role": ROLE_DEEP_EXECUTION},
                db_dir=self.db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )

    def test_strict_re_gating_suppresses_empty_test_bin_db_and_swe_dirtyroom_mentions(self) -> None:
        """Non-RE workspace with leftover 0-function test.bin dirtyroom.db emits zero RE reminders/working-set/T4."""
        db_path = _create_empty_testbin_dirtyroom(self.ws)
        cid = "60000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid).mkdir(parents=True)

        # 1. PreInvocation / wakeup_envelope reject empty test.bin-only dirtyroom.db
        self.assertFalse(_has_indexed_re_workspace(self.ws))
        self.assertIsNone(_collect_re_working_set(self.ws, cid, state_dir=self.state_dir))
        self.assertEqual(
            _format_re_working_set_block({"binary": "test.bin", "analyzed_total": 0, "items": []}),
            "",
        )

        env = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            state_dir=self.state_dir,
            brain_dir=self.brain_dir,
        )
        self.assertNotIn("re_working_set", env)
        block = format_wakeup_prompt_block(env)
        self.assertNotIn("[REGENT RE WORKING SET]", block)
        self.assertNotIn("test.bin", block)

        res_pc = evaluate_pre_invocation(
            {"conversationId": cid, "role": ROLE_DEEP_EXECUTION, "isPostCompaction": True, "checkpoint_index": 1},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        msg_pc = res_pc["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("[AGYIS:RE_TOOLS", msg_pc)
        self.assertNotIn("PSL-RE-001", msg_pc)
        self.assertNotIn("test.bin", msg_pc)

        # 2. PostInvocation T4 stays silent on SWE grep/read mentioning ".dirtyroom" AND when transcriptPath is omitted
        t_swe = self.root / "swe_dirtyroom_grep.jsonl"
        t_swe.write_text(
            "\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Fix .dirtyroom gating in harness/hooks/post_invocation_hook.py"}),
                json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "grep -rn '.dirtyroom' harness/"}}]}),
            ]) + "\n",
            encoding="utf-8",
        )
        for extra in ({"transcriptPath": str(t_swe)}, {}):
            res_t4_noop = evaluate_post_invocation(
                {
                    "conversationId": cid,
                    "workspacePaths": [str(self.ws)],
                    "initialNumSteps": 60,
                    "totalTokens": 130_000,
                    "maxContextTokens": 200_000,
                    **extra,
                },
                state_dir=self.state_dir,
            )
            self.assertEqual(res_t4_noop, {"injectSteps": [], "terminationBehavior": ""})

        # 3. Once DB contains real indexed functions AND transcript shows real rea MCP activity, gating activates
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("INSERT INTO functions (binary_id, name, va) VALUES (1, 'NetChannel::ProcessBunch', '0x140042a10')")
            conn.commit()
        finally:
            conn.close()
        self.assertTrue(_has_indexed_re_workspace(self.ws))

        t_real_re = self.root / "real_re.jsonl"
        t_real_re.write_text(
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "rea", "ToolName": "procedure_pseudo_code"}}],
            }) + "\n",
            encoding="utf-8",
        )
        res_t4_active = evaluate_post_invocation(
            {
                "conversationId": "60000000-0000-4000-8000-000000000002",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_real_re),
                "initialNumSteps": 60,
                "totalTokens": 130_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_t4_active["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_t4_active["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_regent_strip_no_back_to_back_duplicate_across_session_start_and_pre_invocation(self) -> None:
        """SessionStart seeds the Regent MCP milestone bucket so Turn-0 PreInvocation never emits a duplicate strip."""
        cid = "70000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid).mkdir(parents=True)
        totals_path = self.state_dir / "mcp_pruner_metrics.jsonl"
        totals_path.write_text(
            json.dumps({"saved_chars": 60_000, "orig_chars": 80_000, "spill_avoided": True}) + "\n",
            encoding="utf-8",
        )

        ss_res = evaluate_session_start(
            {"hookEventName": "SessionStart", "conversationId": cid, "workspacePaths": [str(self.ws)]},
            workspace_dir=self.ws,
        )
        self.assertEqual(len(ss_res["injectSteps"]), 1)
        self.assertEqual(ss_res["injectSteps"][0]["systemMessage"]["systemMessage"], "")
        self.assertIn("Regent", ss_res["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"])

        # Immediate Turn-0 PreInvocation at same bucket must NOT emit a duplicate strip
        pre_same = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 0, "workspacePaths": [str(self.ws)]},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(pre_same, {"injectSteps": []})

        # Crossing next 50 KiB bucket (+50,000 => 110,000 >= 102,400) fires milestone strip once
        with totals_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"saved_chars": 50_000, "orig_chars": 70_000, "spill_avoided": True}) + "\n")
        pre_next = evaluate_pre_invocation(
            {"conversationId": cid, "step_count": 1, "workspacePaths": [str(self.ws)]},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(len(pre_next["injectSteps"]), 1)
        self.assertEqual(pre_next["injectSteps"][0]["systemMessage"]["systemMessage"], "")
        self.assertIn("Regent", pre_next["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"])

    def test_legacy_psl_stage_transition_payload_fallback_dropped(self) -> None:
        """harness.subagents.truth drops psl_stage_transition_payload.json fallback completely."""
        self.assertFalse(hasattr(truth_mod, "LEGACY_TRANSITION_PAYLOAD_FILENAME"))
        plan_file = self.ws / "plan.md"
        plan_file.write_text("# Plan\n", encoding="utf-8")
        payload = build_stage_transition_payload(
            task_id="W0-TRUTH",
            phase="Wave 0",
            stage="BUILD",
            status="PASS",
            plan_path=str(plan_file),
            exit_code=0,
            total_tests=5,
            passed_tests=5,
            failed_tests=0,
        )
        (self.ws / "psl_stage_transition_payload.json").write_text(json.dumps(payload), encoding="utf-8")
        ok_legacy, errs_legacy = truth_mod.validate_transition_payload_truth(self.ws, allow_synthetic=True)
        self.assertFalse(ok_legacy)
        self.assertTrue(any("agyis_stage_transition_payload.json" in e for e in errs_legacy))

        (self.ws / "agyis_stage_transition_payload.json").write_text(json.dumps(payload), encoding="utf-8")
        ok_canon, errs_canon = truth_mod.validate_transition_payload_truth(self.ws, allow_synthetic=True)
        self.assertTrue(ok_canon, errs_canon)


if __name__ == "__main__":
    unittest.main()
