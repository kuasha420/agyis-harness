# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Regression Suite for #173 Subagent Parent-Cycle (2-Cycle) Prevention.

Verifies:
1. `extract_spawned_subagents` excludes `send_message` and enforces chronological spawn-tool guards.
2. `read_conversation_lineage` treats `conversation_summaries` NULL/empty parent rows as authoritative
   roots and blocks early subagent reply inversion across `_MESSAGE_SENDER_RE` and recent-parent scans.
3. `upsert_session_telemetry` & `update_richer_existing_metadata` overwrite corrupted cycle/self
   `parent_conversation_id` values on re-extraction while preserving valid non-corrupt parents.
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from harness.telemetry.extractor import ensure_telemetry_schema, extract_session, upsert_session_telemetry
from harness.trajectory.lineage import read_conversation_lineage
from harness.trajectory.transcript_reader import extract_spawned_subagents


def _write_transcript(brain_dir: Path, cid: str, steps: list[dict]) -> Path:
    logs_dir = brain_dir / cid / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    t_path = logs_dir / "transcript_full.jsonl"
    t_path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return t_path


def _create_summaries_db(app_dir: Path, rows: list[tuple[str, str, str, int]]) -> Path:
    db_path = app_dir / "conversation_summaries.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE conversation_summaries ("
        "conversation_id TEXT PRIMARY KEY, agent_name TEXT, parent_conversation_id TEXT, "
        "nesting_depth INTEGER DEFAULT 0)"
    )
    conn.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    return db_path


class TestParentCycleRegression(unittest.TestCase):
    """Hermetic zero-mock tests preventing root<->child 2-cycle lineage corruption (#173)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app_dir = self.root / "appdata"
        self.brain_dir = self.app_dir / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extract_spawned_subagents_ignores_send_message_and_replies(self) -> None:
        root_cid = "aaaaaaaa-0000-4000-8000-000000000001"
        child_cid = "bbbbbbbb-0000-4000-8000-000000000002"
        peer_cid = "cccccccc-0000-4000-8000-000000000003"

        # Child replying to parent via send_message must NOT look like child spawned parent
        child_steps = [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "source": "SYSTEM",
                "content": f"[Message] timestamp=2026-12-15T10:00:00Z sender={root_cid} content=Do work",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {
                        "name": "send_message",
                        "args": {"Recipient": root_cid, "Message": "Done"},
                        "result": json.dumps({"status": "delivered", "conversationId": root_cid}),
                    }
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "content": json.dumps({"status": "sent", "conversation_id": root_cid}),
            },
        ]
        self.assertEqual(extract_spawned_subagents(child_steps, parent_cid=child_cid), {})

        # Chronological guard: prior spawn role cannot leak onto a subsequent send_message
        mixed_steps = [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "source": "SYSTEM",
                "content": f"[Message] timestamp=2026-12-15T10:00:00Z sender={peer_cid} content=Ping",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Builder"}},
                    {"name": "send_message", "args": {"Recipient": peer_cid, "Message": "Ack"}},
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "content": json.dumps({"status": "sent", "conversationId": peer_cid}),
            },
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Reviewer"}},
                ],
            },
            {
                "step_index": 4,
                "type": "GENERIC",
                "content": (
                    "Created At: 2026-12-15T10:00:05Z\n"
                    "Created the following subagent:\n"
                    + json.dumps({"conversationId": child_cid})
                ),
            },
        ]
        spawned = extract_spawned_subagents(mixed_steps, parent_cid=root_cid)
        self.assertEqual(spawned, {child_cid: "self"})
        self.assertNotIn(peer_cid, spawned)

    def test_early_subagent_reply_never_inverts_root_into_two_cycle(self) -> None:
        root_cid = "d564649c-4d2f-4dd3-94ef-d267ae95814a"
        child_cid = "12183b57-4786-4193-864d-7197275fd559"

        # Root starts with USER_EXPLICIT, spawns child, and receives an early [Message] reply in lines 0..4
        _write_transcript(
            self.brain_dir,
            root_cid,
            [
                {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>Ship fix</USER_REQUEST>"},
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {
                            "name": "invoke_subagent",
                            "args": {"TypeName": "self", "Role": "Builder"},
                            "result": {"conversationId": child_cid},
                        }
                    ],
                },
                {
                    "step_index": 2,
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "content": f"[Message] timestamp=2026-12-15T10:00:02Z sender={child_cid} content=Completed",
                },
            ],
        )
        _write_transcript(
            self.brain_dir,
            child_cid,
            [
                {
                    "step_index": 0,
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "content": f"[Message] timestamp=2026-12-15T10:00:01Z sender={root_cid} content=Build fix",
                },
                {
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "send_message", "args": {"Recipient": root_cid, "Message": "Completed"}}
                    ],
                },
            ],
        )

        # Even BEFORE conversation_summaries.db catches up (WAL lag), root stays root and child points to root
        self.assertEqual(read_conversation_lineage(root_cid, brain_dir=self.brain_dir), (None, None, 0))
        self.assertEqual(read_conversation_lineage(child_cid, brain_dir=self.brain_dir), (root_cid, "self", 1))

        # Once conversation_summaries.db has an authoritative root row (parent=''), fallback must not invent a parent
        _create_summaries_db(
            self.app_dir,
            [
                (root_cid, "", "", 0),
                (child_cid, "self", root_cid, 1),
            ],
        )
        self.assertEqual(read_conversation_lineage(root_cid, app_data_dir=self.app_dir), (None, None, 0))
        self.assertEqual(read_conversation_lineage(child_cid, app_data_dir=self.app_dir), (root_cid, "self", 1))

    def test_reextraction_overwrites_corrupted_cycle_parent_without_clobbering_valid_parent(self) -> None:
        root_cid = "e1111111-1111-4111-8111-111111111111"
        child_cid = "e2222222-2222-4222-8222-222222222222"
        valid_child = "e3333333-3333-4333-8333-333333333333"
        true_parent = "e4444444-4444-4444-8444-444444444444"

        root_t = _write_transcript(
            self.brain_dir,
            root_cid,
            [{"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-15T10:00:00Z", "content": "<USER_REQUEST>Root</USER_REQUEST>"}],
        )
        child_t = _write_transcript(
            self.brain_dir,
            child_cid,
            [{"step_index": 0, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": "2026-12-15T10:00:01Z", "content": f"[Message] sender={root_cid} content=Go"}],
        )
        _create_summaries_db(
            self.app_dir,
            [(root_cid, "", "", 0), (child_cid, "self", root_cid, 1)],
        )

        db_path = self.root / "telemetry.db"
        conn = sqlite3.connect(db_path)
        ensure_telemetry_schema(conn)

        # Seed a corrupted 2-cycle (root <-> child) and a valid non-corrupt child row
        for sid, pcid, tp in (
            (root_cid, child_cid, str(root_t)),
            (child_cid, root_cid, str(child_t)),
            (valid_child, true_parent, str(child_t)),
        ):
            upsert_session_telemetry(
                conn,
                {
                    "session_id": sid,
                    "total_steps": 5,
                    "model": "gemini-4-pro",
                    "source_kind": "transcript_full",
                    "transcript_path": tp,
                    "parent_conversation_id": pcid,
                    "is_subagent": 1,
                    "nesting_depth": 1,
                    "local_dirty": 0,
                },
                [], [], [],
            )
        conn.execute("UPDATE sessions SET local_dirty = 0")
        conn.commit()

        # Re-extract root at transcript_full rank: cycle must be cleared to (None, 0, 0) and marked dirty
        res = extract_session(root_t)
        self.assertIsNotNone(res)
        assert res is not None
        upsert_session_telemetry(conn, *res)

        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id = ?",
                (root_cid,),
            ).fetchone(),
            (None, 0, 0, 1),
        )
        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth "
                "FROM sessions WHERE session_id = ?",
                (child_cid,),
            ).fetchone(),
            (root_cid, 1, 1),
        )

        # Lower-rank update_richer_existing_metadata repairs self-cycle, yet preserves valid non-corrupt parent
        upsert_session_telemetry(
            conn,
            {
                "session_id": valid_child,
                "total_steps": 2,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": "unrelated-other",
                "is_subagent": 1,
                "nesting_depth": 1,
            },
            [], [], [],
        )
        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, local_dirty FROM sessions WHERE session_id = ?",
                (valid_child,),
            ).fetchone(),
            (true_parent, 0),
        )

        # Seed a self-cycle and confirm lower-rank update_richer_existing_metadata repairs it
        conn.execute(
            "UPDATE sessions SET parent_conversation_id = ?, is_subagent = 1, nesting_depth = 1, local_dirty = 0 "
            "WHERE session_id = ?",
            (valid_child, valid_child),
        )
        conn.commit()
        upsert_session_telemetry(
            conn,
            {
                "session_id": valid_child,
                "total_steps": 2,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": true_parent,
                "is_subagent": 1,
                "nesting_depth": 1,
            },
            [], [], [],
        )
        self.assertEqual(
            conn.execute(
                "SELECT parent_conversation_id, is_subagent, nesting_depth, local_dirty "
                "FROM sessions WHERE session_id = ?",
                (valid_child,),
            ).fetchone(),
            (true_parent, 1, 1, 1),
        )
        conn.close()

    def test_lasso_ancestor_cycle_and_lower_rank_null_guard(self) -> None:
        from harness.telemetry.extractor_steps import is_corrupted_parent

        root_cid = "f1111111-1111-4111-8111-111111111111"
        child1_cid = "f2222222-2222-4222-8222-222222222222"
        child2_cid = "f3333333-3333-4333-8333-333333333333"

        db_path = self.root / "lasso.db"
        conn = sqlite3.connect(db_path)
        ensure_telemetry_schema(conn)
        for sid, pcid in (
            (root_cid, child1_cid),
            (child1_cid, root_cid),
            (child2_cid, root_cid),
        ):
            upsert_session_telemetry(
                conn,
                {
                    "session_id": sid,
                    "total_steps": 4,
                    "model": "gemini-4-pro",
                    "source_kind": "transcript_full",
                    "parent_conversation_id": pcid,
                    "is_subagent": 1,
                    "nesting_depth": 1,
                },
                [], [], [],
            )
        conn.execute("UPDATE sessions SET local_dirty = 0")
        conn.commit()

        cur = conn.cursor()
        self.assertIs(is_corrupted_parent(cur, root_cid, None), False)
        self.assertIs(is_corrupted_parent(cur, root_cid, ""), True)
        self.assertIs(is_corrupted_parent(cur, root_cid, "   "), True)
        self.assertIs(is_corrupted_parent(cur, root_cid, root_cid), True)
        self.assertIs(is_corrupted_parent(cur, root_cid, child1_cid), True)
        self.assertIs(is_corrupted_parent(cur, child1_cid, root_cid), True)
        # Ancestor-only lasso (child2 -> root <-> child1) must NOT mark child2's valid parent corrupted
        self.assertIs(is_corrupted_parent(cur, child2_cid, root_cid), False)

        # Lower-rank merge on child2 preserves root; lower-rank merge with inc_parent=None on child1 does not wipe it
        upsert_session_telemetry(
            conn,
            {
                "session_id": child2_cid,
                "total_steps": 2,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": None,
                "is_subagent": 0,
                "nesting_depth": 0,
            },
            [], [], [],
        )
        upsert_session_telemetry(
            conn,
            {
                "session_id": child1_cid,
                "total_steps": 2,
                "model": "gemini-4-pro",
                "source_kind": "sqlite_db",
                "parent_conversation_id": None,
                "is_subagent": 0,
                "nesting_depth": 0,
            },
            [], [], [],
        )
        self.assertEqual(
            conn.execute("SELECT parent_conversation_id FROM sessions WHERE session_id = ?", (child2_cid,)).fetchone()[0],
            root_cid,
        )
        self.assertEqual(
            conn.execute("SELECT parent_conversation_id FROM sessions WHERE session_id = ?", (child1_cid,)).fetchone()[0],
            root_cid,
        )
        conn.close()

    def test_subagent_turn0_with_user_request_tag_still_resolves_parent(self) -> None:
        root_cid = "a1111111-1111-4111-8111-111111111111"
        sub_sys_cid = "a2222222-2222-4222-8222-222222222222"
        sub_ui_cid = "a3333333-3333-4333-8333-333333333333"

        _write_transcript(
            self.brain_dir,
            sub_sys_cid,
            [
                {
                    "step_index": 0,
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "content": (
                        f"[Message] timestamp=2026-12-15T10:00:00Z sender={root_cid} "
                        "content=<USER_REQUEST>Inspect logs</USER_REQUEST>"
                    ),
                }
            ],
        )
        _write_transcript(
            self.brain_dir,
            sub_ui_cid,
            [
                {
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "source": "SYSTEM",
                    "content": (
                        f"[Message] timestamp=2026-12-15T10:00:01Z sender={root_cid} "
                        "content=<USER_REQUEST>Run check</USER_REQUEST>"
                    ),
                }
            ],
        )
        self.assertEqual(read_conversation_lineage(sub_sys_cid, brain_dir=self.brain_dir), (root_cid, None, 1))
        self.assertEqual(read_conversation_lineage(sub_ui_cid, brain_dir=self.brain_dir), (root_cid, None, 1))

    def test_summaries_db_missing_row_and_workspace_cid_matching(self) -> None:
        from harness.trajectory.sqlite_reader import read_active_workspace_cid
        from harness.trajectory.workspace_cid import workspace_matches_text

        other_cid = "b1111111-1111-4111-8111-111111111111"
        root_cid = "b2222222-2222-4222-8222-222222222222"
        missing_child = "b3333333-3333-4333-8333-333333333333"

        # DB exists with only an unrelated session; missing_child must still fall back to brain transcript
        _create_summaries_db(self.app_dir, [(other_cid, "", "", 0)])
        _write_transcript(
            self.brain_dir,
            missing_child,
            [
                {
                    "step_index": 0,
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "content": f"[Message] timestamp=2026-12-15T10:00:00Z sender={root_cid} content=Work",
                }
            ],
        )
        self.assertEqual(
            read_conversation_lineage(missing_child, app_data_dir=self.app_dir),
            (root_cid, None, 1),
        )

        # metadata.json fallback inside brain_dir resolves parent & role cleanly
        meta_child = "b4444444-4444-4444-8444-444444444444"
        (self.brain_dir / meta_child).mkdir(parents=True, exist_ok=True)
        (self.brain_dir / meta_child / "metadata.json").write_text(
            json.dumps({"parentConversationId": root_cid, "agentName": "builder"}),
            encoding="utf-8",
        )
        self.assertEqual(
            read_conversation_lineage(meta_child, app_data_dir=self.app_dir),
            (root_cid, "builder", 1),
        )

        ws = self.root / "proj_ws"
        ws.mkdir()
        ws_uri = ws.resolve().as_uri()
        self.assertIs(workspace_matches_text("", str(ws.resolve()), ws_uri), False)
        self.assertIs(workspace_matches_text("unrelated", str(ws.resolve()), ws_uri), False)
        self.assertIs(workspace_matches_text(f"open {ws_uri}", str(ws.resolve()), ws_uri), True)

        conn = sqlite3.connect(self.app_dir / "conversation_summaries.db")
        conn.execute("ALTER TABLE conversation_summaries ADD COLUMN workspace_uris TEXT")
        conn.execute("UPDATE conversation_summaries SET workspace_uris = ? WHERE conversation_id = ?", (ws_uri, other_cid))
        conn.commit()
        conn.close()
        self.assertEqual(read_active_workspace_cid(ws, app_data_dir=self.app_dir), other_cid)


if __name__ == "__main__":
    unittest.main()
