# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Regression Suite for WS1 v1.2.4 Role Pinning, Lineage & Compaction Continuity:
- Narrowed `_is_sdk_injection_text()` preventing quoted-marker poisoning
- `has_native_compaction_summary()` / `strip_compaction_summary_text()` helpers
- `has_parent_conversation()` child keys + `_fallback_brain_lineage()` recent parent scan
- Pillar 1 `<CONTEXT_SUMMARY>` exemption + sticky `flight_director` / `has_delegated` compaction carry
- `resolve_cid_state_dir()` SessionStart-to-brain migration + `/crosstalk` steer continuity
- `role_lineage._load_cid_sticky_state()` workspace key coverage + `is_fallback` invalidation
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.role_lineage import _load_cid_sticky_state, resolve_hook_role_and_agent
from harness.hooks.role_pinning import (
    check_pillar_1_intent,
    check_pillar_2_behavior,
    classify_agent_role_details,
    extract_crosstalk_role_from_payload,
    has_parent_conversation,
    load_sticky_role_state,
    resolve_cid_state_dir,
    save_sticky_role_state,
    update_sticky_role_state,
)
from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    read_conversation_lineage,
    read_db_trajectory_state,
)
from harness.trajectory.sqlite_step_parser import (
    _is_sdk_injection_text,
    has_native_compaction_summary,
    strip_compaction_summary_text,
)


class TestQuotedMarkerAndCompactionSummaryHelpers(unittest.TestCase):
    """Verifies narrowed SDK wrapper matching and compaction summary stripping."""

    def test_quoted_sdk_marker_in_task_prompt_not_discarded(self) -> None:
        true_injections = [
            "<SYSTEM_MESSAGE>\n[AGYIS ROLE PINNING: FLIGHT DIRECTOR]\n</SYSTEM_MESSAGE>",
            "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n[AGYIS ROLE PINNING: X]",
            "The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE PINNING: X]",
            "SYSTEM_SDK: injected step",
            "[AGYIS ROLE PINNING: DEEP EXECUTION / EXECUTIONER]",
            "[AGYIS ROLE RE-ANCHOR: FLIGHT_DIRECTOR (STEP 10 | CADENCE 10)]",
            "[AGYIS POST-COMPACTION SUCCESSION DIRECTIVE]\nRead checkpoint",
            "[AGYIS SYSTEM DIRECTIVE: COMPACTION IMMINENT]",
            "[AGYIS CHECKPOINT HORIZON ADVISORY: Step 80/80]",
            "[AGYIS TOKEN GAUGE: ~240,000 / 256,000 TOKENS]",
            "[Message] [AGYIS CHECKPOINT HORIZON ADVISORY: Step 80/80]",
        ]
        for msg in true_injections:
            with self.subTest(injection=msg[:40]):
                self.assertTrue(_is_sdk_injection_text(msg))

        quoted_prompts = [
            'Investigate why "[AGYIS ROLE PINNING: FLIGHT DIRECTOR]" was injected at Turn 0',
            '[Message] timestamp=2026-12-01T00:00:00Z sender=parent content=[AGYIS-ROLE: investigator] Check why "[AGYIS ROLE PINNING: X]" poisoned parser',
            'Message from Parent Agent: Fix bug where "[AGYIS SYSTEM DIRECTIVE: COMPACTION IMMINENT]" is quoted in RCA',
            '[AGYIS-ROLE: builder] Audit occurrences of "[AGYIS TOKEN GAUGE:" in docs',
        ]
        for prompt in quoted_prompts:
            with self.subTest(prompt=prompt[:40]):
                self.assertFalse(_is_sdk_injection_text(prompt))

        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp)
            cid = "quoted-marker-cid"
            conn = sqlite3.connect(db_dir / f"{cid}.db")
            conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
            conn.execute(
                "INSERT INTO steps VALUES (0, 101, ?)",
                (json.dumps({"source": "SYSTEM_SDK", "prompt": "[AGYIS ROLE PINNING: FLIGHT DIRECTOR]"}),),
            )
            conn.execute(
                "INSERT INTO steps VALUES (1, 101, ?)",
                (json.dumps({"source": "SYSTEM", "prompt": quoted_prompts[1]}),),
            )
            conn.commit()
            conn.close()
            metrics = read_db_trajectory_state(cid, db_dir=db_dir)
            self.assertIn("poisoned parser", metrics.turn0_prompt)

    def test_native_compaction_summary_detection_and_stripping(self) -> None:
        native = (
            "# Resuming from a compaction...\n"
            "<CONTEXT_SUMMARY>\n"
            "Previously we worked to fix bug, refactor tests, and build module.\n"
            "</CONTEXT_SUMMARY>\n\n"
            "Please orchestrate the remaining review."
        )
        self.assertTrue(has_native_compaction_summary(native))
        self.assertEqual(strip_compaction_summary_text(native), "Please orchestrate the remaining review.")

        summary_only = "<CONTEXT_SUMMARY>\nfix bug refactor test build\n</CONTEXT_SUMMARY>"
        self.assertTrue(has_native_compaction_summary(summary_only))
        self.assertEqual(strip_compaction_summary_text(summary_only), "")

        inline_prose = "Investigate how <CONTEXT_SUMMARY> tags work in the HUD"
        self.assertFalse(has_native_compaction_summary(inline_prose))
        self.assertEqual(strip_compaction_summary_text(inline_prose), inline_prose)


class TestChildLineageAndRecentTranscriptFallback(unittest.TestCase):
    """Verifies child indicator keys and WAL-lag parent transcript fallback scan."""

    def test_has_parent_conversation_checks_agent_type_keys(self) -> None:
        for payload in (
            {"typeName": "self"},
            {"agentName": "research"},
            {"agentType": "builder"},
            {"agent_type": "investigator"},
            {"subagent": {"typeName": "self"}},
            {"metadata": {"agentName": "research"}},
        ):
            with self.subTest(payload=payload):
                self.assertTrue(has_parent_conversation(payload, ""))
        self.assertFalse(has_parent_conversation({"prompt": "hello"}, ""))

    def test_fallback_brain_lineage_scans_recent_parent_transcripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_dir = root / "app"
            brain_dir = app_dir / "brain"
            parent_cid = "11111111-1111-4111-8111-111111111111"
            child_cid = "22222222-2222-4222-8222-222222222222"
            stale_cid = "33333333-3333-4333-8333-333333333333"
            stale_child = "44444444-4444-4444-8444-444444444444"

            parent_logs = brain_dir / parent_cid / ".system_generated" / "logs"
            parent_logs.mkdir(parents=True)
            (parent_logs / "transcript.jsonl").write_text(
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{
                        "name": "invoke_subagent",
                        "args": {"TypeName": "self", "Role": "Builder"},
                        "result": {"conversationId": child_cid},
                    }],
                }) + "\n",
                encoding="utf-8",
            )

            stale_logs = brain_dir / stale_cid / ".system_generated" / "logs"
            stale_logs.mkdir(parents=True)
            stale_t = stale_logs / "transcript.jsonl"
            stale_t.write_text(
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{
                        "name": "invoke_subagent",
                        "args": {"TypeName": "research"},
                        "result": {"conversationId": stale_child},
                    }],
                }) + "\n",
                encoding="utf-8",
            )
            old_ts = time.time() - 120.0
            os.utime(stale_t, (old_ts, old_ts))

            # Child dir does not even exist yet (Turn-0 WAL lag)
            self.assertEqual(
                read_conversation_lineage(child_cid, brain_dir=brain_dir),
                (parent_cid, "self", 1),
            )
            # Stale parent >60s old is skipped
            self.assertEqual(
                read_conversation_lineage(stale_child, brain_dir=brain_dir),
                (None, None, 0),
            )


class TestCompactionContinuityAndStateReconciliation(unittest.TestCase):
    """Verifies Pillar 1 compaction exemption, sticky carry, migration, and crosstalk steer continuity."""

    def test_pillar1_exempts_context_summary_and_root_retains_flight_director(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            ws.mkdir()
            cid = "aaaaaaaa-0000-4000-8000-000000000010"
            sdir = brain / cid / ".agyis"
            sdir.mkdir(parents=True)
            # Root coordinator started as root_fallback (is_fallback=True)
            save_sticky_role_state(
                sdir,
                {
                    "conversation_id": cid,
                    "checkpoint": 0,
                    "role": ROLE_FLIGHT_DIRECTOR,
                    "source": "root_fallback",
                    "is_fallback": True,
                },
            )

            comp_prompt = (
                "# Resuming from a compaction...\n"
                "<CONTEXT_SUMMARY>\n"
                "We helped fix bug, refactor parser, write unit test, and build CLI.\n"
                "</CONTEXT_SUMMARY>"
            )
            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                self.assertIsNone(check_pillar_1_intent({"conversationId": cid, "prompt": comp_prompt}))
                role, meta = classify_agent_role_details(
                    {"conversationId": cid, "prompt": comp_prompt},
                    workspace_dir=ws,
                    is_post_compaction=True,
                )
                self.assertEqual(role, ROLE_FLIGHT_DIRECTOR)
                self.assertEqual(meta["source"], "sticky")
                self.assertFalse(meta["is_child"])
                self.assertIn("pinned_prompt_emitted", meta)
                self.assertIn("last_reanchor_step", meta)
                self.assertIn("has_delegated", meta)

                # Explicit Pillar 3 / [AGYIS-ROLE:] still overrides post-compaction
                ov_role, ov_meta = classify_agent_role_details(
                    {"conversationId": cid, "prompt": f"{comp_prompt}\n[AGYIS-ROLE: builder]"},
                    workspace_dir=ws,
                    is_post_compaction=True,
                )
                self.assertEqual(ov_role, ROLE_DEEP_EXECUTION)
                self.assertEqual(ov_meta["crosstalk_role"], "builder")

    def test_has_delegated_retains_coordinator_in_pillar2_and_sticky_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            cid = "aaaaaaaa-0000-4000-8000-000000000011"
            sdir = brain / cid / ".agyis"
            sdir.mkdir(parents=True)
            save_sticky_role_state(
                sdir,
                {
                    "conversation_id": cid,
                    "checkpoint": 0,
                    "role": ROLE_SWARM_ORCHESTRATOR,
                    "source": "root_fallback",
                    "is_fallback": True,
                    "has_delegated": True,
                },
            )
            updated = update_sticky_role_state(sdir, cid, pinned_prompt_emitted=True, last_reanchor_step=20)
            assert updated is not None
            self.assertTrue(updated["pinned_prompt_emitted"])
            self.assertEqual(updated["last_reanchor_step"], 20)
            self.assertTrue(updated["has_delegated"])

            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                # Post-compaction before any new tools accumulate, tokens < 200k
                p2 = check_pillar_2_behavior(
                    {"conversationId": cid, "tokens": 5_000},
                    conversation_id=cid,
                    tokens=5_000,
                    is_post_compaction=True,
                )
                self.assertEqual(p2, ROLE_SWARM_ORCHESTRATOR)

    def test_session_start_state_migrates_to_brain_and_crosstalk_steer_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            db_dir = root / "convs"
            ws.mkdir()
            db_dir.mkdir()
            cid = "bbbbbbbb-1111-4111-8111-000000000020"

            # Written during SessionStart before brain/<cid> existed
            early_dir = ws / ".agents" / "artifacts" / "checkpoints" / cid
            save_sticky_role_state(
                early_dir,
                {
                    "conversation_id": cid,
                    "checkpoint": 0,
                    "role": ROLE_DEEP_EXECUTION,
                    "agent_name": "builder",
                    "source": "crosstalk_baton",
                    "sticky_origin": "crosstalk_baton",
                    "is_fallback": False,
                },
            )
            # Now brain/<cid> exists without role_state_<cid>.json
            (brain / cid).mkdir(parents=True)

            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                resolved = resolve_cid_state_dir(cid, workspace_dir=ws)
                self.assertEqual(resolved, brain / cid / ".agyis")
                migrated = load_sticky_role_state(resolved, cid)
                self.assertIsNotNone(migrated)
                assert migrated is not None
                self.assertEqual(migrated["role"], ROLE_DEEP_EXECUTION)
                self.assertEqual(migrated["agent_name"], "builder")

                # Turn 0 DB had [AGYIS-ROLE: builder], Turn N+1 had steer [AGYIS-ROLE: reviewer], Turn N+2 has plain follow-up
                conn = sqlite3.connect(db_dir / f"{cid}.db")
                conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
                conn.execute("INSERT INTO steps VALUES (0, 14, ?)", (json.dumps({"prompt": "[AGYIS-ROLE: builder] Build X"}),))
                conn.execute("INSERT INTO steps VALUES (1, 14, ?)", (json.dumps({"prompt": "Looks good, continue"}),))
                conn.commit()
                conn.close()

                # Sticky was updated by the steer turn to reviewer
                update_sticky_role_state(
                    resolved,
                    cid,
                    role=ROLE_FORENSIC_AUDITOR,
                    pinned_role=ROLE_FORENSIC_AUDITOR,
                    agent_name="reviewer",
                    source="crosstalk_role",
                    sticky_origin="crosstalk_role",
                    crosstalk_role="reviewer",
                    is_fallback=False,
                )
                xt_role, xt_raw = extract_crosstalk_role_from_payload(
                    {"conversationId": cid, "cwd": str(ws)},
                    conversation_id=cid,
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual((xt_role, xt_raw), (ROLE_FORENSIC_AUDITOR, "reviewer"))

                # Also verify latest_user_prompt beats turn0_prompt even without sticky
                conn = sqlite3.connect(db_dir / f"{cid}.db")
                conn.execute("INSERT INTO steps VALUES (2, 14, ?)", (json.dumps({"prompt": "[AGYIS-ROLE: coordinator] Plan next"}),))
                conn.commit()
                conn.close()
                xt_role2, xt_raw2 = extract_crosstalk_role_from_payload(
                    {"conversationId": cid, "cwd": str(ws)},
                    conversation_id=cid,
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual((xt_role2, xt_raw2), (ROLE_FLIGHT_DIRECTOR, "coordinator"))

    def test_role_lineage_checks_cwd_workspace_keys_and_invalidates_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            state_root = root / "state"
            ws.mkdir()
            state_root.mkdir()
            cid = "cccccccc-2222-4222-8222-000000000030"
            ckpt_dir = ws / ".agents" / "artifacts" / "checkpoints" / cid
            save_sticky_role_state(
                ckpt_dir,
                {
                    "conversation_id": cid,
                    "checkpoint": 0,
                    "role": ROLE_DEEP_EXECUTION,
                    "agent_name": "builder",
                    "source": "crosstalk_role",
                    "is_fallback": False,
                },
            )
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_root), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                for key in ("cwd", "workspace", "workspacePath"):
                    with self.subTest(key=key):
                        st = _load_cid_sticky_state(cid, {key: str(ws)}, None)
                        self.assertIsNotNone(st)
                        assert st is not None
                        self.assertEqual(st["agent_name"], "builder")

                # Fallback sticky is invalidated so session_role.json (Pillar 3) wins
                cid_fb = "cccccccc-2222-4222-8222-000000000031"
                fb_dir = ws / ".agents" / "artifacts" / "checkpoints" / cid_fb
                save_sticky_role_state(
                    fb_dir,
                    {
                        "conversation_id": cid_fb,
                        "checkpoint": 0,
                        "role": ROLE_DEEP_EXECUTION,
                        "source": "child_fallback",
                        "is_fallback": True,
                    },
                )
                (fb_dir / "session_role.json").write_text(
                    json.dumps({"conversation_id": cid_fb, "role": ROLE_FORENSIC_AUDITOR}),
                    encoding="utf-8",
                )
                resolved_role, _ = resolve_hook_role_and_agent(
                    {"conversationId": cid_fb, "cwd": str(ws), "typeName": "self"},
                    conv_id=cid_fb,
                )
                self.assertEqual(resolved_role, ROLE_FORENSIC_AUDITOR)

    def test_pre_invocation_preserves_has_delegated_and_session_start_baton_continuity(self) -> None:
        from harness.hooks.drift_guards import mark_role_state_delegated
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation, evaluate_session_start

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            db_dir = root / "convs"
            state_root = root / "state"
            (ws / ".agents" / "artifacts" / "crosstalk").mkdir(parents=True)
            db_dir.mkdir()
            state_root.mkdir()

            cid = "dddddddd-1111-4111-8111-000000000040"
            (brain / cid).mkdir(parents=True)

            env = {
                "AGYIS_BRAIN_DIR": str(brain),
                "AGYIS_HARNESS_STATE_DIR": str(state_root),
                "HOME": str(root),
                "USERPROFILE": str(root),
            }
            with patch.dict(os.environ, env, clear=True):
                # 1. Unpinned root Step-0 is silent; explicit [AGYIS-ROLE: coordinator] pins immediately and delegation marks role_state_<cid>.json
                res_unpinned = evaluate_pre_invocation(
                    {"conversationId": "dddddddd-0000-4000-8000-000000000000", "step_count": 0},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(res_unpinned, {"injectSteps": []})

                res_s0 = evaluate_pre_invocation(
                    {"conversationId": cid, "step_count": 0, "prompt": "[AGYIS-ROLE: coordinator] Coordinate sprint"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_s0["injectSteps"]), 1)
                self.assertIn("[AGYIS:ROLE role=flight_director", res_s0["injectSteps"][0]["systemMessage"]["systemMessage"])
                self.assertTrue(
                    mark_role_state_delegated(cid, payload={"conversationId": cid, "workspacePaths": [str(ws)]}, workspace_dir=ws)
                )

                # 2. Turn 1 explicit [AGYIS-ROLE: builder] updates role/agent_name, avoids Turn-1 re-pin, AND preserves has_delegated=True
                res_t1 = evaluate_pre_invocation(
                    {"conversationId": cid, "step_count": 1, "prompt": "[AGYIS-ROLE: builder] Ship patch"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(res_t1, {"injectSteps": []})
                st1 = load_sticky_role_state(brain / cid / ".agyis", cid)
                self.assertIsNotNone(st1)
                assert st1 is not None
                self.assertTrue(st1["has_delegated"])
                self.assertEqual(st1["role"], ROLE_DEEP_EXECUTION)
                self.assertEqual(st1["agent_name"], "builder")

                # 3. Checkpoint increment preserves has_delegated=True across rewrite
                res_cp = evaluate_pre_invocation(
                    {"conversationId": cid, "checkpoint_index": 1, "step_count": 0, "isPostCompaction": True},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_cp["injectSteps"]), 1)
                st2 = load_sticky_role_state(brain / cid / ".agyis", cid)
                assert st2 is not None
                self.assertTrue(st2["has_delegated"])

                # 4. SessionStart crosstalk baton seeds sticky_origin="crosstalk_baton" & preserves prior has_delegated
                cid_xt = "dddddddd-2222-4222-8222-000000000041"
                (ws / ".agents" / "artifacts" / "crosstalk" / f"inbound_{cid_xt}.json").write_text(
                    json.dumps({
                        "baton_id": "xt-seam-1",
                        "from_cid": cid,
                        "role_hint": "reviewer",
                        "hop": 1,
                        "max_hops": 2,
                    }),
                    encoding="utf-8",
                )
                mark_role_state_delegated(cid_xt, payload={"conversationId": cid_xt, "workspacePaths": [str(ws)]}, workspace_dir=ws)
                ss = evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": cid_xt, "workspacePaths": [str(ws)]},
                    workspace_dir=ws,
                )
                self.assertEqual(len(ss["injectSteps"]), 1)
                xt_state_dir = resolve_cid_state_dir(cid_xt, workspace_dir=ws)
                st_xt = load_sticky_role_state(xt_state_dir, cid_xt)
                assert st_xt is not None
                self.assertEqual(st_xt["role"], ROLE_FORENSIC_AUDITOR)
                self.assertEqual(st_xt["sticky_origin"], "crosstalk_baton")
                self.assertTrue(st_xt["has_delegated"])

    def test_empty_step0_child_self_defers_and_migrates_role_prompt_to_brain(self) -> None:
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            db_dir = root / "convs"
            state_root = root / "state"
            brain.mkdir()
            ws.mkdir()
            db_dir.mkdir()
            state_root.mkdir()
            env = {
                "AGYIS_BRAIN_DIR": str(brain),
                "AGYIS_HARNESS_STATE_DIR": str(state_root),
                "HOME": str(root),
                "USERPROFILE": str(root),
            }

            with patch.dict(os.environ, env, clear=True):
                # 1. Empty Step-0 TypeName="self" via has_parent_conversation BEFORE brain/<cid> exists -> defers + migrates .role_prompt_
                cid_child = "eeeeeeee-1111-4111-8111-000000000050"
                res_s0 = evaluate_pre_invocation(
                    {"conversationId": cid_child, "step_count": 0, "typeName": "self"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(res_s0, {"injectSteps": []})
                legacy_dir = ws / ".agents" / "artifacts" / "checkpoints" / cid_child
                self.assertTrue((legacy_dir / f".role_prompt_{cid_child}.json").is_file())
                self.assertFalse((legacy_dir / f"role_state_{cid_child}.json").exists())
                # Seed legacy alert files to verify migration alongside .role_prompt_
                (legacy_dir / f".compaction_alert_{cid_child}.json").write_text(
                    json.dumps({"session_id": cid_child, "checkpoint": 0, "active": False}), encoding="utf-8"
                )
                (legacy_dir / f".horizon_alert_{cid_child}.json").write_text(
                    json.dumps({"session_id": cid_child, "checkpoint": 0, "horizon": 80, "last_step": 80}), encoding="utf-8"
                )

                # brain/<cid> appears between Step 0 and Turn 1 -> migrates .role_prompt_ and alert files
                (brain / cid_child).mkdir(parents=True)
                res_t1 = evaluate_pre_invocation(
                    {
                        "conversationId": cid_child,
                        "step_count": 1,
                        "typeName": "self",
                        "prompt": "[AGYIS-ROLE: reviewer] Audit patch",
                    },
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_t1["injectSteps"]), 1)
                msg_t1 = res_t1["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[AGYIS:ROLE role=forensic_auditor", msg_t1)
                canonical_agi = brain / cid_child / ".agyis"
                self.assertTrue((canonical_agi / f".role_prompt_{cid_child}.json").is_file())
                self.assertTrue((canonical_agi / f".compaction_alert_{cid_child}.json").is_file())
                self.assertTrue((canonical_agi / f".horizon_alert_{cid_child}.json").is_file())
                # Turn 2 must NOT re-emit
                self.assertEqual(
                    evaluate_pre_invocation({"conversationId": cid_child, "step_count": 2, "typeName": "self"}, db_dir=db_dir, workspace_dir=ws),
                    {"injectSteps": []},
                )

                # 2. Empty Step-0 TypeName="self" matched via _fallback_brain_lineage defers and pins Turn 1 [AGYIS-ROLE: investigator]
                parent_cid = "eeeeeeee-2222-4222-8222-000000000051"
                child_fb = "eeeeeeee-3333-4333-8333-000000000052"
                parent_logs = brain / parent_cid / ".system_generated" / "logs"
                parent_logs.mkdir(parents=True)
                (parent_logs / "transcript.jsonl").write_text(
                    json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "tool_calls": [{
                            "name": "invoke_subagent",
                            "args": {"TypeName": "self", "Role": "Investigator"},
                            "result": {"conversationId": child_fb},
                        }],
                    }) + "\n",
                    encoding="utf-8",
                )
                (brain / child_fb).mkdir(parents=True)
                res_fb_s0 = evaluate_pre_invocation(
                    {"conversationId": child_fb, "step_count": 0},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(res_fb_s0, {"injectSteps": []})
                res_fb_t1 = evaluate_pre_invocation(
                    {"conversationId": child_fb, "step_count": 1, "prompt": "[AGYIS-ROLE: investigator] Trace root cause"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_fb_t1["injectSteps"]), 1)
                self.assertIn("[AGYIS:ROLE role=forensic_auditor", res_fb_t1["injectSteps"][0]["systemMessage"]["systemMessage"])

                # 3. Non-empty Turn-0 child/root with explicit [AGYIS-ROLE] pin immediately; unpinned root stays silent
                cid_nonempty_child = "eeeeeeee-4444-4444-8444-000000000053"
                (brain / cid_nonempty_child).mkdir(parents=True)
                res_ne_child = evaluate_pre_invocation(
                    {"conversationId": cid_nonempty_child, "step_count": 0, "typeName": "self", "prompt": "[AGYIS-ROLE: builder] Fix bug"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_ne_child["injectSteps"]), 1)
                self.assertIn("[AGYIS:ROLE role=deep_execution", res_ne_child["injectSteps"][0]["systemMessage"]["systemMessage"])

                cid_nonempty_root = "eeeeeeee-5555-4555-8555-000000000054"
                (brain / cid_nonempty_root).mkdir(parents=True)
                res_ne_root_plain = evaluate_pre_invocation(
                    {"conversationId": cid_nonempty_root, "step_count": 0, "prompt": "Check architecture"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(res_ne_root_plain, {"injectSteps": []})
                res_ne_root_pin = evaluate_pre_invocation(
                    {"conversationId": cid_nonempty_root, "step_count": 0, "prompt": "[AGYIS-ROLE: coordinator] Check architecture"},
                    db_dir=db_dir,
                    workspace_dir=ws,
                )
                self.assertEqual(len(res_ne_root_pin["injectSteps"]), 1)
                self.assertIn("[AGYIS:ROLE role=flight_director", res_ne_root_pin["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_transcript_fallback_preserves_prose_mentioning_preinvocation_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            db_dir = root / "convs"
            db_dir.mkdir()
            cid = "ffffffff-1111-4111-8111-000000000060"
            logs_dir = brain / cid / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True)
            lines = [
                json.dumps({
                    "source": "USER",
                    "content": "The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE PINNING: FLIGHT DIRECTOR]",
                }),
                json.dumps({
                    "source": "USER",
                    "content": "[AGYIS-ROLE: reviewer] Audit why PreInvocation hook skipped this transcript step",
                }),
            ]
            (logs_dir / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                xt_role, xt_raw = extract_crosstalk_role_from_payload(
                    {"conversationId": cid},
                    conversation_id=cid,
                    db_dir=db_dir,
                    brain_dir=brain,
                )
                self.assertEqual((xt_role, xt_raw), (ROLE_FORENSIC_AUDITOR, "reviewer"))
                p1 = check_pillar_1_intent({"conversationId": cid}, conversation_id=cid, db_dir=db_dir)
                self.assertEqual(p1, ROLE_FORENSIC_AUDITOR)

                from harness.hooks.role_pinning import ROLE_DEEP_EXECUTION, classify_agent_role_details

                _, meta_bucket = classify_agent_role_details({"role": ROLE_DEEP_EXECUTION})
                self.assertIsNone(meta_bucket["agent_name"])
                _, meta_custom = classify_agent_role_details({"agentName": "CustomReviewer"})
                self.assertEqual(meta_custom["agent_name"], "CustomReviewer")

    def test_sticky_null_checkpoint_and_child_exception_fallback(self) -> None:
        """P1-RT-4: Null/non-numeric sticky checkpoint coerces to 0; child exception uses child_fallback."""
        from harness.hooks.role_pinning import (
            ROLE_DEEP_EXECUTION,
            _resolve_sticky_pin_match,
            classify_agent_role_details,
        )

        # Null checkpoint / non-numeric epoch must not raise TypeError/ValueError
        match_null = _resolve_sticky_pin_match(
            {"checkpoint": None, "epoch": None, "pinned_role": ROLE_DEEP_EXECUTION, "sticky_origin": "explicit"},
            is_child=True,
            has_delegated=False,
            is_post_compaction=False,
            db_metrics=None,
        )
        self.assertIsNotNone(match_null)
        self.assertEqual(match_null[0], ROLE_DEEP_EXECUTION)

        match_bad_str = _resolve_sticky_pin_match(
            {"checkpoint": "invalid", "pinned_role": ROLE_FLIGHT_DIRECTOR, "sticky_origin": "explicit"},
            is_child=False,
            has_delegated=False,
            is_post_compaction=False,
            db_metrics=None,
        )
        self.assertIsNotNone(match_bad_str)
        self.assertEqual(match_bad_str[0], ROLE_FLIGHT_DIRECTOR)

        # Sticky root pin with crosstalk_role="regent" (empty agent_name) must not be evicted by stale_root_auditor
        match_regent = _resolve_sticky_pin_match(
            {
                "checkpoint": 0,
                "pinned_role": ROLE_FORENSIC_AUDITOR,
                "crosstalk_role": "regent",
                "sticky_origin": "explicit",
            },
            is_child=False,
            has_delegated=True,
            is_post_compaction=True,
            db_metrics=None,
        )
        self.assertIsNotNone(match_regent)
        self.assertEqual(match_regent[0], ROLE_FORENSIC_AUDITOR)

        # Post-is_child exception falls back to ROLE_DEEP_EXECUTION / child_fallback
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir = root / "convs"
            db_dir.mkdir(parents=True)
            parent_cid = "11111111-1111-4111-8111-000000000001"
            child_cid = "22222222-2222-4222-8222-000000000002"
            with patch(
                "harness.hooks.role_pinning.read_conversation_lineage",
                return_value=(parent_cid, None, 1),
            ), patch(
                "harness.hooks.role_pinning._classify_by_fallback_tiers",
                side_effect=RuntimeError("boom"),
            ):
                role, meta = classify_agent_role_details(
                    {"conversationId": child_cid},
                    conversation_id=child_cid,
                    db_dir=db_dir,
                    workspace_dir=root,
                )
            self.assertEqual(role, ROLE_DEEP_EXECUTION)
            self.assertEqual(meta["source"], "child_fallback")
            self.assertTrue(meta["is_child"])
            self.assertTrue(meta["is_fallback"])
            self.assertFalse(meta["has_delegated"])


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import io
import sqlite3
from unittest import mock
from harness.hooks import drift_guards, role_lineage, role_pinning, role_prompts
from harness.hooks.anti_drift_hook import (
    check_auditor_write_block,
    check_flight_director_write_guard,
    main as anti_drift_main,
    reset_flight_director_edits,
)
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.role_lineage import resolve_hook_role_and_agent
from harness.hooks.role_pinning import (
    _collect_search_paths,
    check_pillar_1_intent,
    check_pillar_3_explicit_role,
    classify_agent_role_details,
    has_parent_conversation,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.session_start_hook import evaluate_session_start
from harness.trajectory import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    normalize_role_str,
    read_conversation_lineage,
    read_db_trajectory_state,
)
from harness.trajectory.sqlite_step_parser import _is_sdk_injection_text
from harness.trajectory.wakeup_envelope import write_wakeup_envelope

def _xt_isolated_env(state_dir: Path, **extra: str) -> dict[str, str]:
    home = str(state_dir.parent)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": home,
        "USERPROFILE": home,
        "AGYIS_HARNESS_STATE_DIR": str(state_dir),
    }
    env.update(extra)
    return env


def _rl_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _rl_pb_bytes(fn: int, payload: bytes) -> bytes:
    return _rl_varint((fn << 3) | 2) + _rl_varint(len(payload)) + payload


def _rl_create_summaries_db(db_path: Path, rows: list[tuple[str, str, str, int]], *, with_depth: bool = True) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    if with_depth:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, agent_name TEXT, parent_conversation_id TEXT, nesting_depth INTEGER)"
        )
        conn.executemany("INSERT OR REPLACE INTO conversation_summaries VALUES (?, ?, ?, ?)", rows)
    else:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, agent_name TEXT, parent_conversation_id TEXT)"
        )
        conn.executemany(
            "INSERT OR REPLACE INTO conversation_summaries VALUES (?, ?, ?)",
            [(c, a, p) for c, a, p, _ in rows],
        )
    conn.commit()
    conn.close()


class TestRootForensicAuditorHijackPrevention(unittest.TestCase):
    """Prevents root sessions from being hijacked into forensic_auditor."""

    def test_pillar1_and_sticky_prevent_root_forensic_auditor_hijack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            ws.mkdir()
            cid_root = "22222222-2222-4222-8222-000000000201"
            sdir = brain / cid_root / ".agyis"
            sdir.mkdir(parents=True)

            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                # Root prompt with review/RCA keywords must not pin ROLE_FORENSIC_AUDITOR
                p1_review = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "Perform code review and root cause analysis (RCA)"},
                    conversation_id=cid_root,
                )
                self.assertNotEqual(p1_review, ROLE_FORENSIC_AUDITOR)

                p1_fix = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "Run RCA on this bug and fix it"},
                    conversation_id=cid_root,
                )
                self.assertIsNone(p1_fix)
                p1_explicit = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "[AGYIS-ROLE: builder] Run RCA on this bug and fix it"},
                    conversation_id=cid_root,
                )
                self.assertEqual(p1_explicit, ROLE_DEEP_EXECUTION)

                # Stale/inherited sticky ROLE_FORENSIC_AUDITOR on root is invalidated across compaction,
                # delegation, and normal non-explicit turns
                save_sticky_role_state(
                    sdir,
                    {
                        "conversation_id": cid_root,
                        "checkpoint": 0,
                        "role": ROLE_FORENSIC_AUDITOR,
                        "source": "pillar_1",
                        "is_fallback": False,
                    },
                )
                role_norm, _ = classify_agent_role_details(
                    {"conversationId": cid_root, "prompt": "Continue working"},
                    workspace_dir=ws,
                )
                self.assertEqual(role_norm, ROLE_FLIGHT_DIRECTOR)

                save_sticky_role_state(
                    sdir,
                    {
                        "conversation_id": cid_root,
                        "checkpoint": 0,
                        "role": ROLE_FORENSIC_AUDITOR,
                        "source": "explicit",
                        "has_delegated": True,
                        "is_fallback": False,
                    },
                )
                role_comp, _ = classify_agent_role_details(
                    {"conversationId": cid_root, "prompt": "Resume after compaction"},
                    workspace_dir=ws,
                    is_post_compaction=True,
                )
                self.assertEqual(role_comp, ROLE_FLIGHT_DIRECTOR)

                # Child subagent with [AGYIS-ROLE: auditor] remains unaffected
                cid_child = "22222222-2222-4222-8222-000000000202"
                role_child, meta_child = classify_agent_role_details(
                    {
                        "conversationId": cid_child,
                        "parentConversationId": cid_root,
                        "typeName": "self",
                        "prompt": "[AGYIS-ROLE: auditor] Verify diff",
                    },
                    workspace_dir=ws,
                )
                self.assertEqual(role_child, ROLE_FORENSIC_AUDITOR)
                self.assertTrue(meta_child["is_child"])



class TestSourceMetadataSSOT(unittest.TestCase):
    """Tests parse_antigravity_source_metadata and its 4 canonical consumers."""

    def test_parse_nested_and_toplevel_fields(self) -> None:
        from harness.utils.context import parse_antigravity_source_metadata

        raw = json.dumps({
            "conversationId": "top-cid",
            "rootConversationId": "root-cid-1",
            "stepIndex": "42",
            "tool": {"toolCall": {"name": "run_command"}},
        })
        parsed = parse_antigravity_source_metadata({"ANTIGRAVITY_SOURCE_METADATA": raw})
        self.assertEqual(parsed["conversation_id"], "top-cid")
        self.assertEqual(parsed["root_conversation_id"], "root-cid-1")
        self.assertEqual(parsed["step_index"], 42)
        self.assertEqual(parsed["tool_name"], "run_command")
        self.assertEqual(parse_antigravity_source_metadata({"ANTIGRAVITY_SOURCE_METADATA": "{bad"}), {})


    def test_resolve_conv_and_brain_ambient_run_cmd_guard(self) -> None:
        from harness.hooks.role_state_store import resolve_conv_and_brain

        meta = json.dumps({"tool": {"conversationId": "cid-ambient", "toolCall": {"name": "run_command"}}})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta, "AGYIS_CONVERSATION_ID": ""}, clear=False):
            os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
            os.environ.pop("GEMINI_CONVERSATION_ID", None)
            cid, _ = resolve_conv_and_brain({})
            self.assertEqual(cid, "default")

        meta_read = json.dumps({"tool": {"conversationId": "cid-read", "toolCall": {"name": "read_file"}}})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta_read, "AGYIS_CONVERSATION_ID": ""}, clear=False):
            os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
            os.environ.pop("GEMINI_CONVERSATION_ID", None)
            cid_read, _ = resolve_conv_and_brain({})
            self.assertEqual(cid_read, "cid-read")

        # When metadata CID differs from ANTIGRAVITY_CONVERSATION_ID, ambient_run_cmd is False -> resolves active_cid
        meta_other = json.dumps({"tool": {"conversationId": "cid-other", "toolCall": {"name": "run_command"}}})
        with patch.dict(
            os.environ,
            {"ANTIGRAVITY_CONVERSATION_ID": "cid-active", "ANTIGRAVITY_SOURCE_METADATA": meta_other},
            clear=False,
        ):
            cid_active, _ = resolve_conv_and_brain({})
            self.assertEqual(cid_active, "cid-active")


    def test_resolve_checkpoint_step_count_metadata_fallback(self) -> None:
        from harness.trajectory.sqlite_reader import resolve_checkpoint_step_count

        meta = json.dumps({"conversationId": "cid-match", "stepIndex": 17})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta}, clear=False):
            self.assertEqual(resolve_checkpoint_step_count({}, conv_id="cid-match"), 17)
            self.assertIsNone(resolve_checkpoint_step_count({}, conv_id="cid-other"))


    def test_resolve_active_root_conversation_id_honors_root_metadata(self) -> None:
        from harness.subagents.liveness import resolve_active_root_conversation_id

        meta = json.dumps({"tool": {"conversationId": "child-1", "rootConversationId": "root-direct-1"}})
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta}, clear=False):
            for k in ("ANTIGRAVITY_CONVERSATION_ID", "CONVERSATION_ID", "AGYIS_CONVERSATION_ID"):
                os.environ.pop(k, None)
            self.assertEqual(resolve_active_root_conversation_id(app_data_dir=Path(td)), "root-direct-1")



class TestPostCompactRestoreAndRegentStripDedup(unittest.TestCase):
    """Single post-/compact restore and Regent strip deduplication across SessionStart/PreInvocation."""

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



class TestLiveLineageRoleEnforcementAndFdReset(unittest.TestCase):
    """Live lineage role enforcement and Flight Director counter reset on subagent spawn."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_live_lineage_role_enforcement_and_manage_subagents_fd_reset(self) -> None:
        app_dir = self.root / "app"
        brain_root = app_dir / "brain"
        brain_root.mkdir(parents=True)
        state_dir = self.root / "state"
        db_path = app_dir / "conversation_summaries.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT PRIMARY KEY, parent_conversation_id TEXT, agent_name TEXT, nesting_depth INTEGER)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)",
                [
                    ("cid-custodian", "cid-root", "agyis_custodian", 1),
                    ("cid-investigator", "cid-root", "agyis_investigator", 1),
                    ("cid-reviewer", "cid-root", "agyis_reviewer", 1),
                    ("cid-builder", "cid-root", "agyis_builder", 1),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        with patch.dict(
            os.environ,
            {
                "ANTIGRAVITY_APP_DATA_DIR": str(app_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(brain_root),
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
            },
            clear=False,
        ):
            blk = check_auditor_write_block({
                "conversationId": "cid-custodian",
                "toolCall": {"name": "write_file", "args": {"TargetFile": "harness/a.py"}},
            })
            self.assertEqual((blk or {}).get("decision"), "deny")
            self.assertIn("Custodian", (blk or {}).get("reason", ""))
            allow_git = check_auditor_write_block({
                "conversationId": "cid-custodian",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'ok'"}},
            })
            self.assertIsNone(allow_git)

            inv_code = check_auditor_write_block({
                "conversationId": "cid-investigator",
                "toolCall": {"name": "edit_file", "args": {"TargetFile": "harness/a.py"}},
            })
            self.assertEqual((inv_code or {}).get("decision"), "deny")
            inv_scratch = check_auditor_write_block({
                "conversationId": "cid-investigator",
                "toolCall": {"name": "write_file", "args": {"TargetFile": "scratch/rca.py"}},
            })
            self.assertIsNone(inv_scratch)

            rev_cmd = check_auditor_write_block({
                "conversationId": "cid-reviewer",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -f a.py"}},
            })
            self.assertEqual((rev_cmd or {}).get("decision"), "deny")

            # Flight director counter reset on manage_subagents spawn
            fd_cid = "fd-reset-cid"
            reset_flight_director_edits(fd_cid)
            for idx in range(4):
                check_flight_director_write_guard({
                    "role": "flight_director",
                    "conversationId": fd_cid,
                    "toolCall": {"name": "write_file", "args": {"TargetFile": f"src/f{idx}.py"}},
                })
            edits_file = state_dir / f"cockpit_direct_edits_{fd_cid}.json"
            self.assertTrue(edits_file.is_file())
            with patch("sys.stdin", io.StringIO(json.dumps({
                "conversationId": fd_cid,
                "toolCall": {"name": "manage_subagents", "args": {"action": "spawn", "agent": "agyis_builder"}},
            }))), patch("sys.stdout", new_callable=io.StringIO):
                anti_drift_main()
            self.assertFalse(edits_file.exists())

            # Flight director counter reset via artifactDirectoryPath UUID when conversationId omitted
            art_uuid = "11112222-3333-4444-8555-666677778888"
            art_path = str(brain_root / art_uuid)
            reset_flight_director_edits(art_uuid)
            for idx in range(4):
                check_flight_director_write_guard({
                    "role": "flight_director",
                    "artifactDirectoryPath": art_path,
                    "toolCall": {"name": "write_file", "args": {"TargetFile": f"src/g{idx}.py"}},
                })
            art_edits_file = state_dir / f"cockpit_direct_edits_{art_uuid}.json"
            self.assertTrue(art_edits_file.is_file())
            with patch("sys.stdin", io.StringIO(json.dumps({
                "artifactDirectoryPath": art_path,
                "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "agyis_builder"}},
            }))), patch("sys.stdout", new_callable=io.StringIO):
                anti_drift_main()
            self.assertFalse(art_edits_file.exists())



class TestCrosstalkRolePinningAndPrompts(unittest.TestCase):

    def test_turn0_crosstalk_role_markers_and_slash_command_exemption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "plan.md").write_text("# Plan", encoding="utf-8")
            state_dir = ws / "state"
            state_dir.mkdir()

            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                for raw_role, expected_macro in (
                    ("reviewer", "forensic_auditor"),
                    ("auditor", "forensic_auditor"),
                    ("investigator", "forensic_auditor"),
                    ("builder", "deep_execution"),
                    ("coordinator", "flight_director"),
                    ("planner", "flight_director"),
                ):
                    role, meta = role_pinning.classify_agent_role_details(
                        {"conversationId": f"cid-{raw_role}", "prompt": f"[CROSSTALK-ROLE: {raw_role}] fix bug /plan"},
                        workspace_dir=ws,
                    )
                    self.assertEqual(role, expected_macro)
                    self.assertEqual(meta["agent_name"], raw_role)

                resolved_role, exact_agent = role_lineage.resolve_hook_role_and_agent(
                    {"conversationId": "cid-lin-1", "prompt": "[CROSSTALK-ROLE: auditor] Check tests"},
                    conv_id="cid-lin-1",
                    state_dir=state_dir,
                )
                self.assertEqual(resolved_role, "forensic_auditor")
                self.assertEqual(exact_agent, "auditor")

                role_b, meta_b = role_pinning.classify_agent_role_details(
                    {
                        "conversationId": "cid-self-builder",
                        "typeName": "self",
                        "prompt": "[AGYIS-ROLE: builder] strictly read-only summary in body shouldn't mis-pin",
                    },
                    workspace_dir=ws,
                )
                self.assertEqual(role_b, "deep_execution")
                self.assertEqual(meta_b["agent_name"], "builder")
                self.assertIsNone(
                    drift_guards.check_auditor_write_block({
                        "conversationId": "cid-self-builder",
                        "typeName": "self",
                        "prompt": "[AGYIS-ROLE: builder] Edit code",
                        "toolCall": {"name": "edit_file", "args": {"Path": "harness/a.py"}},
                    })
                )
                for ro_role in ("reviewer", "auditor", "custodian", "planner", "coordinator"):
                    with self.subTest(role=ro_role):
                        blk = drift_guards.check_auditor_write_block({
                            "conversationId": f"cid-self-{ro_role}",
                            "agentName": "self",
                            "prompt": f"[AGYIS-ROLE: {ro_role}] Check PR",
                            "toolCall": {"name": "write_file", "args": {"Path": "harness/a.py"}},
                        })
                        self.assertIsNotNone(blk, f"Expected write block for TypeName=self [AGYIS-ROLE: {ro_role}]")
                        self.assertEqual(blk["decision"], "deny")
                res_ro_blk = drift_guards.check_auditor_write_block({
                    "conversationId": "cid-research-1",
                    "typeName": "research",
                    "toolCall": {"name": "write_file", "args": {"Path": "harness/a.py"}},
                })
                self.assertIsNotNone(res_ro_blk)
                self.assertEqual(res_ro_blk["decision"], "deny")

        self.assertNotIn("crosstalk", role_pinning.NATIVE_SYSTEM_SLASH_COMMANDS)
        self.assertFalse(role_pinning.is_native_slash_command("/crosstalk handoff"))
        advisory = role_prompts.build_compaction_advisory("flight_director", is_subagent=False, tokens=350_000, max_context_tokens=512_000)
        self.assertIn("/crosstalk", advisory)



class TestLineageAndHostIsolation(unittest.TestCase):
    """Verifies read_conversation_lineage(), strict host-DB isolation, and WAL-race fallbacks."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app_dir = self.root / "appdata"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.state_dir = self.root / "state"
        self.brain_dir.mkdir(parents=True)
        self.db_dir.mkdir(parents=True)
        self.state_dir.mkdir(parents=True)


    def tearDown(self) -> None:
        self._tmp.cleanup()


    def test_ephemeral_and_temp_state_isolation(self) -> None:
        fake_host = self.root / "fake_host"
        real_uuid = "f58b53fe-9644-4f7b-88c2-104f38e3f0fd"
        _rl_create_summaries_db(
            fake_host / "conversation_summaries.db",
            [
                ("default", "agyis_builder", "parent-1", 1),
                ("test", "agyis_builder", "parent-1", 1),
                ("conv_test", "agyis_builder", "parent-1", 1),
                ("test-123", "agyis_builder", "parent-1", 1),
                (real_uuid, "agyis_builder", "9bbbcf1e-cefe-4948-af78-c7224ed40592", 1),
            ],
        )

        with patch("harness.trajectory.lineage.get_app_data_dir_candidates", return_value=[fake_host]):
            for eph in ("", "default", "test", "conv_test", "test-123"):
                self.assertEqual(read_conversation_lineage(eph), (None, None, 0))

            # Temp AGYIS_HARNESS_STATE_DIR / AGYIS_HARNESS_STATE_DIR skips host candidates even for real UUIDs
            for env_key in ("AGYIS_HARNESS_STATE_DIR", "AGYIS_HARNESS_STATE_DIR"):
                with patch.dict(os.environ, {env_key: str(self.state_dir)}, clear=True):
                    self.assertEqual(read_conversation_lineage(real_uuid), (None, None, 0))

            # Explicit brain_dir / db_dir checks ONLY .parent and never leaks to host candidates
            isolated_brain = self.root / "isolated" / "brain"
            isolated_brain.mkdir(parents=True)
            self.assertEqual(read_conversation_lineage(real_uuid, brain_dir=isolated_brain), (None, None, 0))
            self.assertEqual(read_conversation_lineage(real_uuid, db_dir=self.root / "isolated" / "convs"), (None, None, 0))

            # Explicit app_data_dir works even for test-* IDs
            self.assertEqual(
                read_conversation_lineage("test-123", app_data_dir=fake_host),
                ("parent-1", "agyis_builder", 1),
            )

            # Env var precedence (AGYIS_APP_DATA_DIR overrides fake_host)
            env_app = self.root / "env_app"
            _rl_create_summaries_db(
                env_app / "conversation_summaries.db",
                [(real_uuid, "agyis_reviewer", "parent-env", 2)],
            )
            with patch.dict(os.environ, {"AGYIS_APP_DATA_DIR": str(env_app)}, clear=True):
                self.assertEqual(read_conversation_lineage(real_uuid), ("parent-env", "agyis_reviewer", 2))

            # Non-temp state dir with non-test UUID queries default candidates cleanly
            non_temp_state = Path.home() / ".cache" / "agyis_non_temp_probe"
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(non_temp_state)}, clear=True):
                self.assertEqual(
                    read_conversation_lineage(real_uuid),
                    ("9bbbcf1e-cefe-4948-af78-c7224ed40592", "agyis_builder", 1),
                )


    def test_minimal_db_schema_without_nesting_depth(self) -> None:
        cid = "aaaaaaaa-1111-4111-8111-111111111111"
        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [(cid, "agyis_custodian", "parent-0", 0)],
            with_depth=False,
        )
        self.assertEqual(read_conversation_lineage(cid, app_data_dir=self.app_dir), ("parent-0", "agyis_custodian", 1))


    def test_wal_race_metadata_transcript_and_parent_tail_fallbacks(self) -> None:
        parent_uuid = "9bbbcf1e-cefe-4948-af78-c7224ed40592"
        child_meta = "child-meta-001"
        c1_dir = self.brain_dir / child_meta
        c1_dir.mkdir(parents=True)
        (c1_dir / "metadata.json").write_text(
            json.dumps({"parentConversationId": parent_uuid, "agentName": "agyis_investigator", "nestingDepth": 1}),
            encoding="utf-8",
        )
        self.assertEqual(
            read_conversation_lineage(child_meta, brain_dir=self.brain_dir),
            (parent_uuid, "agyis_investigator", 1),
        )

        # Transcript [Message] sender fallback + parent tail extract_spawned_subagents lookup
        child_tx = "child-tx-002"
        c2_logs = self.brain_dir / child_tx / ".system_generated" / "logs"
        c2_logs.mkdir(parents=True)
        (c2_logs / "transcript_full.jsonl").write_text(
            "\n".join([
                json.dumps({
                    "step_index": 0,
                    "source": "SYSTEM_SDK",
                    "content": "The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE PINNING: FLIGHT DIRECTOR]",
                }),
                json.dumps({
                    "step_index": 1,
                    "source": "SYSTEM",
                    "content": f"[Message] timestamp=2026-11-26T10:00:00Z sender={parent_uuid} content=Fix bug",
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        p_logs = self.brain_dir / parent_uuid / ".system_generated" / "logs"
        p_logs.mkdir(parents=True)
        (p_logs / "transcript_full.jsonl").write_text(
            json.dumps({
                "step_index": 10,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "DeepCoder-1", "Role": "Worker"},
                        "result": {"conversationId": child_tx},
                    }
                ],
            }) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(
            read_conversation_lineage(child_tx, brain_dir=self.brain_dir),
            (parent_uuid, "DeepCoder-1", 1),
        )


    def test_ambient_run_command_and_explicit_null_cid_not_hijacked(self) -> None:
        caller_cid = "bc6243cc-7cf3-41fb-b3b7-fc27efa24c63"
        meta_run_cmd = json.dumps({
            "tool": {"conversationId": caller_cid, "toolCall": {"name": "run_command"}},
        })
        env_run = {
            "ANTIGRAVITY_CONVERSATION_ID": caller_cid,
            "ANTIGRAVITY_SOURCE_METADATA": meta_run_cmd,
        }
        with patch.dict(os.environ, env_run, clear=True):
            self.assertEqual(
                resolve_conv_and_brain({"initialNumSteps": 105, "tool_calls": ["edit_file"]})[0],
                "default",
            )
            self.assertEqual(
                resolve_conv_and_brain({"hookEventName": "PreToolUse", "toolCall": {"name": "edit_file"}})[0],
                "default",
            )
            self.assertEqual(
                resolve_conv_and_brain({"conversationId": None, "toolCall": {"name": "edit_file"}})[0],
                "default",
            )
            self.assertEqual(
                resolve_conv_and_brain({"conversation_id": None, "hookEventName": "PreToolUse"})[0],
                "default",
            )

        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": caller_cid}, clear=True):
            self.assertEqual(
                resolve_conv_and_brain({"conversationId": None, "toolCall": {"name": "edit_file"}})[0],
                "default",
            )
            self.assertEqual(resolve_conv_and_brain({"conversation_id": None})[0], "default")
            self.assertEqual(resolve_conv_and_brain({"initialNumSteps": 105})[0], caller_cid)


    def test_home_gemini_ambient_ignored_under_temp_isolation(self) -> None:
        fake_home = self.root / "fake_home"
        live_ag = fake_home / ".gemini" / "antigravity"
        live_brain = live_ag / "brain"
        real_uuid = "e1111111-2222-4333-8444-555555555555"
        _rl_create_summaries_db(
            live_ag / "conversation_summaries.db",
            [(real_uuid, "agyis_reviewer", "parent-host", 1)],
        )
        (live_brain / real_uuid / ".agyis").mkdir(parents=True)
        (live_brain / real_uuid / ".agyis" / "session_role.json").write_text(
            json.dumps({"role": "forensic_auditor"}), encoding="utf-8",
        )

        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [(real_uuid, "agyis_builder", "parent-agyis", 1)],
        )
        (self.brain_dir / real_uuid).mkdir(parents=True)
        (self.brain_dir / real_uuid / "session_role.json").write_text(
            json.dumps({"role": "deep_execution"}), encoding="utf-8",
        )

        with patch.object(Path, "home", return_value=fake_home):
            env_host = {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(live_ag),
                "ANTIGRAVITY_BRAIN_DIR": str(live_brain),
            }
            with patch.dict(os.environ, env_host, clear=True):
                self.assertEqual(read_conversation_lineage(real_uuid), (None, None, 0))
                self.assertEqual(resolve_cid_state_dir(real_uuid), self.state_dir / "checkpoints" / real_uuid)
                self.assertIsNone(check_pillar_3_explicit_role({"conversationId": real_uuid}))

            env_agyis = {
                **env_host,
                "AGYIS_APP_DATA_DIR": str(self.app_dir),
            }
            with patch.dict(os.environ, env_agyis, clear=True):
                self.assertEqual(read_conversation_lineage(real_uuid), ("parent-agyis", "agyis_builder", 1))
                self.assertEqual(resolve_cid_state_dir(real_uuid), self.brain_dir / real_uuid / ".agyis")
                self.assertEqual(
                    check_pillar_3_explicit_role({"conversationId": real_uuid}),
                    ROLE_DEEP_EXECUTION,
                )

            env_custom_ag = {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
            }
            with patch.dict(os.environ, env_custom_ag, clear=True):
                self.assertEqual(read_conversation_lineage(real_uuid), ("parent-agyis", "agyis_builder", 1))
                self.assertEqual(resolve_cid_state_dir(real_uuid), self.brain_dir / real_uuid / ".agyis")

            tmp_art = self.root / "brain" / real_uuid
            self.assertEqual(
                _collect_search_paths({"cwd": str(Path.cwd()), "artifactDirectoryPath": str(tmp_art)}, include_cwd=False),
                [Path.cwd(), tmp_art],
            )
            self.assertEqual(
                _collect_search_paths({"artifactDirectoryPath": str(tmp_art)}, include_cwd=False),
                [tmp_art],
            )
            self.assertEqual(
                _collect_search_paths({"artifactDirectoryPath": str(tmp_art)}, include_cwd=True),
                [tmp_art, Path.cwd()],
            )


    def test_fallback_brain_lineage_ignores_planner_prose_allows_system_lines(self) -> None:
        cid_prose = "tx-prose-001"
        p1 = self.brain_dir / cid_prose / ".system_generated" / "logs"
        p1.mkdir(parents=True)
        (p1 / "transcript_full.jsonl").write_text(
            "\n".join([
                json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Inspect role: agyis_reviewer"}),
                json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "You are agyis_builder"}),
            ]) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(read_conversation_lineage(cid_prose, brain_dir=self.brain_dir), (None, None, 0))

        cid_sys = "tx-sys-002"
        p2 = self.brain_dir / cid_sys / ".system_generated" / "logs"
        p2.mkdir(parents=True)
        (p2 / "transcript_full.jsonl").write_text(
            "\n".join([
                json.dumps({"step_index": 0, "type": "PLANNER_RESPONSE", "content": "You are agyis_builder"}),
                json.dumps({"step_index": 1, "source": "SYSTEM", "content": "You are agyis_investigator"}),
            ]) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(read_conversation_lineage(cid_sys, brain_dir=self.brain_dir), (None, "agyis_investigator", 0))



class TestRoleNormalizationAndTurnZeroPinning(unittest.TestCase):
    """Verifies Turn-0 subagent pinning, sticky self-healing, and root plan isolation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app_dir = self.root / "appdata"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.ws_dir = self.root / "ws"
        self.state_dir = self.root / "state"
        for d in (self.brain_dir, self.db_dir, self.ws_dir, self.state_dir):
            d.mkdir(parents=True)


    def tearDown(self) -> None:
        self._tmp.cleanup()


    def test_normalize_role_str_precedence_and_custom_names(self) -> None:
        cases = {
            "agyis_builder": ROLE_DEEP_EXECUTION,
            "agyis_custodian": ROLE_DEEP_EXECUTION,
            "agyis_architect": ROLE_DEEP_EXECUTION,
            "agyis_reviewer": ROLE_FORENSIC_AUDITOR,
            "agyis_auditor": ROLE_FORENSIC_AUDITOR,
            "agyis_investigator": ROLE_FORENSIC_AUDITOR,
            "agyis_planner": ROLE_FLIGHT_DIRECTOR,
            "agyis_coordinator": ROLE_FLIGHT_DIRECTOR,
            "DeepCoder-1": ROLE_DEEP_EXECUTION,
            "teamwork-3_worker": ROLE_DEEP_EXECUTION,
            "flight036-fixer-1": ROLE_DEEP_EXECUTION,
            "fix-trajectory": ROLE_DEEP_EXECUTION,
            "audit-1": ROLE_FORENSIC_AUDITOR,
            "teamwork-2_challenger": ROLE_FORENSIC_AUDITOR,
            "teamwork-1_explorer": ROLE_FORENSIC_AUDITOR,
            "researcher": ROLE_FORENSIC_AUDITOR,
            "flight": ROLE_FLIGHT_DIRECTOR,
            "self": None,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_role_str(raw), expected)


    def test_turn_zero_subagent_pinning_and_self_fallback(self) -> None:
        parent_uuid = "9bbbcf1e-cefe-4948-af78-c7224ed40592"
        agents = [
            ("11111111-aaaa-4aaa-8aaa-000000000001", "agyis_builder", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
            ("11111111-aaaa-4aaa-8aaa-000000000002", "agyis_custodian", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
            ("11111111-aaaa-4aaa-8aaa-000000000003", "agyis_reviewer", ROLE_FORENSIC_AUDITOR, "[AGYIS:ROLE role=forensic_auditor"),
            ("11111111-aaaa-4aaa-8aaa-000000000004", "agyis_investigator", ROLE_FORENSIC_AUDITOR, "[AGYIS:ROLE role=forensic_auditor"),
            ("11111111-aaaa-4aaa-8aaa-000000000005", "agyis_auditor", ROLE_FORENSIC_AUDITOR, "[AGYIS:ROLE role=forensic_auditor"),
            ("11111111-aaaa-4aaa-8aaa-000000000006", "agyis_planner", ROLE_FLIGHT_DIRECTOR, "[AGYIS:ROLE role=flight_director"),
            ("11111111-aaaa-4aaa-8aaa-000000000007", "DeepCoder-1", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
            ("11111111-aaaa-4aaa-8aaa-000000000008", "teamwork-3_worker", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
            ("11111111-aaaa-4aaa-8aaa-000000000009", "flight036-fixer-1", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
            ("11111111-aaaa-4aaa-8aaa-000000000010", "audit-1", ROLE_FORENSIC_AUDITOR, "[AGYIS:ROLE role=forensic_auditor"),
            ("11111111-aaaa-4aaa-8aaa-000000000011", "teamwork-2_challenger", ROLE_FORENSIC_AUDITOR, "[AGYIS:ROLE role=forensic_auditor"),
            ("11111111-aaaa-4aaa-8aaa-000000000012", "self", ROLE_DEEP_EXECUTION, "[AGYIS:ROLE role=deep_execution"),
        ]
        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [(cid, agent, parent_uuid, 1) for cid, agent, _, _ in agents],
        )
        # Seed root workspace plan declaring flight_director; child subagents must NEVER bleed it
        art_dir = self.ws_dir / ".agents" / "artifacts"
        art_dir.mkdir(parents=True)
        (art_dir / "implementation_plan.md").write_text("**Role**: flight_director\n", encoding="utf-8")
        (art_dir / "plan.json").write_text(json.dumps({"role": "flight_director"}), encoding="utf-8")

        env = {
            "HOME": str(self.root),
            "USERPROFILE": str(self.root),
            "AGYIS_APP_DATA_DIR": str(self.app_dir),
            "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
        }
        with patch.dict(os.environ, env, clear=True):
            for cid, agent, expected_role, expected_header in agents:
                with self.subTest(agent=agent):
                    (self.brain_dir / cid).mkdir(parents=True, exist_ok=True)
                    res = evaluate_pre_invocation(
                        {"conversationId": cid, "initialNumSteps": 0},
                        db_dir=self.db_dir,
                        workspace_dir=self.ws_dir,
                    )
                    msgs = [s["systemMessage"]["systemMessage"] for s in res.get("injectSteps", [])]
                    if agent == "self":
                        # Empty Step-0 child_fallback defers pinning and writes .role_prompt_<cid>.json
                        self.assertEqual(msgs, [])
                        self.assertIsNone(load_sticky_role_state(self.brain_dir / cid / ".agyis", cid))
                        rp_path = self.brain_dir / cid / ".agyis" / f".role_prompt_{cid}.json"
                        self.assertTrue(rp_path.is_file())
                        rp = json.loads(rp_path.read_text(encoding="utf-8"))
                        self.assertTrue(rp["deferred"])
                        self.assertFalse(rp["pinned_prompt_emitted"])

                        # Turn 1 with explicit [AGYIS-ROLE: builder] resolves and emits pin once (plain prose stays silent)
                        res_t1_plain = evaluate_pre_invocation(
                            {"conversationId": cid, "initialNumSteps": 1, "prompt": "Implement the fix"},
                            db_dir=self.db_dir,
                            workspace_dir=self.ws_dir,
                        )
                        self.assertEqual(res_t1_plain, {"injectSteps": []})

                        res_t1 = evaluate_pre_invocation(
                            {"conversationId": cid, "initialNumSteps": 1, "prompt": "[AGYIS-ROLE: builder] Implement the fix"},
                            db_dir=self.db_dir,
                            workspace_dir=self.ws_dir,
                        )
                        msgs_t1 = [s["systemMessage"]["systemMessage"] for s in res_t1.get("injectSteps", [])]
                        self.assertEqual(len(msgs_t1), 1)
                        self.assertIn(expected_header, msgs_t1[0])
                        sticky = load_sticky_role_state(self.brain_dir / cid / ".agyis", cid)
                        self.assertIsNotNone(sticky)
                        assert sticky is not None
                        self.assertEqual(sticky["role"], expected_role)
                        self.assertEqual(sticky["agent_name"], "builder")
                        self.assertEqual(sticky["parent_conversation_id"], parent_uuid)
                        self.assertFalse(sticky["is_fallback"])
                    else:
                        self.assertTrue(msgs)
                        self.assertIn(expected_header, msgs[0])
                        sticky = load_sticky_role_state(self.brain_dir / cid / ".agyis", cid)
                        self.assertIsNotNone(sticky)
                        assert sticky is not None
                        self.assertEqual(sticky["role"], expected_role)
                        self.assertEqual(sticky["agent_name"], agent)
                        self.assertEqual(sticky["parent_conversation_id"], parent_uuid)
                        self.assertFalse(sticky["is_fallback"])


    def test_poisoned_sticky_state_self_heals_from_lineage_and_wal_lag(self) -> None:
        parent_uuid = "9bbbcf1e-cefe-4948-af78-c7224ed40592"
        inv_cid = "450616c1-591b-4971-a8ed-b9426a767612"
        wal_cid = "55555555-bbbb-4bbb-8bbb-000000000001"
        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [(inv_cid, "agyis_investigator", parent_uuid, 1)],
        )
        for cid in (inv_cid, wal_cid):
            agyis_dir = self.brain_dir / cid / ".agyis"
            agyis_dir.mkdir(parents=True, exist_ok=True)
            (agyis_dir / f"role_state_{cid}.json").write_text(
                json.dumps({"conversation_id": cid, "checkpoint": 0, "role": ROLE_FLIGHT_DIRECTOR, "pinned_at": 1.0}),
                encoding="utf-8",
            )
        # WAL-lag session has parent metadata in .metadata, no DB row yet
        (self.brain_dir / wal_cid / ".metadata").write_text(
            json.dumps({"parentConversationId": parent_uuid}),
            encoding="utf-8",
        )

        env = {"HOME": str(self.root), "USERPROFILE": str(self.root), "AGYIS_APP_DATA_DIR": str(self.app_dir), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        with patch.dict(os.environ, env, clear=True):
            # Step 60 emits zero periodic cadence re-anchor, while poisoned sticky state still self-heals from lineage
            res_inv = evaluate_pre_invocation(
                {"conversationId": inv_cid, "initialNumSteps": 60},
                db_dir=self.db_dir,
                workspace_dir=self.ws_dir,
            )
            self.assertEqual(res_inv, {"injectSteps": []})
            healed = load_sticky_role_state(self.brain_dir / inv_cid / ".agyis", inv_cid)
            assert healed is not None
            self.assertEqual(healed["role"], ROLE_FORENSIC_AUDITOR)
            self.assertEqual(healed["agent_name"], "agyis_investigator")
            self.assertEqual(healed["source"], "lineage")
            self.assertFalse(healed["is_fallback"])

            # WAL-lag child must discard poisoned flight_director sticky and self-heal to deep_execution silently
            res_wal = evaluate_pre_invocation(
                {"conversationId": wal_cid, "initialNumSteps": 40},
                db_dir=self.db_dir,
                workspace_dir=self.ws_dir,
            )
            self.assertEqual(res_wal, {"injectSteps": []})
            healed_wal = load_sticky_role_state(self.brain_dir / wal_cid / ".agyis", wal_cid)
            assert healed_wal is not None
            self.assertEqual(healed_wal["role"], ROLE_DEEP_EXECUTION)
            self.assertTrue(healed_wal["is_fallback"])


    def test_step_101_subagent_prompt_extraction_and_reviewer_keywords(self) -> None:
        self.assertTrue(_is_sdk_injection_text("The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE PINNING: X]"))
        self.assertTrue(_is_sdk_injection_text("[AGYIS SUBAGENT CONTEXT CONTINUITY: DEEP_EXECUTION]"))
        self.assertTrue(_is_sdk_injection_text("[AGYIS SYSTEM DIRECTIVE: COMPACTION IMMINENT]"))
        self.assertFalse(_is_sdk_injection_text("[Message] sender=123 content=Review diff"))

        cid = "subagent-101-prompt-test"
        db_path = self.db_dir / f"{cid}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT, step_payload BLOB)")
        conn.execute(
            "INSERT INTO steps VALUES (0, 101, ?, ?)",
            (
                json.dumps({"source": "SYSTEM_SDK"}),
                _rl_pb_bytes(1, b"The following system message was injected by a PreInvocation hook:\n[AGYIS ROLE PINNING: FLIGHT DIRECTOR]"),
            ),
        )
        conn.execute(
            "INSERT INTO steps VALUES (1, 101, ?, ?)",
            (
                json.dumps({"source": "SYSTEM"}),
                _rl_pb_bytes(1, b"[Message] timestamp=2026-11-26T10:00:00Z sender=9bbbcf1e content=Perform a Hammer code review and verify fix"),
            ),
        )
        conn.execute(
            "INSERT INTO steps VALUES (2, 101, ?, ?)",
            (
                json.dumps({"source": "SYSTEM"}),
                _rl_pb_bytes(1, b"Message from Parent Agent: Run root cause analysis (RCA) to patch regression"),
            ),
        )
        conn.commit()
        conn.close()

        metrics = read_db_trajectory_state(cid, db_dir=self.db_dir)
        self.assertIn("[Message]", metrics.turn0_prompt)
        self.assertIn("Message from Parent Agent", metrics.latest_user_prompt)
        self.assertNotIn("PreInvocation hook", metrics.turn0_prompt)
        # Wave 0: plain review/RCA prose never triggers Pillar 1; explicit [AGYIS-ROLE: reviewer] activates
        self.assertIsNone(check_pillar_1_intent({}, conversation_id=cid, db_dir=self.db_dir))
        self.assertEqual(
            check_pillar_1_intent({"prompt": "[AGYIS-ROLE: reviewer] Perform a Hammer code review"}, conversation_id=cid, db_dir=self.db_dir),
            ROLE_FORENSIC_AUDITOR,
        )


    def test_role_lineage_state_dir_and_env_cid_resolution(self) -> None:
        cid_cust = "cust-lineage-uuid-001"
        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [(cid_cust, "agyis_custodian", "parent-9", 1)],
        )
        # Poison sticky file must be ignored in favor of conversation_summaries.db lineage
        (self.state_dir / f"role_state_{cid_cust}.json").write_text(
            json.dumps({"conversation_id": cid_cust, "checkpoint": 0, "role": ROLE_FLIGHT_DIRECTOR}),
            encoding="utf-8",
        )
        with patch.dict(
            os.environ,
            {"HOME": str(self.root), "USERPROFILE": str(self.root), "AGYIS_APP_DATA_DIR": str(self.app_dir), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)},
            clear=True,
        ):
            self.assertEqual(
                resolve_hook_role_and_agent({"conversationId": cid_cust}, state_dir=self.state_dir),
                (ROLE_DEEP_EXECUTION, "agyis_custodian"),
            )
            self.assertEqual(
                resolve_hook_role_and_agent({"role": "agyis_investigator"}),
                (ROLE_FORENSIC_AUDITOR, "agyis_investigator"),
            )
            self.assertEqual(resolve_cid_state_dir(cid_cust), self.state_dir / "checkpoints" / cid_cust)
            self.assertTrue(has_parent_conversation(cid_cust, {}, brain_dir=self.brain_dir))

        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "env-fallback-cid"}, clear=True):
            self.assertEqual(resolve_conv_and_brain({})[0], "env-fallback-cid")


    def test_wrapper_db_lineage_defers_to_sticky_state_and_write_guard(self) -> None:
        parent_uuid = "9bbbcf1e-cefe-4948-af78-c7224ed40592"
        cid_cust = "22222222-cccc-4ccc-8ccc-000000000001"
        cid_inv = "22222222-cccc-4ccc-8ccc-000000000002"
        cid_plan = "22222222-cccc-4ccc-8ccc-000000000003"
        cid_res_plain = "22222222-cccc-4ccc-8ccc-000000000004"
        cid_self_plain = "22222222-cccc-4ccc-8ccc-000000000005"

        _rl_create_summaries_db(
            self.app_dir / "conversation_summaries.db",
            [
                (cid_cust, "self", parent_uuid, 1),
                (cid_inv, "self", parent_uuid, 1),
                (cid_plan, "research", parent_uuid, 1),
                (cid_res_plain, "research", parent_uuid, 1),
                (cid_self_plain, "self", parent_uuid, 1),
            ],
        )

        for cid, s_role, s_agent in (
            (cid_cust, ROLE_DEEP_EXECUTION, "custodian"),
            (cid_inv, ROLE_FORENSIC_AUDITOR, "investigator"),
            (cid_plan, ROLE_FLIGHT_DIRECTOR, "planner"),
        ):
            sdir = self.brain_dir / cid / ".agyis"
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / f"role_state_{cid}.json").write_text(
                json.dumps({"conversation_id": cid, "checkpoint": 0, "role": s_role, "agent_name": s_agent}),
                encoding="utf-8",
            )
        (self.brain_dir / cid_res_plain).mkdir(parents=True, exist_ok=True)
        (self.brain_dir / cid_self_plain).mkdir(parents=True, exist_ok=True)

        env = {"HOME": str(self.root), "USERPROFILE": str(self.root), "AGYIS_APP_DATA_DIR": str(self.app_dir), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(resolve_hook_role_and_agent({"conversationId": cid_cust}), (ROLE_DEEP_EXECUTION, "custodian"))
            self.assertEqual(resolve_hook_role_and_agent({"conversationId": cid_inv}), (ROLE_FORENSIC_AUDITOR, "investigator"))
            self.assertEqual(resolve_hook_role_and_agent({"conversationId": cid_plan}), (ROLE_FLIGHT_DIRECTOR, "planner"))
            self.assertEqual(resolve_hook_role_and_agent({"conversationId": cid_res_plain}), (ROLE_FORENSIC_AUDITOR, "research"))
            self.assertEqual(resolve_hook_role_and_agent({"conversationId": cid_self_plain}), (ROLE_DEEP_EXECUTION, "self"))

            cust_block = check_auditor_write_block({
                "conversationId": cid_cust,
                "toolCall": {"name": "edit_file", "args": {"Path": "harness/cli.py"}},
            })
            self.assertIsNotNone(cust_block)
            assert cust_block is not None
            self.assertEqual(cust_block["decision"], "deny")
            self.assertIn("Custodian Invariant", cust_block["reason"])

            inv_block = check_auditor_write_block({
                "conversationId": cid_inv,
                "toolCall": {"name": "edit_file", "args": {"Path": "harness/cli.py"}},
            })
            self.assertIsNotNone(inv_block)
            assert inv_block is not None
            self.assertEqual(inv_block["decision"], "deny")
            self.assertIn("Investigator Invariant", inv_block["reason"])
            self.assertIsNone(
                check_auditor_write_block({
                    "conversationId": cid_inv,
                    "toolCall": {"name": "edit_file", "args": {"Path": "scratch/notes.py"}},
                })
            )

            plan_block = check_auditor_write_block({
                "conversationId": cid_plan,
                "toolCall": {"name": "edit_file", "args": {"Path": "harness/cli.py"}},
            })
            self.assertIsNotNone(plan_block)
            assert plan_block is not None
            self.assertEqual(plan_block["decision"], "deny")
            self.assertIn("planner is artifact-only", plan_block["reason"])
            self.assertIsNone(
                check_auditor_write_block({
                    "conversationId": cid_plan,
                    "toolCall": {"name": "write_file", "args": {"Path": ".agents/artifacts/plan.md"}},
                })
            )

            res_block = check_auditor_write_block({
                "conversationId": cid_res_plain,
                "toolCall": {"name": "edit_file", "args": {"Path": "harness/cli.py"}},
            })
            self.assertIsNotNone(res_block)
            assert res_block is not None
            self.assertEqual(res_block["decision"], "deny")
            self.assertIn("Auditor Invariant", res_block["reason"])

            self.assertIsNone(
                check_auditor_write_block({
                    "conversationId": cid_self_plain,
                    "toolCall": {"name": "edit_file", "args": {"Path": "harness/cli.py"}},
                })
            )


if __name__ == "__main__":
    unittest.main()
