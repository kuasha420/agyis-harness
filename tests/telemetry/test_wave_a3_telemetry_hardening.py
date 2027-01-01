# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic regression tests for Wave A3 Telemetry Extraction, Lineage & Storage Parity (TEL-1, TEL-2, TEL-4).
Runs <1.0s offline with TemporaryDirectory and zero mocks.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.telemetry.extractor import (
    ensure_telemetry_schema,
    extract_session,
    upsert_session_telemetry,
)
from harness.telemetry.extractor_steps import is_corrupted_parent, read_projected_steps
from harness.telemetry.lineage_repair import (
    list_sessions_with_inherited_workspaces,
    main as lineage_repair_main,
    query_session_with_inherited_workspace,
    repair_parent_lineage,
    resolve_effective_workspace_path,
)
from harness.telemetry.sibling_db import read_sibling_gen_metadata
from pipeline.harvest_conversations import harvest_conversation_db
from server.storage import Storage

pytestmark = pytest.mark.unit


from tests.helpers.protobuf import pb_varint as _pb_varint


def _pb_bytes(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    out = bytearray()
    for num in (tag, len(payload)):
        while True:
            b = num & 0x7F
            num >>= 7
            if num:
                out.append(b | 0x80)
            else:
                out.append(b)
                break
    out.extend(payload)
    return bytes(out)


def _make_gen_blob(in_t: int, cache_t: int, out_t: int, thought_t: int, slug: str = "", disp: str = "") -> bytes:
    usage = _pb_varint(2, in_t) + _pb_varint(5, cache_t) + _pb_varint(9, thought_t) + _pb_varint(10, out_t)
    inner = _pb_bytes(4, usage)
    if slug:
        inner += _pb_bytes(19, slug.encode("utf-8"))
    if disp:
        inner += _pb_bytes(21, disp.encode("utf-8"))
    return _pb_bytes(1, inner)


class TestWaveA3SiblingAndTokenParity(unittest.TestCase):
    """TEL-1 & TEL-2: Unclipped streaming gen_metadata, step_index dedup, disjoint output/thought, downward overwrite."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tel1_streams_over_650_gen_metadata_and_1100_steps_newest_first(self) -> None:
        db_gen = self.root / "gen_660.db"
        conn = sqlite3.connect(db_gen)
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        rows = []
        for idx in range(660):
            slug = "legacy-old" if idx == 0 else ("gemini-4-neon" if idx == 659 else "")
            disp = "Legacy Old" if idx == 0 else ("Gemini 4 Neon" if idx == 659 else "")
            rows.append((idx, _make_gen_blob(10, 20, 3, 7, slug=slug, disp=disp)))
        conn.executemany("INSERT INTO gen_metadata VALUES (?, ?)", rows)
        conn.commit()
        conn.close()

        gm = read_sibling_gen_metadata(db_gen)
        self.assertEqual(gm["total_input_tokens"], 660 * 10)
        self.assertEqual(gm["total_cache_read_tokens"], 660 * 20)
        self.assertEqual(gm["total_output_tokens"], 660 * 3)
        self.assertEqual(gm["total_thought_tokens"], 660 * 7)
        self.assertEqual(gm["model_slug"], "gemini-4-neon")
        self.assertEqual(gm["model_display_name"], "Gemini 4 Neon")

        db_steps = self.root / "steps_1100.db"
        sconn = sqlite3.connect(db_steps)
        sconn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")
        s_rows = []
        for idx in range(1100):
            slug = "older-step-model" if idx == 0 else ("gemini-4-argon" if idx == 1099 else "")
            s_rows.append((idx, _make_gen_blob(2, 4, 1, 5, slug=slug)))
        sconn.executemany("INSERT INTO steps VALUES (?, ?)", s_rows)
        sconn.commit()
        sconn.close()

        sm = read_sibling_gen_metadata(db_steps)
        self.assertEqual(sm["total_input_tokens"], 1100 * 2)
        self.assertEqual(sm["total_cache_read_tokens"], 1100 * 4)
        self.assertEqual(sm["total_output_tokens"], 1100 * 1)
        self.assertEqual(sm["total_thought_tokens"], 1100 * 5)
        self.assertEqual(sm["model_slug"], "gemini-4-argon")

    def test_tel2_rewound_step_dedup_disjoint_gen_meta_and_downward_reharvest(self) -> None:
        app_dir = self.root / "antigravity"
        sid = "11111111-1111-4111-8111-111111111111"
        logs_dir = app_dir / "brain" / sid / ".system_generated" / "logs"
        conv_dir = app_dir / "conversations"
        logs_dir.mkdir(parents=True)
        conv_dir.mkdir(parents=True)

        t_path = logs_dir / "transcript_full.jsonl"
        rewound_steps = [
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-16T10:00:00Z", "content": "Run check"},
            {
                "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:00:01Z",
                "metadata": {"modelUsage": {"inputTokens": 100, "outputTokens": 900, "thoughtTokens": 50}},
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo stale"}}],
            },
            {
                "step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:00:02Z",
                "metadata": {"modelUsage": {"inputTokens": 120, "outputTokens": 850, "thoughtTokens": 60}},
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo latest"}}],
            },
            {"step_index": 2, "type": "TOOL_RESULT", "status": "DONE", "created_at": "2026-12-16T10:00:03Z", "content": "ok"},
        ]
        t_path.write_text("\n".join(json.dumps(s) for s in rewound_steps) + "\n", encoding="utf-8")

        projected = read_projected_steps(t_path)
        self.assertIsNotNone(projected)
        assert projected is not None
        self.assertEqual([s["raw_step_index"] for s in projected], [0, 1, 2])
        self.assertEqual(projected[1]["tools"][0][2], "echo latest")

        # Sibling DB has authoritative disjoint tokens: visible output=200 < conflated transcript 850, thought=650
        sib_db = conv_dir / f"{sid}.db"
        sconn = sqlite3.connect(sib_db)
        sconn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, error_details BLOB, step_payload BLOB)")
        sconn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        sconn.execute("INSERT INTO gen_metadata VALUES (0, ?)", (_make_gen_blob(120, 40, 200, 650, slug="gemini-4-pro"),))
        sconn.commit()
        sconn.close()

        extracted = extract_session(t_path)
        self.assertIsNotNone(extracted)
        assert extracted is not None
        s_row, st_rows, tc_rows, iv_rows = extracted
        self.assertEqual(s_row["total_steps"], 3)
        self.assertEqual(s_row["tool_call_count"], 1)
        self.assertEqual(tc_rows[0]["command_line"], "echo latest")
        self.assertEqual(s_row["total_input_tokens"], 120)
        self.assertEqual(s_row["total_cache_read_tokens"], 40)
        self.assertEqual(s_row["total_output_tokens"], 200)
        self.assertEqual(s_row["total_thought_tokens"], 650)

        # Downward overwrite on re-harvest (transcript_full inflated row -> corrected disjoint row, plus sqlite_db lower rank)
        telem_db = self.root / "telemetry.db"
        tconn = sqlite3.connect(telem_db)
        ensure_telemetry_schema(tconn)
        inflated_row = dict(s_row)
        inflated_row.update({
            "total_output_tokens": 900,
            "total_thought_tokens": 100,
            "remote_synced_at": "2026-12-16T11:00:00Z",
            "local_dirty": 0,
        })
        upsert_session_telemetry(tconn, inflated_row, st_rows, tc_rows, iv_rows)
        tconn.execute("UPDATE sessions SET local_dirty = 0, remote_synced_at = '2026-12-16T11:00:00Z' WHERE session_id = ?", (sid,))
        tconn.commit()

        # Re-harvest via same-rank transcript_full corrects downward & marks dirty
        upsert_session_telemetry(tconn, s_row, st_rows, tc_rows, iv_rows)
        got = tconn.execute(
            "SELECT total_output_tokens, total_thought_tokens, local_dirty, remote_synced_at FROM sessions WHERE session_id = ?",
            (sid,),
        ).fetchone()
        self.assertEqual(got, (200, 650, 1, None))

        # Re-inflate and verify lower-rank sqlite_db (harvest_conversation_db) also corrects downward, while None never clobbers
        tconn.execute("UPDATE sessions SET total_output_tokens = 950, local_dirty = 0 WHERE session_id = ?", (sid,))
        tconn.commit()
        tconn.close()

        harvest_conversation_db(sib_db, telem_db)
        tconn = sqlite3.connect(telem_db)
        self.assertEqual(
            tconn.execute("SELECT total_output_tokens, total_thought_tokens, local_dirty FROM sessions WHERE session_id = ?", (sid,)).fetchone(),
            (200, 650, 1),
        )
        # None token update never clobbers existing non-null counts
        upsert_session_telemetry(
            tconn,
            {"session_id": sid, "source_kind": "sqlite_db", "total_output_tokens": None, "total_thought_tokens": None},
            [], [], [],
        )
        self.assertEqual(
            tconn.execute("SELECT total_output_tokens, total_thought_tokens FROM sessions WHERE session_id = ?", (sid,)).fetchone(),
            (200, 650),
        )
        tconn.close()

        # Server Storage parity: non-stale re-harvest overwrites downward without None clobbering
        storage = Storage("sqlite:///:memory:")
        try:
            storage.upsert_batch(
                sessions=[{
                    "session_id": sid, "start_time": "2026-12-16T10:00:00Z", "end_time": "2026-12-16T10:00:03Z",
                    "total_steps": 3, "source_kind": "transcript_full",
                    "total_input_tokens": 120, "total_output_tokens": 950, "total_thought_tokens": 100,
                }],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            storage.upsert_batch(
                sessions=[{
                    "session_id": sid, "start_time": "2026-12-16T10:00:00Z", "end_time": "2026-12-16T10:00:03Z",
                    "total_steps": 3, "source_kind": "transcript_full",
                    "total_input_tokens": 120, "total_output_tokens": 200, "total_thought_tokens": 650,
                }],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            fetched = storage.fetch_delta(after_seq=0, all_developers=True)["sessions"][0]
            self.assertEqual(fetched["total_output_tokens"], 200)
            self.assertEqual(fetched["total_thought_tokens"], 650)

            # Unranked / lower-rank / NULL total_steps payload never regresses transcript_full tokens on hub
            storage.upsert_batch(
                sessions=[{
                    "session_id": sid, "start_time": "2026-12-16T10:00:00Z", "end_time": "2026-12-16T10:00:03Z",
                    "total_steps": 3, "source_kind": None,
                    "total_input_tokens": 1, "total_output_tokens": 1, "total_thought_tokens": 1,
                }],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            storage.upsert_batch(
                sessions=[{
                    "session_id": sid, "start_time": "2026-12-16T10:00:00Z", "end_time": "2026-12-16T10:00:03Z",
                    "total_steps": None, "source_kind": "transcript_full",
                    "total_input_tokens": 1, "total_output_tokens": 1, "total_thought_tokens": 1,
                }],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            after_guard = storage.fetch_delta(after_seq=0, all_developers=True)["sessions"][0]
            self.assertEqual(after_guard["total_output_tokens"], 200)
            self.assertEqual(after_guard["total_thought_tokens"], 650)
        finally:
            storage.close()

        # Unranked / transcript lower-rank sources do NOT regress transcript_full tokens locally
        tconn = sqlite3.connect(telem_db)
        for bad_sk, bad_tp in ((None, None), ("transcript", str(t_path.parent / "transcript.jsonl"))):
            upsert_session_telemetry(
                tconn,
                {
                    "session_id": sid, "source_kind": bad_sk, "transcript_path": bad_tp,
                    "total_input_tokens": 5, "total_output_tokens": 5, "total_thought_tokens": 5,
                },
                [], [], [],
            )
        self.assertEqual(
            tconn.execute("SELECT total_input_tokens, total_output_tokens, total_thought_tokens FROM sessions WHERE session_id = ?", (sid,)).fetchone(),
            (120, 200, 650),
        )
        tconn.close()

    def test_tel2_thinking_only_zero_output_corrects_inflated_rows_to_zero(self) -> None:
        app_dir = self.root / "ag_think"
        sid = "22222222-2222-4222-8222-222222222222"
        logs_dir = app_dir / "brain" / sid / ".system_generated" / "logs"
        conv_dir = app_dir / "conversations"
        logs_dir.mkdir(parents=True)
        conv_dir.mkdir(parents=True)

        t_path = logs_dir / "transcript_full.jsonl"
        t_path.write_text(
            json.dumps({
                "step_index": 0, "type": "PLANNER_RESPONSE", "created_at": "2026-12-16T10:00:00Z",
                "metadata": {"modelUsage": {"inputTokens": 0, "outputTokens": 1200, "thoughtTokens": 400}},
            }) + "\n",
            encoding="utf-8",
        )
        sib_db = conv_dir / f"{sid}.db"
        sconn = sqlite3.connect(sib_db)
        sconn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, metadata BLOB, error_details BLOB, step_payload BLOB)")
        sconn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        sconn.execute("INSERT INTO gen_metadata VALUES (0, ?)", (_make_gen_blob(0, 0, 0, 400, slug="gemini-4-pro"),))
        sconn.execute("INSERT INTO steps VALUES (0, 15, 3, ?, NULL, NULL)", (_make_gen_blob(999, 999, 999, 999),))
        sconn.commit()
        sconn.close()

        gm = read_sibling_gen_metadata(sib_db)
        self.assertEqual(gm["total_output_tokens"], 0)
        self.assertEqual(gm["total_thought_tokens"], 400)

        extracted = extract_session(t_path)
        self.assertIsNotNone(extracted)
        assert extracted is not None
        s_row, st_rows, tc_rows, iv_rows = extracted
        self.assertEqual(s_row["total_output_tokens"], 0)
        self.assertEqual(s_row["total_thought_tokens"], 400)

        telem_db = self.root / "think_telem.db"
        tconn = sqlite3.connect(telem_db)
        ensure_telemetry_schema(tconn)
        inflated = dict(s_row, total_output_tokens=1200, local_dirty=0, remote_synced_at="2026-12-16T11:00:00Z")
        upsert_session_telemetry(tconn, inflated, st_rows, tc_rows, iv_rows)
        tconn.execute("UPDATE sessions SET total_output_tokens = 1200, local_dirty = 0 WHERE session_id = ?", (sid,))
        tconn.commit()

        upsert_session_telemetry(tconn, s_row, st_rows, tc_rows, iv_rows)
        self.assertEqual(
            tconn.execute("SELECT total_output_tokens, local_dirty FROM sessions WHERE session_id = ?", (sid,)).fetchone(),
            (0, 1),
        )
        tconn.execute("UPDATE sessions SET total_output_tokens = 1200, local_dirty = 0 WHERE session_id = ?", (sid,))
        tconn.commit()
        tconn.close()

        harvest_conversation_db(sib_db, telem_db)
        tconn = sqlite3.connect(telem_db)
        self.assertEqual(
            tconn.execute("SELECT total_output_tokens, local_dirty FROM sessions WHERE session_id = ?", (sid,)).fetchone(),
            (0, 1),
        )
        tconn.close()

        storage = Storage("sqlite:///:memory:")
        try:
            storage.upsert_batch(
                sessions=[{"session_id": sid, "total_steps": 1, "source_kind": "transcript_full", "total_output_tokens": 1200, "total_thought_tokens": 100}],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            storage.upsert_batch(
                sessions=[{"session_id": sid, "total_steps": 1, "source_kind": "transcript_full", "total_output_tokens": 0, "total_thought_tokens": 400}],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            fetched = storage.fetch_delta(after_seq=0, all_developers=True)["sessions"][0]
            self.assertEqual(fetched["total_output_tokens"], 0)
            self.assertEqual(fetched["total_thought_tokens"], 400)
        finally:
            storage.close()


class TestWaveA3LineageAndWorkspaceInheritance(unittest.TestCase):
    """TEL-4: Parent-edge guards, recursive workspace inheritance (ingestion & query), and idempotent repair."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "telemetry.db"
        self.conn = sqlite3.connect(self.db_path)
        ensure_telemetry_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def test_parent_edge_guards_cycles_and_timestamp_inversions(self) -> None:
        root_id = "r1111111-1111-4111-8111-111111111111"
        child_id = "c2222222-2222-4222-8222-222222222222"

        # 1. Self-reference blocked on insert
        upsert_session_telemetry(
            self.conn,
            {"session_id": root_id, "start_time": "2026-12-16T10:00:00Z", "parent_conversation_id": root_id, "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, is_subagent, nesting_depth FROM sessions WHERE session_id = ?", (root_id,)).fetchone(),
            (None, 0, 0),
        )

        # 2. Parent strictly newer than child: if root(10:00) wrongly recorded child(10:05) as parent,
        # incoming child(10:05) -> root(10:00) clears inverted root->child and keeps valid child->root.
        upsert_session_telemetry(
            self.conn,
            {"session_id": root_id, "start_time": "2026-12-16T10:00:00Z", "parent_conversation_id": child_id, "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        upsert_session_telemetry(
            self.conn,
            {"session_id": child_id, "start_time": "2026-12-16T10:05:00Z", "parent_conversation_id": root_id, "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, is_subagent FROM sessions WHERE session_id = ?", (root_id,)).fetchone(),
            (None, 0),
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, is_subagent FROM sessions WHERE session_id = ?", (child_id,)).fetchone(),
            (root_id, 1),
        )

        # 3. Attempting to persist root -> child now is blocked (both timestamp-inverted and reverse-edge)
        upsert_session_telemetry(
            self.conn,
            {"session_id": root_id, "start_time": "2026-12-16T10:00:00Z", "parent_conversation_id": child_id, "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        self.assertIsNone(
            self.conn.execute("SELECT parent_conversation_id FROM sessions WHERE session_id = ?", (root_id,)).fetchone()[0]
        )

        # 4. Reverse edge with missing timestamps is blocked on insert (no COALESCE cycle)
        a_id, b_id = "a-notime", "b-notime"
        upsert_session_telemetry(self.conn, {"session_id": a_id, "parent_conversation_id": b_id, "is_subagent": 1}, [], [], [])
        upsert_session_telemetry(self.conn, {"session_id": b_id, "parent_conversation_id": a_id, "is_subagent": 1}, [], [], [])
        self.assertIsNone(
            self.conn.execute("SELECT parent_conversation_id FROM sessions WHERE session_id = ?", (b_id,)).fetchone()[0]
        )

        # 5. Legacy inverted pointer in DB cleared on re-harvest even when incoming parent is None (not kept by COALESCE)
        self.conn.execute(
            "UPDATE sessions SET parent_conversation_id = ?, is_subagent = 1, nesting_depth = 1 WHERE session_id = ?",
            (child_id, root_id),
        )
        self.conn.commit()
        self.assertTrue(is_corrupted_parent(self.conn.cursor(), root_id, child_id))
        upsert_session_telemetry(
            self.conn,
            {"session_id": root_id, "start_time": "2026-12-16T10:00:00Z", "parent_conversation_id": None, "is_subagent": 0, "nesting_depth": 0},
            [], [], [],
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, is_subagent, nesting_depth FROM sessions WHERE session_id = ?", (root_id,)).fetchone(),
            (None, 0, 0),
        )

    def test_recursive_workspace_inheritance_ingestion_and_queries(self) -> None:
        ws = "/home/dev/Dev/agyis-harness"
        # Out-of-order ingestion: grandchild & child arrive before root
        upsert_session_telemetry(
            self.conn,
            {"session_id": "grandchild", "start_time": "2026-12-16T10:02:00Z", "workspace_path": "", "parent_conversation_id": "child", "is_subagent": 1, "nesting_depth": 2},
            [], [], [],
        )
        upsert_session_telemetry(
            self.conn,
            {"session_id": "child", "start_time": "2026-12-16T10:01:00Z", "workspace_path": None, "parent_conversation_id": "root", "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        upsert_session_telemetry(
            self.conn,
            {"session_id": "root", "start_time": "2026-12-16T10:00:00Z", "workspace_path": ws},
            [], [], [],
        )
        self.assertEqual(
            self.conn.execute("SELECT workspace_path FROM sessions WHERE session_id = 'child'").fetchone()[0],
            ws,
        )
        self.assertEqual(
            self.conn.execute("SELECT workspace_path FROM sessions WHERE session_id = 'grandchild'").fetchone()[0],
            ws,
        )

        # Also verify sqlite_db enriching a NULL-workspace transcript_full root propagates down to descendants
        upsert_session_telemetry(
            self.conn,
            {"session_id": "rich-root", "start_time": "2026-12-16T10:00:00Z", "source_kind": "transcript_full", "workspace_path": None},
            [], [], [],
        )
        upsert_session_telemetry(
            self.conn,
            {"session_id": "rich-child", "start_time": "2026-12-16T10:01:00Z", "source_kind": "transcript_full", "workspace_path": None, "parent_conversation_id": "rich-root", "is_subagent": 1, "nesting_depth": 1},
            [], [], [],
        )
        upsert_session_telemetry(
            self.conn,
            {"session_id": "rich-root", "source_kind": "sqlite_db", "workspace_path": ws},
            [], [], [],
        )
        self.assertEqual(
            self.conn.execute("SELECT workspace_path FROM sessions WHERE session_id = 'rich-child'").fetchone()[0],
            ws,
        )

        # Query paths resolve NULL subagent workspace_path recursively with bounded hop depth
        # Verify propagate_workspace_to_descendants populates child workspace_slug alongside workspace_path
        from harness.telemetry.lineage_repair import propagate_workspace_to_descendants

        self.conn.execute("UPDATE sessions SET workspace_path = NULL, workspace_slug = NULL WHERE session_id IN ('child', 'grandchild')")
        self.conn.commit()
        propagated = propagate_workspace_to_descendants(self.conn.cursor(), "root", ws)
        self.assertGreaterEqual(propagated, 2)
        self.assertEqual(
            self.conn.execute("SELECT workspace_slug FROM sessions WHERE session_id = 'child'").fetchone()[0],
            Path(ws).name.lower(),
        )

        self.conn.execute("UPDATE sessions SET workspace_path = NULL WHERE session_id IN ('child', 'grandchild')")
        self.conn.commit()
        self.assertEqual(resolve_effective_workspace_path(self.conn, "grandchild", max_hops=4), ws)
        self.assertIsNone(resolve_effective_workspace_path(self.conn, "grandchild", max_hops=1))
        row_q = query_session_with_inherited_workspace(self.conn, "grandchild", max_hops=4)
        self.assertIsNotNone(row_q)
        assert row_q is not None
        self.assertEqual(row_q["workspace_path"], ws)
        listed = list_sessions_with_inherited_workspaces(self.conn, "ORDER BY session_id", max_hops=4)
        by_id = {r["session_id"]: r["workspace_path"] for r in listed}
        self.assertEqual(by_id["grandchild"], ws)
        self.assertEqual(by_id["child"], ws)

        # Server fetch_delta query parity
        storage = Storage("sqlite:///:memory:")
        try:
            storage.upsert_batch(
                sessions=[
                    {"session_id": "srv-root", "start_time": "2026-12-16T10:00:00Z", "workspace_path": ws, "total_steps": 1},
                    {"session_id": "srv-child", "start_time": "2026-12-16T10:01:00Z", "workspace_path": None, "parent_conversation_id": "srv-root", "is_subagent": 1, "nesting_depth": 1, "total_steps": 1},
                ],
                steps=[], tool_calls=[], user_interventions=[], requesting_user="alice",
            )
            delta = storage.fetch_delta(after_seq=0, all_developers=True)
            srv_by_id = {s["session_id"]: s["workspace_path"] for s in delta["sessions"]}
            self.assertEqual(srv_by_id["srv-child"], ws)
        finally:
            storage.close()

    def test_idempotent_repair_helper_and_cli(self) -> None:
        ws = "/home/dev/Dev/proj"
        # Seed inverted parent edge (older root -> newer child), cycle without timestamps, self-ref, and NULL child workspace
        self.conn.executemany(
            """
            INSERT INTO sessions (
                session_id, start_time, workspace_path, parent_conversation_id, is_subagent, nesting_depth, local_dirty
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("root-1", "2026-12-16T10:00:00Z", ws, "child-1", 1, 1, 0),
                ("child-1", "2026-12-16T10:05:00Z", None, "root-1", 1, 1, 0),
                ("grand-1", "2026-12-16T10:06:00Z", "", "child-1", 1, 2, 0),
                ("cyc-a", None, None, "cyc-b", 1, 1, 0),
                ("cyc-b", None, None, "cyc-a", 1, 1, 0),
                ("self-1", "2026-12-16T10:00:00Z", ws, "self-1", 1, 1, 0),
            ],
        )
        self.conn.commit()
        self.conn.close()
        self.conn = sqlite3.connect(self.db_path)

        dry = repair_parent_lineage(self.db_path, dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["inverted_or_corrupt_edges_found"], 3)
        self.assertEqual(dry["edges_cleared"], 0)
        self.assertEqual(dry["workspace_backfills_found"], 2)
        self.assertEqual(dry["workspace_backfills_applied"], 0)

        out_buf = io.StringIO()
        with patch("sys.stdout", out_buf):
            rc = lineage_repair_main(["--db", str(self.db_path), "--json"])
        self.assertEqual(rc, 0)
        applied = json.loads(out_buf.getvalue())
        self.assertEqual(applied["edges_cleared"], 3)
        self.assertEqual(applied["workspace_backfills_applied"], 2)

        # Verify repaired DB state
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, is_subagent, workspace_path FROM sessions WHERE session_id = 'root-1'").fetchone(),
            (None, 0, ws),
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, workspace_path FROM sessions WHERE session_id = 'child-1'").fetchone(),
            ("root-1", ws),
        )
        self.assertEqual(
            self.conn.execute("SELECT parent_conversation_id, workspace_path FROM sessions WHERE session_id = 'grand-1'").fetchone(),
            ("child-1", ws),
        )
        self.assertIsNone(
            self.conn.execute("SELECT parent_conversation_id FROM sessions WHERE session_id = 'self-1'").fetchone()[0]
        )

        # Second run is strictly idempotent
        second = repair_parent_lineage(self.db_path, dry_run=False)
        self.assertEqual(second["inverted_or_corrupt_edges_found"], 0)
        self.assertEqual(second["workspace_backfills_found"], 0)


if __name__ == "__main__":
    unittest.main()
