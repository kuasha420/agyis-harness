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
    MCP_EAGER_FALLBACK_THRESHOLD,
    SHORT_GAP_SUB_BUCKETS,
    analyze_conversation_tokens,
    analyze_fleet_tokens,
    collect_cache_health_summary,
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
    *,
    step_indices: list[int] | None = None,
    extra_steps: list[tuple[int, int, bytes]] | None = None,
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
        for idx, blob in enumerate(gen_blobs):
            conn.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, blob))
        conn.execute(
            "CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB, step_payload BLOB)"
        )
        for pos, sec in enumerate(step_epochs):
            sidx = step_indices[pos] if step_indices is not None else pos
            conn.execute("INSERT INTO steps VALUES (?, 15, ?, NULL)", (sidx, _build_step_ts_blob(sec)))
        for sidx, stype, payload in (extra_steps or ()):
            conn.execute("INSERT INTO steps VALUES (?, ?, NULL, ?)", (sidx, stype, payload))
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
            self.assertEqual(res["cold_causes"], {"model_switch": 1, "idle_ttl": 1, "post_compaction": 0, "short_gap": 1})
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

    def test_mcp_eager_fallback_threshold_boundary_and_audit_output(self) -> None:
        """A3: mcp_tool_tokens == 5000 stays clean; >5000 emits structured warning in JSON and text."""
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            db_dir = app_dir / "conversations"
            ok_cid = "mcp-ok-5000"
            warn_cid = "mcp-warn-5001"

            # TokenBreakdown group type 4 = mcp_tool_tokens
            _create_conv_db(
                db_dir / f"{ok_cid}.db",
                [
                    _build_gen_blob(
                        inp=10_000,
                        cache=0,
                        out=100,
                        thought=50,
                        tb_groups=((4, MCP_EAGER_FALLBACK_THRESHOLD), (7, 15_000)),
                        tb_total=20_000,
                    )
                ],
                [1_700_000_000],
            )
            _create_conv_db(
                db_dir / f"{warn_cid}.db",
                [
                    _build_gen_blob(
                        inp=10_000,
                        cache=0,
                        out=100,
                        thought=50,
                        tb_groups=((4, MCP_EAGER_FALLBACK_THRESHOLD + 1), (7, 15_000)),
                        tb_total=20_001,
                    )
                ],
                [1_700_000_010],
            )

            ok_report = analyze_fleet_tokens(ok_cid, db_dir=db_dir, app_data_dir=app_dir)
            self.assertTrue(ok_report["success"])
            self.assertFalse(ok_report["mcp_eager_fallback_warning"])
            self.assertEqual(ok_report["mcp_eager_fallback_sessions"], [])
            self.assertEqual(ok_report["max_mcp_tool_tokens"], MCP_EAGER_FALLBACK_THRESHOLD)
            self.assertNotIn("MCP_EAGER_FALLBACK", ok_report["flags"])
            self.assertNotIn("MCP eager-fallback", render_fleet_tokens_cli(ok_report))

            warn_report = analyze_fleet_tokens(warn_cid, db_dir=db_dir, app_data_dir=app_dir)
            self.assertTrue(warn_report["success"])
            self.assertTrue(warn_report["mcp_eager_fallback_warning"])
            self.assertEqual(warn_report["mcp_eager_fallback_sessions"], [warn_cid])
            self.assertEqual(warn_report["max_mcp_tool_tokens"], MCP_EAGER_FALLBACK_THRESHOLD + 1)
            self.assertIn("MCP_EAGER_FALLBACK", warn_report["flags"])
            self.assertEqual(warn_report["flagged_agents"]["mcp_eager_fallback"], [warn_cid])

            out_json = io.StringIO()
            with redirect_stdout(out_json):
                rc_json = harness_cli.main(
                    ["audit", "fleet-tokens", "--cid", warn_cid, "--db-dir", str(db_dir), "--app-data-dir", str(app_dir), "--json"]
                )
            self.assertEqual(rc_json, 0)
            payload = json.loads(out_json.getvalue())
            self.assertTrue(payload["mcp_eager_fallback_warning"])
            self.assertEqual(payload["mcp_eager_fallback_sessions"], [warn_cid])
            self.assertEqual(payload["max_mcp_tool_tokens"], 5001)

            out_txt = io.StringIO()
            with redirect_stdout(out_txt):
                rc_txt = harness_cli.main(
                    ["audit", "fleet-tokens", "--cid", warn_cid, "--db-dir", str(db_dir), "--app-data-dir", str(app_dir)]
                )
            self.assertEqual(rc_txt, 0)
            txt = out_txt.getvalue()
            self.assertIn("MCP eager-fallback detected", txt)
            self.assertIn("5,001", txt)

    def test_short_gap_three_way_attribution_split_and_sum_invariant(self) -> None:
        """A3: short_gap splits into swarm_message, hook, and pure_tool with exact count & token sum invariants."""
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "antigravity"
            db_dir = app_dir / "conversations"
            cid = "sg-split-0001"

            blobs = [
                _build_gen_blob(inp=10_000, cache=0, out=100, thought=50, model_slug="gemini-4-neon"),
                _build_gen_blob(inp=6_000, cache=0, out=100, thought=50, model_slug="gemini-4-neon"),
                _build_gen_blob(inp=4_000, cache=0, out=100, thought=50, model_slug="gemini-4-neon"),
                _build_gen_blob(inp=2_000, cache=0, out=100, thought=50, model_slug="gemini-4-neon"),
                _build_gen_blob(inp=3_000, cache=0, out=100, thought=50, model_slug="gemini-4-neon"),
            ]
            # All consecutive gaps are <240s, same model -> 4 short_gap events
            step_indices = [10, 20, 30, 40, 50]
            epochs = [1_700_000_000, 1_700_000_020, 1_700_000_040, 1_700_000_060, 1_700_000_080]
            extra_steps = [
                # Between 10 and 20: swarm wakeup (even quoting [AGYIS ] must classify as swarm_message)
                (15, 101, b"[Message] sender=coord swarm_wait wakeup quoting [AGYIS ROLE]"),
                # Between 20 and 30: real agyis-harness PreInvocation hook injection
                (25, 101, b"[AGYIS ROLE RE-ANCHOR: builder] stay scoped"),
                # Between 30 and 40: NO step 101 -> pure tool loop eviction
                # Between 40 and 50: pause gate hook injection
                (45, 101, b"AGYIS PAUSE GATE active"),
            ]
            _create_conv_db(
                db_dir / f"{cid}.db",
                blobs,
                epochs,
                step_indices=step_indices,
                extra_steps=extra_steps,
            )

            conv = analyze_conversation_tokens(cid, db_dir=db_dir)
            self.assertEqual(conv["cold_causes"]["short_gap"], 4)
            self.assertEqual(conv["cold_cause_tokens"]["short_gap"], 15_000)
            self.assertEqual(
                conv["short_gap_breakdown"],
                {
                    "short_gap_swarm_message": 1,
                    "short_gap_hook": 2,
                    "short_gap_pure_tool": 1,
                },
            )
            self.assertEqual(
                conv["short_gap_token_breakdown"],
                {
                    "short_gap_swarm_message": 6_000,
                    "short_gap_hook": 7_000,
                    "short_gap_pure_tool": 2_000,
                },
            )
            self.assertEqual(
                sum(conv["short_gap_breakdown"][k] for k in SHORT_GAP_SUB_BUCKETS),
                conv["cold_causes"]["short_gap"],
            )
            self.assertEqual(
                sum(conv["short_gap_token_breakdown"][k] for k in SHORT_GAP_SUB_BUCKETS),
                conv["cold_cause_tokens"]["short_gap"],
            )

            fleet = analyze_fleet_tokens(cid, db_dir=db_dir, app_data_dir=app_dir)
            totals = fleet["totals"]
            self.assertEqual(
                sum(totals["short_gap_breakdown"].values()),
                totals["cold_causes"]["short_gap"],
            )
            self.assertEqual(
                sum(totals["short_gap_token_breakdown"].values()),
                totals["cold_cause_tokens"]["short_gap"],
            )
            rendered = render_fleet_tokens_cli(fleet)
            self.assertIn("swarm_message=1, hook=2, pure_tool=1", rendered)

            summary = collect_cache_health_summary(cid, db_dir=db_dir)
            self.assertIsNotNone(summary)
            assert summary is not None
            self.assertEqual(summary["short_gap_breakdown"], conv["short_gap_breakdown"])
            self.assertGreater(summary["est_tier_5h_pct"]["gemini"], 0.0)
            self.assertGreater(summary["est_ultra_20x_5h_pct"]["gemini"], 0.0)
            self.assertIsNone(collect_cache_health_summary("does-not-exist", db_dir=db_dir))

            # Nullable non-PK steps.idx rows must be skipped without TypeError
            null_cid = "sg-null-idx"
            null_db = db_dir / f"{null_cid}.db"
            with closing(sqlite3.connect(null_db)) as conn:
                conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
                conn.execute("INSERT INTO gen_metadata VALUES (0, ?)", (blobs[0],))
                conn.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, metadata BLOB, step_payload BLOB)")
                conn.execute("INSERT INTO steps VALUES (NULL, 15, ?, NULL)", (_build_step_ts_blob(epochs[0]),))
                conn.execute("INSERT INTO steps VALUES (NULL, 101, NULL, ?)", (b"[Message] ignored",))
                conn.commit()
            null_res = analyze_conversation_tokens(null_cid, db_dir=db_dir)
            self.assertTrue(null_res["db_found"])
            self.assertEqual(null_res["calls"], 1)


if __name__ == "__main__":
    unittest.main()
