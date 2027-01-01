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


if __name__ == "__main__":
    unittest.main()
