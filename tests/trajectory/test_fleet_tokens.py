# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit & CLI tests for `harness.trajectory.fleet_tokens` (Issue #171)."""

from __future__ import annotations

from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from harness import cli as harness_cli
from harness.trajectory.fleet_tokens import (
    analyze_conversation_tokens,
    analyze_fleet_tokens,
    discover_fleet_conversations,
    render_fleet_tokens_cli,
)


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint_field(fn: int, val: int) -> bytes:
    return _pb_varint((fn << 3) | 0) + _pb_varint(val)


def _pb_ld(fn: int, data: bytes) -> bytes:
    return _pb_varint((fn << 3) | 2) + _pb_varint(len(data)) + data


def _build_gen_blob(
    *,
    inp: int,
    cache: int,
    out: int,
    thought: int,
    model_slug: str = "gemini-4-hydrogen",
    tb_groups: tuple[tuple[int, int], ...] = (),
    tb_total: int = 0,
) -> bytes:
    usage_msg = (
        _pb_varint_field(2, inp)
        + (_pb_varint_field(5, cache) if cache > 0 else b"")
        + (_pb_varint_field(9, thought) if thought > 0 else b"")
        + (_pb_varint_field(10, out) if out > 0 else b"")
    )
    f1 = _pb_ld(4, usage_msg) + _pb_ld(19, model_slug.encode("utf-8"))
    blob = _pb_ld(1, f1)
    if tb_groups or tb_total > 0:
        tb_inner = _pb_varint_field(2, tb_total) if tb_total > 0 else b""
        for ttype, num_tok in tb_groups:
            grp = _pb_varint_field(2, ttype) + _pb_varint_field(4, num_tok)
            tb_inner += _pb_ld(1, grp)
        cwm = _pb_ld(3, tb_inner)
        blob += _pb_ld(10, cwm)
    return blob


def _build_step_ts_blob(epoch_sec: int) -> bytes:
    return _pb_ld(1, _pb_varint_field(1, epoch_sec))


def _create_conv_db(
    db_path: Path,
    gen_blobs: list[bytes],
    step_epochs: list[int],
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
        for idx, blob in enumerate(gen_blobs):
            conn.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, blob))
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")
        for idx, sec in enumerate(step_epochs):
            conn.execute("INSERT INTO steps VALUES (?, 15, ?)", (idx, _build_step_ts_blob(sec)))
        conn.commit()


def _create_summaries_db(
    app_dir: Path,
    edges: list[tuple[str, str, str]],
) -> None:
    sum_db = app_dir / "conversation_summaries.db"
    with closing(sqlite3.connect(sum_db)) as conn:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                parent_conversation_id TEXT,
                agent_name TEXT,
                nesting_depth INTEGER,
                not_fully_idle INTEGER,
                killed INTEGER
            )
            """
        )
        for cid, pid, name in edges:
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, 1, 0, 0)",
                (cid, pid, name),
            )
        conn.commit()


class TestFleetTokens(unittest.TestCase):
    """Hermetic tests for Fleet Token-ROI discovery, attribution, flags, and CLI."""

    def test_cycle_safe_discovery_and_timestamp_backedge_orientation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            db_dir = app_dir / "conversations"
            root_id = "root-1111"
            child_id = "child-2222"
            older_parent = "older-0000"

            # Root starts at 1_700_000_100; child at 1_700_000_200; older_parent at 1_700_000_000 (back-edge)
            _create_conv_db(db_dir / f"{root_id}.db", [_build_gen_blob(inp=1000, cache=0, out=100, thought=50)], [1_700_000_100])
            _create_conv_db(db_dir / f"{child_id}.db", [_build_gen_blob(inp=500, cache=0, out=50, thought=10)], [1_700_000_200])
            _create_conv_db(db_dir / f"{older_parent}.db", [_build_gen_blob(inp=500, cache=0, out=50, thought=10)], [1_700_000_000])

            _create_summaries_db(
                app_dir,
                [
                    (root_id, "", "root"),
                    (child_id, root_id, "builder"),
                    (older_parent, child_id, "cycle-backedge"),
                ],
            )
            # Also add a transcript edge creating a direct cycle child -> root
            logs_dir = app_dir / "brain" / child_id / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "transcript.jsonl").write_text(
                json.dumps({"step_index": 0, "tool_calls": [{"name": "send_message", "args": {"Recipient": root_id}}]}) + "\n",
                encoding="utf-8",
            )

            discovered = discover_fleet_conversations(root_id, db_dir=db_dir, app_data_dir=app_dir)
            cids = [d["conversation_id"] for d in discovered]
            self.assertEqual(cids, [root_id, child_id])
            self.assertNotIn(older_parent, cids)

    def test_cold_cause_attribution_and_threshold_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "conversations"
            cid = "sub-auditor-9999"
            # Call 0: turn-0 cold (10_000 in, 0 cache)
            # Call 1: warm hit (500 in, 10_000 cache) at +10s
            # Call 2: mid-cold via model_switch (12_000 in, 0 cache) at +20s
            # Call 3: mid-cold via idle_ttl (13_000 in, 0 cache) at +320s (+300s >= 240s)
            # Call 4: mid-cold via short_gap (5_000 in, 0 cache) at +330s (+10s < 240s)
            # TokenBreakdown: system(1)=15000, tool(2)=10000, rules(3)=5000, chat(7)=10000, total=40000 -> 75.0% fixed (>50%)
            blobs = [
                _build_gen_blob(inp=10_000, cache=0, out=200, thought=100, model_slug="gemini-4-hydrogen"),
                _build_gen_blob(inp=500, cache=10_000, out=100, thought=50, model_slug="gemini-4-hydrogen"),
                _build_gen_blob(inp=12_000, cache=0, out=200, thought=100, model_slug="gemini-4-neon"),
                _build_gen_blob(inp=13_000, cache=0, out=200, thought=100, model_slug="gemini-4-neon"),
                _build_gen_blob(
                    inp=5_000,
                    cache=0,
                    out=100,
                    thought=50,
                    model_slug="gemini-4-neon",
                    tb_groups=((1, 15_000), (2, 10_000), (3, 5_000), (7, 10_000)),
                    tb_total=40_000,
                ),
            ]
            epochs = [1_700_000_000, 1_700_000_010, 1_700_000_020, 1_700_000_320, 1_700_000_330]
            _create_conv_db(db_dir / f"{cid}.db", blobs, epochs)

            res = analyze_conversation_tokens(cid, db_dir=db_dir, depth=1, role_hint="auditor", agent_name="auditor")
            self.assertEqual(res["calls"], 5)
            self.assertEqual(res["turn0_cold_calls"], 1)
            self.assertEqual(res["turn0_cold_tokens"], 10_000)
            self.assertEqual(res["cold_cache_zero_events"], 3)
            self.assertEqual(res["cold_cache_zero_reprefill"], 30_000)
            self.assertGreater(res["cold_cache_zero_pct"], 30.0)
            self.assertEqual(res["cold_causes"], {"model_switch": 1, "idle_ttl": 1, "short_gap": 1})
            self.assertEqual(res["fixed_overhead_tokens"], 30_000)
            self.assertEqual(res["fixed_overhead_pct"], 75.0)
            self.assertIn("COLD_REPREFILL_HIGH", res["flags"])
            self.assertIn("FIXED_OVERHEAD_HIGH", res["flags"])

    def test_fleet_aggregation_and_cli_json_and_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            db_dir = app_dir / "conversations"
            root_id = "fleet-root-abc"
            sub_id = "fleet-sub-def"

            _create_conv_db(
                db_dir / f"{root_id}.db",
                [
                    _build_gen_blob(inp=1_000, cache=40_000, out=500, thought=250),
                    _build_gen_blob(inp=500, cache=41_000, out=400, thought=200),
                ],
                [1_700_000_000, 1_700_000_030],
            )
            _create_conv_db(
                db_dir / f"{sub_id}.db",
                [
                    _build_gen_blob(inp=20_000, cache=0, out=200, thought=100),
                    _build_gen_blob(
                        inp=20_000,
                        cache=0,
                        out=200,
                        thought=100,
                        tb_groups=((1, 20_000), (7, 5_000)),
                        tb_total=25_000,
                    ),
                ],
                [1_700_000_010, 1_700_000_400],
            )
            _create_summaries_db(app_dir, [(root_id, "", "root"), (sub_id, root_id, "custodian")])

            report = analyze_fleet_tokens(root_id, db_dir=db_dir, app_data_dir=app_dir)
            self.assertTrue(report["success"])
            self.assertEqual(report["totals"]["conversations"], 2)
            self.assertIn("COLD_REPREFILL_HIGH", report["flags"])
            self.assertIn(sub_id, report["flagged_agents"]["fixed_overhead"])
            self.assertIn("Fleet Token-ROI Audit", render_fleet_tokens_cli(report))

            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = harness_cli.main(
                    ["audit", "fleet-tokens", "--cid", root_id, "--db-dir", str(db_dir), "--app-data-dir", str(app_dir), "--json"]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out_buf.getvalue())
            self.assertTrue(payload["success"])
            self.assertEqual(payload["root_cid"], root_id)

            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_miss = harness_cli.main(
                    ["audit", "fleet-tokens", "--cid", "missing-cid", "--db-dir", str(db_dir)]
                )
            self.assertEqual(rc_miss, 1)

    def test_discover_fleet_conversations_searches_all_app_dirs_for_transcript(self) -> None:
        """P2-RT-5: Transcript discovery falls through app_dirs[0]/brain to subsequent app_dirs."""
        with tempfile.TemporaryDirectory() as tmp:
            app_dir_primary = Path(tmp) / "primary_app"
            (app_dir_primary / "brain").mkdir(parents=True)
            app_dir_secondary = Path(tmp) / "secondary_app"
            db_dir = app_dir_secondary / "conversations"
            root_id = "fleet-root-app2"
            sub_id = "fleet-sub-app2"

            _create_conv_db(db_dir / f"{root_id}.db", [_build_gen_blob(inp=100, cache=0, out=10, thought=5)], [1_700_000_100])
            _create_conv_db(db_dir / f"{sub_id}.db", [_build_gen_blob(inp=50, cache=0, out=5, thought=1)], [1_700_000_200])

            logs_dir = app_dir_secondary / "brain" / root_id / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            (logs_dir / "transcript.jsonl").write_text(
                json.dumps({
                    "step_index": 0,
                    "tool_calls": [{"name": "invoke_subagent", "args": {"conversationId": sub_id, "Role": "builder"}}],
                }) + "\n",
                encoding="utf-8",
            )

            discovered = discover_fleet_conversations(
                root_id, db_dir=db_dir, app_data_dir=app_dir_primary
            )
            cids = [d["conversation_id"] for d in discovered]
            self.assertEqual(cids, [root_id, sub_id])


if __name__ == "__main__":
    unittest.main()
