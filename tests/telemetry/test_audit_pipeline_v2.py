# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Phase 1: Audit Pipeline v2 Batch Upgrade."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pytest

from harness.telemetry.extractor import (
    ensure_telemetry_schema,
    extract_session,
    upsert_session_telemetry,
)
from harness.telemetry.models import normalize_model
from harness.telemetry.schema import ensure_sync_columns, init_db
from harness.trajectory.health import infer_model_context_window
from harness.trajectory.lineage import read_conversation_lineage
from pipeline.analyze_failure_clusters import (
    analyze_model_failures_and_interventions,
    generate_markdown_report as generate_clusters_md,
)
from pipeline.classify_failures import (
    generate_markdown_report as generate_audit_md,
    run_classification_audit,
)

pytestmark = pytest.mark.unit


class TestAuditPipelineV2(unittest.TestCase):
    """Covers Gemini 4 normalization, lineage schema/extractor parity, and pipeline v2."""

    def test_gemini4_normalization_and_context_windows(self) -> None:
        for variant in ("gemini-4-pro", "gemini-4-flash", "gemini-4-ultra"):
            info = normalize_model(variant)
            self.assertEqual(info.family, "gemini-4")
            self.assertEqual(info.canonical_model, variant)
            self.assertEqual(info.context_window_tokens, 512_000)

        info_1m = normalize_model("gemini-4-pro-1m")
        self.assertEqual(info_1m.canonical_model, "gemini-4-pro")
        self.assertEqual(info_1m.context_window_tokens, 1_000_000)

        for model_name in (
            "gemini-4-pro",
            "gemini-4-flash",
            "gemini-4-ultra",
            "gemini-3.8-flash-tiered",
            "gemini-3.8-flash-high",
            "gemini-3.8-flash-n",
            "gemini-3.8-flash-k",
        ):
            self.assertEqual(infer_model_context_window(model_name), 512_000)
        self.assertEqual(infer_model_context_window("gemini-4-pro-1m"), 1_000_000)

    def test_lineage_schema_migration_and_non_clobbering_upsert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "telemetry.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    start_time TEXT, end_time TEXT, duration_seconds REAL,
                    total_steps INTEGER, model TEXT, workspace_path TEXT,
                    transcript_path TEXT, file_size_bytes INTEGER,
                    has_errors INTEGER, tool_call_count INTEGER,
                    tool_error_count INTEGER, intervention_count INTEGER,
                    origin_developer TEXT DEFAULT 'local',
                    remote_synced_at TEXT DEFAULT NULL
                );
                """
            )
            ensure_telemetry_schema(conn)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            self.assertTrue({"parent_conversation_id", "is_subagent", "nesting_depth"}.issubset(cols))
            idxs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
            self.assertIn("idx_sessions_parent", idxs)
            self.assertIn("idx_sessions_is_subagent", idxs)

            # Upsert with lineage, then re-upsert with missing lineage -> must not clobber
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "sub-1",
                    "total_steps": 5,
                    "model": "gemini-4-pro",
                    "parent_conversation_id": "root-1",
                    "is_subagent": 1,
                    "nesting_depth": 2,
                },
                [], [], [],
            )
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "sub-1",
                    "total_steps": 6,
                    "model": "gemini-4-pro",
                    "parent_conversation_id": None,
                    "is_subagent": 0,
                    "nesting_depth": 0,
                },
                [], [], [],
            )
            row = conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth FROM sessions WHERE session_id='sub-1'"
            ).fetchone()
            self.assertEqual(row, ("root-1", 1, 2))

            # Upsert lower-rank metadata into richer existing row (triggers update_richer_existing_metadata)
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "rich-sub",
                    "total_steps": 10,
                    "model": "gemini-4-pro",
                    "source_kind": "transcript_full",
                    "remote_synced_at": "2026-12-01T00:00:00Z",
                    "local_dirty": 0,
                    "parent_conversation_id": None,
                    "is_subagent": 0,
                    "nesting_depth": 0,
                },
                [], [], [],
            )
            conn.execute("UPDATE sessions SET local_dirty = 0 WHERE session_id = 'rich-sub'")
            conn.commit()
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "rich-sub",
                    "total_steps": 5,
                    "model": "gemini-4-pro",
                    "source_kind": "sqlite_db",
                    "parent_conversation_id": "root-rich",
                    "is_subagent": 1,
                    "nesting_depth": 2,
                },
                [], [], [],
            )
            r_row = conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id='rich-sub'"
            ).fetchone()
            self.assertEqual(r_row, ("root-rich", 1, 2, 1))

            # Re-enrich when parent_conversation_id is already set -> must not clobber or mark dirty
            conn.execute("UPDATE sessions SET local_dirty = 0 WHERE session_id = 'rich-sub'")
            conn.commit()
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "rich-sub",
                    "total_steps": 5,
                    "model": "gemini-4-pro",
                    "source_kind": "sqlite_db",
                    "parent_conversation_id": "other-root",
                    "is_subagent": 0,
                    "nesting_depth": 1,
                },
                [], [], [],
            )
            r_row2 = conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id='rich-sub'"
            ).fetchone()
            self.assertEqual(r_row2, ("root-rich", 1, 2, 0))

            # Reverse direction for _MAX_INT_COLS: 0 -> 1/2 must update on conflict
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "sub-grow",
                    "total_steps": 3,
                    "model": "gemini-4-pro",
                    "parent_conversation_id": None,
                    "is_subagent": 0,
                    "nesting_depth": 0,
                },
                [], [], [],
            )
            upsert_session_telemetry(
                conn,
                {
                    "session_id": "sub-grow",
                    "total_steps": 5,
                    "model": "gemini-4-pro",
                    "parent_conversation_id": "root-grow",
                    "is_subagent": 1,
                    "nesting_depth": 2,
                },
                [], [], [],
            )
            self.assertEqual(
                conn.execute(
                    "SELECT parent_conversation_id, is_subagent, nesting_depth "
                    "FROM sessions WHERE session_id='sub-grow'"
                ).fetchone(),
                ("root-grow", 1, 2),
            )
            conn.close()

    def test_conversation_parents_fallback_and_extractor_dedup_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            brain_dir = app_dir / "brain"
            app_dir.mkdir(parents=True)
            summaries_db = app_dir / "conversation_summaries.db"
            sconn = sqlite3.connect(summaries_db)
            sconn.executescript(
                """
                CREATE TABLE conversation_summaries (
                    conversation_id TEXT PRIMARY KEY,
                    parent_conversation_id TEXT
                );
                CREATE TABLE conversation_parents (
                    conversation_id TEXT PRIMARY KEY,
                    parent_id TEXT
                );
                INSERT INTO conversation_summaries VALUES ('sub-cid-1', NULL);
                INSERT INTO conversation_summaries VALUES ('sum-cid-1', 'root-from-summaries');
                INSERT INTO conversation_parents VALUES ('sub-cid-1', 'root-cid-1');
                """
            )
            sconn.commit()
            sconn.close()

            parent_cid, _, depth = read_conversation_lineage("sub-cid-1", brain_dir=brain_dir)
            self.assertEqual(parent_cid, "root-cid-1")
            self.assertEqual(depth, 1)

            sum_parent, _, sum_depth = read_conversation_lineage("sum-cid-1", brain_dir=brain_dir)
            self.assertEqual(sum_parent, "root-from-summaries")
            self.assertEqual(sum_depth, 1)

            # Harvester lineage checks: parent_cid with depth=0, depth=1 with parent_cid=None, and root (None, 0)
            from pipeline.harvest_conversations import extract_conversation_db

            sconn2 = sqlite3.connect(summaries_db)
            sconn2.execute("ALTER TABLE conversation_summaries ADD COLUMN nesting_depth INTEGER DEFAULT 0")
            sconn2.execute("INSERT INTO conversation_summaries VALUES ('h-sub-parent', 'root-h', 0)")
            sconn2.execute("INSERT INTO conversation_summaries VALUES ('h-sub-depth', NULL, 1)")
            sconn2.execute("INSERT INTO conversation_summaries VALUES ('h-root', NULL, 0)")
            sconn2.commit()
            sconn2.close()

            conv_dir = app_dir / "conversations"
            conv_dir.mkdir(parents=True)
            for h_id, exp_parent, exp_sub, exp_depth in (
                ("h-sub-parent", "root-h", 1, 0),
                ("h-sub-depth", None, 1, 1),
                ("h-root", None, 0, 0),
            ):
                cdb_path = conv_dir / f"{h_id}.db"
                cconn = sqlite3.connect(cdb_path)
                cconn.executescript(
                    """
                    CREATE TABLE steps (idx INTEGER, step_type INTEGER, status INTEGER,
                                        metadata BLOB, error_details BLOB, step_payload BLOB);
                    """
                )
                cconn.close()
                h_res = extract_conversation_db(cdb_path)
                self.assertIsNotNone(h_res)
                hs_row, _, _, _ = h_res
                self.assertEqual(hs_row["parent_conversation_id"], exp_parent)
                self.assertEqual(hs_row["is_subagent"], exp_sub)
                self.assertEqual(hs_row["nesting_depth"], exp_depth)

            # Missing parent_conversation_id in conversation_summaries must still fall back to conversation_parents
            bad_app = Path(tmp) / "bad_app"
            bad_app.mkdir(parents=True)
            bad_db = bad_app / "conversation_summaries.db"
            bconn = sqlite3.connect(bad_db)
            bconn.executescript(
                """
                CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY);
                CREATE TABLE conversation_parents (conversation_id TEXT PRIMARY KEY, parent_id TEXT);
                INSERT INTO conversation_parents VALUES ('orphan-cid', 'root-from-parents');
                """
            )
            bconn.close()
            self.assertEqual(
                read_conversation_lineage("orphan-cid", app_data_dir=bad_app),
                ("root-from-parents", None, 1),
            )

            # Transcript with duplicate step_index USER_INPUT entries
            log_dir = brain_dir / "sub-cid-1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            t_path = log_dir / "transcript.jsonl"
            steps = [
                {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "init"},
                {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "first steer"},
                {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "dup steer"},
                {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "ok"},
            ]
            t_path.write_text("\n".join(json.dumps(s) for s in steps), encoding="utf-8")

            res = extract_session(t_path)
            self.assertIsNotNone(res)
            s_row, step_rows, tool_rows, interv_rows = res
            self.assertEqual(s_row["parent_conversation_id"], "root-cid-1")
            self.assertEqual(s_row["is_subagent"], 1)
            self.assertEqual(s_row["nesting_depth"], 1)
            self.assertEqual(len(interv_rows), 1)
            self.assertEqual(s_row["intervention_count"], 1)

            tdb = Path(tmp) / "telemetry.db"
            tconn = sqlite3.connect(tdb)
            init_db(tconn)
            upsert_session_telemetry(tconn, s_row, step_rows, tool_rows, interv_rows)
            db_int_cnt = tconn.execute(
                "SELECT COUNT(*) FROM user_interventions WHERE session_id='sub-cid-1'"
            ).fetchone()[0]
            self.assertEqual(db_int_cnt, s_row["intervention_count"])
            tconn.close()

    def test_pipeline_v2_full_and_minimal_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            full_db = Path(tmp) / "full.db"
            conn = sqlite3.connect(full_db)
            ensure_telemetry_schema(conn)
            sessions_data = [
                ("s1", 5, "gemini-4-pro", None, 512_000, 3, 2, 1, None, 0, 0),
                ("s2", 250, "gemini-4-flash", None, 512_000, 2, 1, 1, "s1", 1, 1),
                ("s3", 600, "gemini-4-pro-1m", None, 1_000_000, 1, 0, 1, None, 0, 0),
                ("s4", 1100, "claude-opus-4-6", None, 256_000, 1, 0, 1, None, 0, 0),
                ("s5", 20, "Default", "gemini-4-ultra", 512_000, 0, 0, 0, None, 0, 0),
            ]
            for sid, steps, mod, mslug, mctx, tc_cnt, tc_err, icnt, pcid, is_sub, depth in sessions_data:
                conn.execute(
                    "INSERT INTO sessions (session_id, total_steps, model, model_slug, max_context_tokens, "
                    "tool_call_count, tool_error_count, intervention_count, parent_conversation_id, "
                    "is_subagent, nesting_depth) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sid, steps, mod, mslug, mctx, tc_cnt, tc_err, icnt, pcid, is_sub, depth),
                )
            conn.execute(
                "INSERT INTO tool_calls (session_id, step_index, tool_name, command_line, status, exit_code, command_category) "
                "VALUES ('s1', 1, 'run_command', 'rg foo bar', 'FAILED', 1, 'grep_search')"
            )
            conn.execute(
                "INSERT INTO tool_calls (session_id, step_index, tool_name, command_line, status, exit_code, command_category) "
                "VALUES ('s1', 2, 'run_command', 'pytest tests/', 'FAILED', 1, 'test_runner')"
            )
            conn.execute(
                "INSERT INTO tool_calls (session_id, step_index, tool_name, command_line, status, exit_code, command_category) "
                "VALUES ('s2', 1, 'run_command', 'git status || [ $? -eq 1 ]', 'FAILED', 1, 'git')"
            )
            conn.execute(
                "INSERT INTO user_interventions (session_id, step_index, prompt_text, preceding_tool_failed, intervention_type) "
                "VALUES ('s1', 3, 'wrong output', 1, 'DEFECT_CORRECTION')"
            )
            conn.execute(
                "INSERT INTO user_interventions (session_id, step_index, prompt_text, preceding_tool_failed, intervention_type) "
                "VALUES ('s2', 2, 'stuck in loop', 0, 'STALL_NUDGE')"
            )
            conn.execute(
                "INSERT INTO user_interventions (session_id, step_index, prompt_text, preceding_tool_failed, intervention_type) "
                "VALUES ('s3', 3, 'lgtm', 0, 'CONFIRMATION')"
            )
            conn.commit()
            conn.close()

            audit = run_classification_audit(full_db)
            self.assertEqual(audit["overview"]["total_tool_errors"], sum(t["fails"] for t in audit["tool_stats"]))
            self.assertEqual(audit["overview"]["benign_exit_1_count"], 2)
            self.assertEqual(audit["overview"]["adjusted_tool_errors"], 1)
            buckets = {d["bucket"] for d in audit["depth_stats"]}
            self.assertTrue({"1-10 steps", "201-499 steps", "500-999 steps", "1000+ steps"}.issubset(buckets))
            tiers = {s["tier"]: s for s in audit["scaled_horizon_stats"]}
            self.assertIn("512k", tiers)
            self.assertIn("1M", tiers)
            self.assertEqual(audit["lineage_split"]["root"]["sessions"], 4)
            self.assertEqual(audit["lineage_split"]["subagent"]["sessions"], 1)
            self.assertEqual(audit["intervention_breakdown"]["corrective_count"], 2)
            self.assertEqual(audit["intervention_breakdown"]["collaborative_count"], 1)

            md_path = Path(tmp) / "audit.md"
            generate_audit_md(audit, md_path)
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Output Safety Classifier Blocks", md_text)
            self.assertIn("Root vs. Subagent Lineage Split", md_text)

            clusters = analyze_model_failures_and_interventions(full_db)
            self.assertEqual(clusters["benign_exit_1_summary"]["benign_exit_1_count"], 2)
            self.assertEqual(clusters["summary"]["total_steering_interventions"], 2)
            self.assertEqual(clusters["lineage_split"]["subagent"]["sessions"], 1)
            canon_models = {m["canonical_model"] for m in clusters["canonical_model_profiles"]}
            self.assertIn("gemini-4-ultra", canon_models)
            cmd = generate_clusters_md(clusters)
            self.assertIn("## 6. Gemini 4 Canonical, Benign Exit-1 & Root-vs-Subagent Analysis", cmd)

            # Minimal legacy schema without optional columns
            min_db = Path(tmp) / "minimal.db"
            mconn = sqlite3.connect(min_db)
            mconn.executescript(
                """
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY, total_steps INTEGER, model TEXT,
                    workspace_path TEXT,
                    tool_call_count INTEGER, tool_error_count INTEGER, intervention_count INTEGER
                );
                CREATE TABLE tool_calls (
                    id INTEGER PRIMARY KEY, session_id TEXT, tool_name TEXT,
                    command_line TEXT, status TEXT, exit_code INTEGER,
                    error_snippet TEXT, is_loop_candidate INTEGER DEFAULT 0
                );
                CREATE TABLE user_interventions (
                    id INTEGER PRIMARY KEY, session_id TEXT, step_index INTEGER,
                    prompt_text TEXT, preceding_tool_failed INTEGER,
                    preceding_tool_name TEXT, preceding_error_snippet TEXT,
                    intervention_type TEXT
                );
                INSERT INTO sessions VALUES ('m1', 12, 'gemini-4-pro', '/tmp/ws', 1, 1, 0);
                INSERT INTO tool_calls VALUES (1, 'm1', 'run_command', 'grep x y', 'FAILED', 1, '', 0);
                """
            )
            mconn.close()

            min_audit = run_classification_audit(min_db)
            self.assertEqual(min_audit["overview"]["benign_exit_1_count"], 1)
            min_clusters = analyze_model_failures_and_interventions(min_db)
            self.assertEqual(min_clusters["benign_exit_1_summary"]["benign_exit_1_count"], 1)


if __name__ == "__main__":
    unittest.main()
