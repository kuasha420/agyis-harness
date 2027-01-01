# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for T1 (post_compaction), T2 (quota pricing), and T3 (inventory + CLI JSON parity)."""

from __future__ import annotations

from contextlib import closing, redirect_stdout
from dataclasses import FrozenInstanceError
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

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
    DEFAULT_QUOTA_TIER_ENV,
    QUOTA_TIER_CATALOG,
    TIER_DOLLAR_BUCKETS,
    build_pricing_reference,
    compute_est_to_actual_ratio,
    compute_paid_pro_5h_pct,
    compute_tier_5h_pct,
    estimate_call_cost_usd,
    resolve_model_pricing,
    resolve_quota_tier,
)
import pytest

from tests.helpers.fixtures import symlink_or_skip
from tests.helpers.protobuf import (
    build_step_ts_blob as _build_step_ts_blob,
    pb_ld as _pb_ld,
    pb_varint_field as _pb_varint_field,
)

pytestmark = pytest.mark.unit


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
            self.assertIn("est_ultra_20x_5h_pct", ch)
            self.assertEqual(ch["est_ultra_20x_5h_pct"]["tier"], "ultra_20x")

    def test_full_five_tier_quota_spectrum_and_env_override(self) -> None:
        self.assertEqual(
            set(QUOTA_TIER_CATALOG.keys()),
            {"starter_free_plus", "pro_trial", "paid_pro", "ultra_5x", "ultra_20x"},
        )
        self.assertEqual(QUOTA_TIER_CATALOG["starter_free_plus"].basis, "unbenchmarked")
        self.assertEqual(QUOTA_TIER_CATALOG["ultra_5x"].basis, "inferred")
        self.assertEqual(QUOTA_TIER_CATALOG["ultra_20x"].basis, "measured")
        with self.assertRaises(FrozenInstanceError):
            QUOTA_TIER_CATALOG["ultra_20x"].gemini_5h_usd = 1.0  # type: ignore[misc]

        self.assertEqual(TIER_DOLLAR_BUCKETS["ultra_20x_gemini"], {"5h": 600.00, "weekly": 2400.00})
        self.assertEqual(TIER_DOLLAR_BUCKETS["ultra_20x_3p"], {"5h": 25.00, "weekly": 50.00})

        u20 = compute_tier_5h_pct(6.00, 2.50, tier="ultra_20x")
        self.assertEqual(u20["tier"], "ultra_20x")
        self.assertAlmostEqual(u20["gemini"], 1.0, places=3)
        self.assertAlmostEqual(u20["3p"], 10.0, places=3)

        u5 = compute_tier_5h_pct(15.00, 1.25, tier="5x")
        self.assertEqual(u5["tier"], "ultra_5x")
        self.assertEqual(u5["basis"], "inferred")
        self.assertAlmostEqual(u5["gemini"], 10.0, places=3)
        self.assertAlmostEqual(u5["3p"], 10.0, places=3)

        starter = compute_tier_5h_pct(10.00, 5.00, tier="starter")
        self.assertEqual(starter["gemini"], 0.0)
        self.assertEqual(starter["3p"], 0.0)

        old_tier = os.environ.get(DEFAULT_QUOTA_TIER_ENV)
        os.environ[DEFAULT_QUOTA_TIER_ENV] = "ultra-20x"
        try:
            self.assertEqual(resolve_quota_tier().key, "ultra_20x")
            ref = build_pricing_reference()
            self.assertEqual(ref["active_tier"], "ultra_20x")
            self.assertEqual(ref["ultra_20x_gemini_5h_usd"], 600.00)
            self.assertEqual(ref["ultra_20x_3p_5h_usd"], 25.00)
            self.assertEqual(len(ref["tiers"]), 5)
            self.assertEqual(len(ref["models"]), 6)
        finally:
            if old_tier is None:
                os.environ.pop(DEFAULT_QUOTA_TIER_ENV, None)
            else:
                os.environ[DEFAULT_QUOTA_TIER_ENV] = old_tier

        ultra_rendered = render_fleet_tokens_cli({
            "success": True,
            "root_cid": "cid-u20",
            "totals": {
                "estimated_cost_usd": 3.5,
                "gemini_cost_usd": 3.0,
                "third_party_cost_usd": 0.5,
                "est_tier_5h_pct": {"tier": "ultra_20x", "gemini": 0.5, "3p": 2.0},
                "est_paid_pro_5h_pct": {"gemini": 10.0, "3p": 20.0},
            },
        })
        self.assertIn("[0.50% ultra_20x 5h]", ultra_rendered)
        self.assertIn("[2.00% ultra_20x 5h]", ultra_rendered)

        fallback_rendered = render_fleet_tokens_cli({
            "success": True,
            "root_cid": "cid-pro-fb",
            "totals": {
                "estimated_cost_usd": 3.5,
                "gemini_cost_usd": 3.0,
                "third_party_cost_usd": 0.5,
                "est_tier_5h_pct": {},
                "est_paid_pro_5h_pct": {"gemini": 10.0, "3p": 20.0},
            },
        })
        self.assertIn("[10.00% 5h]", fallback_rendered)
        self.assertIn("[20.00% 5h]", fallback_rendered)
        self.assertNotIn("paid_pro 5h", fallback_rendered)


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
            symlink_or_skip(self, dup_dir / "SKILL.md", skill_file)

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
            with patch.dict(os.environ, {"HOME": str(root), "USERPROFILE": str(root)}):
                with redirect_stdout(buf):
                    rc = harness_cli.main(["audit", "inventory", "--workspace", str(ws), "--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["skills"]["count"], 1)

            with self.subTest("plugins_frozen_wheel_dedup_prefers_canonical_skills"):
                p_root = Path(tmp) / "plugin_case"
                p_ws = p_root / "ws"
                p_cfg = p_root / "cfg"
                p_ws.mkdir(parents=True)

                # Frozen-wheel plugin install with real files in BOTH skills/ and harness/skills/
                for sname in ("watchtower", "code-review"):
                    canon = p_cfg / "plugins" / "agyis-harness" / "skills" / sname
                    mirror = p_cfg / "plugins" / "agyis-harness" / "harness" / "skills" / sname
                    canon.mkdir(parents=True)
                    mirror.mkdir(parents=True)
                    body = f"---\nname: {sname}\ndescription: {sname} skill\n---\n# Body\n"
                    (canon / "SKILL.md").write_text(body, encoding="utf-8")
                    (mirror / "SKILL.md").write_text(body, encoding="utf-8")

                # Plugin skill existing ONLY under harness/skills/ must still be kept
                only_harness = p_cfg / "plugins" / "agyis-harness" / "harness" / "skills" / "legacy-only"
                only_harness.mkdir(parents=True)
                (only_harness / "SKILL.md").write_text(
                    "---\nname: legacy-only\ndescription: nested only\n---\n", encoding="utf-8"
                )

                # Distinct plugin with same skill name must NOT be cross-plugin deduped
                other_plugin = p_cfg / "plugins" / "other-plugin" / "skills" / "watchtower"
                other_plugin.mkdir(parents=True)
                (other_plugin / "SKILL.md").write_text(
                    "---\nname: watchtower\ndescription: other plugin\n---\n", encoding="utf-8"
                )

                # Top-level plugin SKILL.md (3-part relative path) and deeply nested node_modules skills preserved
                top_skill = p_cfg / "plugins" / "android-cli" / "skills"
                top_skill.mkdir(parents=True)
                (top_skill / "SKILL.md").write_text(
                    "---\nname: android\ndescription: top level\n---\n", encoding="utf-8"
                )
                nested_parent = p_cfg / "plugins" / "demolab" / "skills" / "nano"
                nested_parent.mkdir(parents=True)
                (nested_parent / "SKILL.md").write_text(
                    "---\nname: nano\ndescription: parent skill\n---\n", encoding="utf-8"
                )
                nested_child = nested_parent / "scripts" / "node_modules" / "pw" / "pw-cli"
                nested_child.mkdir(parents=True)
                (nested_child / "SKILL.md").write_text(
                    "---\nname: pw-cli\ndescription: nested vendored skill\n---\n", encoding="utf-8"
                )
                non_skills_4part = p_cfg / "plugins" / "other-plugin" / "extra" / "watchtower"
                non_skills_4part.mkdir(parents=True)
                (non_skills_4part / "SKILL.md").write_text(
                    "---\nname: watchtower-extra\ndescription: non-skills subdir\n---\n", encoding="utf-8"
                )

                rep_p = estimate_customization_inventory(
                    workspace_dir=p_ws,
                    config_dir=p_cfg,
                    mcp_config_path=p_cfg / "mcp_config.json",
                )
                self.assertEqual(rep_p["skills"]["count"], 8)
                self.assertEqual(rep_p["skills"]["duplicates_skipped"], 2)
                agyis_entries = [
                    e for e in rep_p["skills"]["entries"]
                    if "/agyis-harness/" in e["path"].replace("\\", "/")
                ]
                self.assertEqual(len(agyis_entries), 3)
                by_name = {e["name"]: e["path"].replace("\\", "/") for e in agyis_entries}
                self.assertTrue(by_name["watchtower"].endswith("/agyis-harness/skills/watchtower/SKILL.md"))
                self.assertTrue(by_name["code-review"].endswith("/agyis-harness/skills/code-review/SKILL.md"))
                self.assertTrue(by_name["legacy-only"].endswith("/agyis-harness/harness/skills/legacy-only/SKILL.md"))

                # Workspace symlink to canonical plugin skill also suppresses frozen-wheel mirror copy
                ws_link_dir = p_ws / ".agents" / "skills" / "watchtower"
                ws_link_dir.mkdir(parents=True)
                symlink_or_skip(
                    self,
                    ws_link_dir / "SKILL.md",
                    p_cfg / "plugins" / "agyis-harness" / "skills" / "watchtower" / "SKILL.md",
                )
                rep_link = estimate_customization_inventory(
                    workspace_dir=p_ws,
                    config_dir=p_cfg,
                    mcp_config_path=p_cfg / "mcp_config.json",
                )
                self.assertEqual(rep_link["skills"]["count"], 8)
                self.assertEqual(rep_link["skills"]["duplicates_skipped"], 3)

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
