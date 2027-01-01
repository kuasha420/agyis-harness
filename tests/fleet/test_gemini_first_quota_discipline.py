# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Gemini-first pool-aware quota gating, policy validation, and router guards."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pytest

from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit
from contextlib import redirect_stderr
from typing import Any, Callable, Dict, Sequence

from harness.fleet.dispatch import dispatch_task, fanout_tasks
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.quota import evaluate_quota_gate, infer_quota_pool
from harness.hooks import subagent_router_hook as srh
from harness.hooks.wire_compat import PRE_TOOL_WIRE_KEYS, drain_pending_advisories
from harness.policy import FleetPolicy, PolicyValidationError, load_policy
from harness.policy.models import AgyisPolicy

_LIVE_STYLE_MULTI_POOL: Dict[str, Any] = {
    "command": {
        "data": {
            "groups": [
                {
                    "id": "gemini",
                    "name": "Gemini Models",
                    "buckets": [
                        {"id": "gemini-5h", "remaining_fraction": 0.9011},
                        {"id": "gemini-weekly", "remaining_fraction": 0.3429},
                    ],
                },
                {
                    "id": "third_party",
                    "name": "Third-Party Models",
                    "buckets": [
                        {"id": "3p-5h", "remaining_fraction": 0.6370},
                        {"id": "3p-weekly", "remaining_fraction": 0.1090},
                    ],
                },
            ]
        }
    }
}


def _usage_runner(payload: Dict[str, Any]) -> Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    def _run(cmd: Sequence[str], _timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout=json.dumps(payload), stderr="")

    return _run


class TestInferQuotaPool(unittest.TestCase):
    def test_defaults_and_gemini_models(self) -> None:
        for model in (None, "", "   ", "inherit", "INHERIT", "Gemini Neon (High)", "gemini-4-carbon", "flash"):
            with self.subTest(model=model):
                self.assertEqual(infer_quota_pool(model), "gemini")

    def test_third_party_models(self) -> None:
        for model in (
            "claude-sonnet-4-5",
            "Claude Opus 4",
            "sonnet",
            "opus",
            "anthropic/claude-3-7",
            "gpt-4o",
            "o3-mini",
            "o4-mini",
            "openai/gpt-5",
            "3p",
            "3p-weekly",
            "third_party",
        ):
            with self.subTest(model=model):
                self.assertEqual(infer_quota_pool(model), "3p")


class TestPoolAwareQuotaGate(unittest.TestCase):
    def test_live_multi_pool_allows_gemini_and_blocks_claude(self) -> None:
        runner = _usage_runner(_LIVE_STYLE_MULTI_POOL)

        # Default/Gemini dispatch evaluates Gemini pools ONLY (34.29% >= 20% -> allow)
        g_default = evaluate_quota_gate(runner=runner, requested_effort="high")
        self.assertEqual(g_default.decision, "allow")
        self.assertTrue(g_default.allowed)
        self.assertEqual(g_default.target_pool, "gemini")
        self.assertAlmostEqual(g_default.remaining_pct or 0.0, 34.29, places=2)
        self.assertAlmostEqual(g_default.gemini_remaining_pct or 0.0, 34.29, places=2)
        self.assertAlmostEqual(g_default.third_party_remaining_pct or 0.0, 10.90, places=2)
        self.assertEqual(g_default.recommended_effort, "high")
        self.assertFalse(g_default.downgraded)

        # Explicit Gemini model stays allow on Gemini pool
        g_gem = evaluate_quota_gate(model="Gemini Neon (High)", runner=runner, requested_effort="xhigh")
        self.assertEqual(g_gem.decision, "allow")
        self.assertEqual(g_gem.target_pool, "gemini")
        self.assertAlmostEqual(g_gem.remaining_pct or 0.0, 34.29, places=2)

        # Explicit Claude/3P model hits stricter 3P hard floor (10.90% < 15.0% -> block)
        g_claude = evaluate_quota_gate(model="claude-sonnet-4-5", runner=runner, requested_effort="high")
        self.assertEqual(g_claude.decision, "block")
        self.assertFalse(g_claude.allowed)
        self.assertEqual(g_claude.target_pool, "3p")
        self.assertAlmostEqual(g_claude.remaining_pct or 0.0, 10.90, places=2)
        self.assertEqual(g_claude.soft_warn_pct, 35.0)
        self.assertEqual(g_claude.hard_floor_pct, 15.0)
        self.assertTrue(any("Gemini-first advisory" in w for w in g_claude.warnings))

        # Forced Claude bypasses block but preserves Gemini-first warning & headroom metadata
        g_forced = evaluate_quota_gate(model="claude-opus-4", force=True, runner=runner, requested_effort="high")
        self.assertEqual(g_forced.decision, "allow_forced")
        self.assertTrue(g_forced.allowed)
        self.assertTrue(g_forced.forced)
        self.assertTrue(any("Gemini-first advisory" in w for w in g_forced.warnings))

    def test_third_party_soft_warn_threshold(self) -> None:
        payload = {
            "pools": [
                {"name": "gemini-weekly", "remaining_fraction": 0.80},
                {"name": "3p-weekly", "remaining_fraction": 0.25},
            ]
        }
        g_3p = evaluate_quota_gate(model="claude-sonnet-4-5", requested_effort="xhigh", runner=_usage_runner(payload))
        self.assertEqual(g_3p.decision, "soft_warn")
        self.assertTrue(g_3p.allowed)
        self.assertEqual(g_3p.target_pool, "3p")
        self.assertEqual(g_3p.recommended_effort, "medium")
        self.assertTrue(g_3p.downgraded)
        self.assertTrue(any("Gemini-first advisory" in w for w in g_3p.warnings))

    def test_legacy_single_pool_backward_compatibility(self) -> None:
        # When no gemini pool exists, default evaluation falls back to all pools
        single_3p_low = {"pools": [{"name": "3p_5h", "remaining_fraction": 0.03}]}
        g_blk = evaluate_quota_gate(runner=_usage_runner(single_3p_low))
        self.assertEqual(g_blk.decision, "block")
        self.assertFalse(g_blk.allowed)
        self.assertAlmostEqual(g_blk.remaining_pct or 0.0, 3.0, places=2)

    def test_policy_third_party_defaults_and_invariant_validation(self) -> None:
        fp = FleetPolicy()
        self.assertEqual(fp.third_party_soft_warn_pct, 35.0)
        self.assertEqual(fp.third_party_hard_floor_pct, 15.0)

        with tempfile.TemporaryDirectory() as td:
            bad_path = Path(td) / "bad_policy.toml"
            bad_path.write_text(
                "[fleet]\nthird_party_soft_warn_pct = 15.0\nthird_party_hard_floor_pct = 15.0\n",
                encoding="utf-8",
            )
            with self.assertRaises(PolicyValidationError):
                load_policy(policy_path=bad_path)

            bad_inv = Path(td) / "inv_policy.toml"
            bad_inv.write_text(
                "[fleet]\nthird_party_soft_warn_pct = 20.0\nthird_party_hard_floor_pct = 25.0\n",
                encoding="utf-8",
            )
            with self.assertRaises(PolicyValidationError):
                load_policy(policy_path=bad_inv)

    def test_dispatch_and_fanout_pass_model_to_quota_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = FleetJobsDB(Path(td) / "jobs.db")
            manifest = FleetManifest(
                anchor="a1",
                nodes=[FleetNode(alias="a1", ssh_host="localhost", role="anchor", is_local=True)],
            )
            runner = _usage_runner(_LIVE_STYLE_MULTI_POOL)

            # Gemini dry-run dispatch allowed
            res_gem = dispatch_task(
                "a1",
                prompt="Run check",
                model="Gemini Helium (Medium)",
                dry_run=True,
                manifest=manifest,
                db=db,
                usage_runner=runner,
            )
            self.assertTrue(res_gem["ok"])
            self.assertEqual(res_gem["quota"]["target_pool"], "gemini")

            # Claude dry-run dispatch blocked by 3P hard floor (10.9% < 15%)
            res_claude = dispatch_task(
                "a1",
                prompt="Run check",
                model="claude-sonnet-4-5",
                dry_run=True,
                manifest=manifest,
                db=db,
                usage_runner=runner,
            )
            self.assertFalse(res_claude["ok"])
            self.assertTrue(res_claude["blocked"])
            self.assertEqual(res_claude["quota"]["target_pool"], "3p")

            # Claude fanout also blocked by 3P hard floor
            res_fan = fanout_tasks(
                ["a1"],
                "Bulk check",
                model="claude-sonnet-4-5",
                manifest=manifest,
                db=db,
                usage_runner=runner,
            )
            self.assertFalse(res_fan["ok"])
            self.assertTrue(res_fan["blocked"])
            self.assertEqual(res_fan["quota"]["target_pool"], "3p")


class TestSubagentRouterThirdPartyGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = self.state_dir / "fleet_quota_cache.json"

    def _write_cache(self, gemini_pct: float, tp_pct: float) -> None:
        self.cache_file.write_text(
            json.dumps(
                {
                    "raw_ok": True,
                    "cached_at_epoch": 1700000000.0,
                    "pools": [
                        {"pool": "gemini-weekly", "remaining_pct": gemini_pct},
                        {"pool": "3p-weekly", "remaining_pct": tp_pct},
                    ],
                }
            ),
            encoding="utf-8",
        )

    def test_explicit_3p_enqueues_advisory_with_no_wire_reason_on_allow(self) -> None:
        self._write_cache(gemini_pct=34.29, tp_pct=10.90)
        cid = "cid-adv-test"
        payload = {
            "hookEventName": "PreToolUse",
            "conversationId": cid,
            "toolCall": {"name": "invoke_subagent", "args": {"Role": "reviewer", "Model": "claude-sonnet-4-5"}},
        }
        stderr_buf = io.StringIO()
        with redirect_stderr(stderr_buf):
            res = srh.evaluate_subagent_router(payload, policy=AgyisPolicy(), state_dir=self.state_dir)
        self.assertEqual(res, {})
        self.assertNotIn("reason", res)
        self.assertIn("AGYIS QUOTA ADVISORY", stderr_buf.getvalue())
        advs = drain_pending_advisories(cid, state_dir=self.state_dir)
        self.assertEqual(len(advs), 1)
        self.assertIn("[AGYIS:QUOTA-ADVISORY", advs[0])
        self.assertIn("gemini=34.3%", advs[0])
        self.assertIn("3p=10.9%", advs[0])

    def test_bulk_swarm_add_3p_denied_when_3p_below_floor_and_gemini_healthy(self) -> None:
        self._write_cache(gemini_pct=34.29, tp_pct=10.90)
        for bulk_args in (
            {"action": "add", "name": "worker", "n": 3, "model": "claude-sonnet-4-5", "brief": "Scan"},
            {"action": "add", "name": "worker", "tasks": ["a", "b"], "model": "opus", "brief": "Scan"},
        ):
            with self.subTest(bulk_args=bulk_args):
                payload = {
                    "hookEventName": "PreToolUse",
                    "conversationId": "cid-bulk-deny",
                    "toolCall": {"name": "swarm", "args": bulk_args},
                }
                stderr_buf = io.StringIO()
                with redirect_stderr(stderr_buf):
                    res = srh.evaluate_subagent_router(payload, policy=AgyisPolicy(), state_dir=self.state_dir)
                self.assertEqual(res.get("decision"), "deny")
                self.assertIn("Gemini", res.get("reason", ""))
                self.assertTrue(set(res).issubset(PRE_TOOL_WIRE_KEYS))

    def test_bulk_swarm_add_3p_allowed_with_advisory_when_cache_missing_or_3p_healthy(self) -> None:
        # 1. Missing cache -> fail-open (no deny, advisory queued)
        cid_miss = "cid-cache-miss"
        payload_miss = {
            "hookEventName": "PreToolUse",
            "conversationId": cid_miss,
            "toolCall": {"name": "swarm", "args": {"action": "add", "name": "w", "n": 2, "model": "claude-sonnet-4-5"}},
        }
        with redirect_stderr(io.StringIO()):
            res_miss = srh.evaluate_subagent_router(payload_miss, policy=AgyisPolicy(), state_dir=self.state_dir)
        self.assertEqual(res_miss, {})
        self.assertEqual(len(drain_pending_advisories(cid_miss, state_dir=self.state_dir)), 1)

        # 2. Healthy 3P (>= 15%) -> allowed with advisory
        self._write_cache(gemini_pct=80.0, tp_pct=45.0)
        cid_ok = "cid-3p-ok"
        payload_ok = {
            "hookEventName": "PreToolUse",
            "conversationId": cid_ok,
            "toolCall": {"name": "swarm", "args": {"action": "add", "name": "w", "n": 2, "model": "claude-sonnet-4-5"}},
        }
        with redirect_stderr(io.StringIO()):
            res_ok = srh.evaluate_subagent_router(payload_ok, policy=AgyisPolicy(), state_dir=self.state_dir)
        self.assertEqual(res_ok, {})
        self.assertEqual(len(drain_pending_advisories(cid_ok, state_dir=self.state_dir)), 1)

    def test_symlink_quota_cache_ignored_safely(self) -> None:
        victim = self.root / "victim.json"
        victim.write_text(
            json.dumps({"pools": [{"pool": "gemini-weekly", "remaining_pct": 90.0}, {"pool": "3p-weekly", "remaining_pct": 1.0}]}),
            encoding="utf-8",
        )
        symlink_or_skip(self, self.cache_file, victim, target_is_directory=False)
        payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "cid-sym",
            "toolCall": {"name": "swarm", "args": {"action": "add", "name": "w", "n": 2, "model": "claude-sonnet-4-5"}},
        }
        with redirect_stderr(io.StringIO()):
            res = srh.evaluate_subagent_router(payload, policy=AgyisPolicy(), state_dir=self.state_dir)
        self.assertEqual(res, {})


if __name__ == "__main__":
    unittest.main()
