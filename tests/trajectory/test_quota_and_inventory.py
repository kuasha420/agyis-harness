# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for T1 (post_compaction), T2 (quota pricing), and T3 (inventory + CLI JSON parity)."""

from __future__ import annotations

from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from harness import cli as harness_cli
from harness.telemetry.extractor_steps import normalize_cli_json_usage
from harness.trajectory.customization_inventory import (
    estimate_customization_inventory,
    render_customization_inventory_cli,
)
from harness.trajectory.fleet_tokens import (
    analyze_conversation_tokens,
    analyze_fleet_tokens,
    collect_cache_health_summary,
    render_fleet_tokens_cli,
)
from harness.trajectory.quota_pricing import (
    CARBON_SURCHARGE_FLAG,
    compute_est_to_actual_ratio,
    compute_paid_pro_5h_pct,
    estimate_call_cost_usd,
    resolve_model_pricing,
)
from tests.trajectory.test_fleet_tokens import (
    _build_step_ts_blob,
    _pb_ld,
    _pb_varint_field,
)


def _gen_blob_with_est(
    *,
    inp: int,
    cache: int,
    out: int,
    thought: int,
    model_slug: str,
    est_tokens: int = 0,
) -> bytes:
    usage_msg = (
        _pb_varint_field(2, inp)
        + (_pb_varint_field(5, cache) if cache > 0 else b"")
        + (_pb_varint_field(9, thought) if thought > 0 else b"")
        + (_pb_varint_field(10, out) if out > 0 else b"")
    )
    f1 = _pb_ld(4, usage_msg) + _pb_ld(19, model_slug.encode("utf-8"))
    blob = _pb_ld(1, f1)
    if est_tokens > 0:
        cwm = _pb_varint_field(1, est_tokens)
        blob += _pb_ld(10, cwm)
    return blob


def _make_db(
    db_path: Path,
    gen_blobs: list[bytes],
    step_epochs: list[int],
    step_indices: list[int],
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
        for sidx, sec in zip(step_indices, step_epochs):
            conn.execute("INSERT INTO steps VALUES (?, 15, ?, NULL)", (sidx, _build_step_ts_blob(sec)))
        for sidx, stype, payload in (extra_steps or ()):
            conn.execute("INSERT INTO steps VALUES (?, ?, NULL, ?)", (sidx, stype, payload))
        conn.commit()


class TestPostCompactionAttribution(unittest.TestCase):
    def test_step_23_classified_as_post_compaction_preserving_short_gap_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "conversations"
            cid = "cid-compact-1"
            blobs = [
                _gen_blob_with_est(inp=20000, cache=0, out=100, thought=50, model_slug="gemini-4-hydrogen", est_tokens=27000),
                _gen_blob_with_est(inp=30000, cache=0, out=120, thought=60, model_slug="gemini-4-hydrogen", est_tokens=40500),
                _gen_blob_with_est(inp=15000, cache=0, out=100, thought=40, model_slug="gemini-4-hydrogen", est_tokens=20250),
            ]
            # Step 23 sits between call 0 (idx=1) and call 1 (idx=4); call 2 (idx=6) is genuine short_gap
            _make_db(
                db_dir / f"{cid}.db",
                blobs,
                step_epochs=[1_700_000_000, 1_700_000_020, 1_700_000_030],
                step_indices=[1, 4, 6],
                extra_steps=[(2, 23, b"checkpoint summary")],
            )
            rep = analyze_conversation_tokens(cid, db_dir=db_dir)
            self.assertEqual(rep["cold_causes"]["post_compaction"], 1)
            self.assertEqual(rep["cold_cause_tokens"]["post_compaction"], 30000)
            self.assertEqual(rep["cold_causes"]["short_gap"], 1)
            self.assertEqual(rep["cold_cause_tokens"]["short_gap"], 15000)
            self.assertEqual(sum(rep["short_gap_breakdown"].values()), rep["cold_causes"]["short_gap"])
            self.assertEqual(sum(rep["short_gap_token_breakdown"].values()), rep["cold_cause_tokens"]["short_gap"])
            self.assertAlmostEqual(rep["est_to_actual_ratio"], 1.35, places=3)

            fleet = analyze_fleet_tokens(cid, db_dir=db_dir)
            rendered = render_fleet_tokens_cli(fleet)
            self.assertIn("post_compaction=1", rendered)
            self.assertIn("Est Quota $:", rendered)


class TestQuotaPricing(unittest.TestCase):
    def test_empirical_rates_and_carbon_surcharge(self) -> None:
        h_cost = estimate_call_cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000, 1_000_000, 1_000_000)
        self.assertAlmostEqual(h_cost, 1.50 + 0.075 + 7.50 + 7.50, places=5)

        n_cost = estimate_call_cost_usd("gemini-4-neon", 1_000_000, 1_000_000, 1_000_000, 0)
        self.assertAlmostEqual(n_cost, 3.00 + 0.15 + 15.00, places=5)

        c_pricing = resolve_model_pricing("gemini-4-carbon")
        self.assertEqual(c_pricing.surcharge_flag, CARBON_SURCHARGE_FLAG)
        c_cost = estimate_call_cost_usd("gemini-4-carbon", 1_000_000, 0, 0, 0)
        self.assertAlmostEqual(c_cost, 12.00, places=5)

        # Sonnet 5.5: 91% cache write at $2.50 + 9% uncached at $2.00
        s_cost = estimate_call_cost_usd("claude-sonnet-5-5", 1_000_000, 1_000_000, 1_000_000, 0)
        expected_in = 0.91 * 2.50 + 0.09 * 2.00
        self.assertAlmostEqual(s_cost, expected_in + 0.10 + 10.00, places=5)

        pcts = compute_paid_pro_5h_pct(3.00, 0.25)
        self.assertAlmostEqual(pcts["gemini"], 10.0, places=3)
        self.assertAlmostEqual(pcts["3p"], 10.0, places=3)
        self.assertEqual(compute_est_to_actual_ratio(0, 100), None)
        self.assertAlmostEqual(compute_est_to_actual_ratio(34500, 25000), 1.38, places=3)

    def test_carbon_flag_propagates_to_fleet_and_cache_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "conversations"
            cid = "cid-carbon-1"
            blobs = [
                _gen_blob_with_est(inp=10000, cache=0, out=500, thought=500, model_slug="gemini-4-carbon", est_tokens=13300),
            ]
            _make_db(db_dir / f"{cid}.db", blobs, step_epochs=[1_700_000_000], step_indices=[1])
            ch = collect_cache_health_summary(cid, db_dir=db_dir)
            self.assertIsNotNone(ch)
            assert ch is not None
            self.assertIn(CARBON_SURCHARGE_FLAG, ch["flags"])
            self.assertGreater(ch["estimated_cost_usd"], 0.1)


class TestCustomizationInventoryAndCliParity(unittest.TestCase):
    def test_inventory_dedups_symlinks_and_flags_eager_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            cfg = root / "cfg"
            ws_skill = ws / ".agents" / "skills" / "alpha"
            ws_skill.mkdir(parents=True)
            skill_file = ws_skill / "SKILL.md"
            skill_file.write_text("---\nname: alpha\ndescription: test skill\n---\n# Body ignored\n", encoding="utf-8")

            # Symlink duplicate inside global skills dir
            dup_dir = cfg / "skills" / "alpha-link"
            dup_dir.mkdir(parents=True)
            os.symlink(skill_file, dup_dir / "SKILL.md")

            rules_dir = ws / ".agents" / "rules"
            rules_dir.mkdir(parents=True)
            (rules_dir / "AGENTS.md").write_text("Rule line one\nRule line two\n", encoding="utf-8")

            mcp_cfg = cfg / "mcp_config.json"
            mcp_cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "lazy-srv": {"command": "echo"},
                        "heavy-srv": {"command": "echo", "eager": True},
                    }
                }),
                encoding="utf-8",
            )

            rep = estimate_customization_inventory(
                workspace_dir=ws,
                config_dir=cfg,
                mcp_config_path=mcp_cfg,
            )
            self.assertEqual(rep["skills"]["count"], 1)
            self.assertEqual(rep["skills"]["duplicates_skipped"], 1)
            self.assertEqual(rep["rules"]["count"], 1)
            self.assertEqual(rep["mcp"]["count"], 2)
            self.assertEqual(rep["mcp"]["eager_servers"], ["heavy-srv"])
            self.assertTrue(any("heavy-srv" in w for w in rep["warnings"]))
            rendered = render_customization_inventory_cli(rep)
            self.assertIn("Offline Customization Token Inventory", rendered)
            self.assertIn("heavy-srv", rendered)

            buf = io.StringIO()
            old_home = os.environ.get("HOME")
            os.environ["HOME"] = str(root)
            try:
                with redirect_stdout(buf):
                    rc = harness_cli.main(["audit", "inventory", "--workspace", str(ws), "--json"])
            finally:
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["skills"]["count"], 1)

    def test_normalize_cli_json_usage_avoids_double_counting_thinking(self) -> None:
        folded = normalize_cli_json_usage({
            "input_tokens": 1000,
            "cache_read_tokens": 4000,
            "output_tokens": 700,
            "thinking_tokens": 300,
        })
        self.assertEqual(folded["output_tokens"], 400)
        self.assertEqual(folded["thought_tokens"], 300)

        separate = normalize_cli_json_usage({
            "promptTokenCount": 1000,
            "cachedContentTokenCount": 4000,
            "candidatesTokenCount": 400,
            "thoughtsTokenCount": 300,
        })
        self.assertEqual(separate["output_tokens"], 400)
        self.assertEqual(separate["thought_tokens"], 300)


if __name__ == "__main__":
    unittest.main()
