# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness/hooks/subagent_router_hook.py (v2.2 Wave 1 / D4)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.hooks import subagent_router_hook as srh
from harness.hooks.wire_compat import PRE_TOOL_WIRE_KEYS, drain_pending_advisories
from harness.policy.models import AgyisPolicy, SubagentsPolicy
from tests._ci_timing import ci_budget


class TestSubagentRouterHook(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _invoke_payload(self, args: dict, *, workspace: Path | None = None) -> dict:
        payload: dict = {
            "hookEventName": "PreToolUse",
            "conversationId": "cid-router-test",
            "toolCall": {"name": "invoke_subagent", "args": args},
        }
        if workspace is not None:
            payload["workspacePaths"] = [str(workspace)]
        return payload

    def _swarm_payload(self, args: dict, *, workspace: Path | None = None) -> dict:
        payload: dict = {
            "hookEventName": "PreToolUse",
            "conversationId": "cid-swarm-router-test",
            "toolCall": {"name": "swarm", "args": args},
        }
        if workspace is not None:
            payload["workspacePaths"] = [str(workspace)]
        return payload

    def test_swarm_add_routes_verifier_worker_monitor_and_role_markers(self) -> None:
        policy = AgyisPolicy()
        # Verifier names with omitted, empty, or inherit model route to verifier_model with lowercase "model"
        for name in ("auditor", "s2-auditor", "verifier", "code-reviewer", "arch-planner", "api-architect", "sec-security"):
            for model_args in ({}, {"model": ""}, {"model": "inherit"}, {"model": "INHERIT"}):
                with self.subTest(name=name, model_args=model_args):
                    args = {"action": "add", "name": name, "brief": "Inspect diff", **model_args}
                    res = srh.evaluate_subagent_router(self._swarm_payload(args), policy=policy)
                    self.assertEqual(res, {"overwrite": {"model": "Gemini Neon (High)"}})
                    self.assertTrue(set(res).issubset(PRE_TOOL_WIRE_KEYS))

        # Explicit [AGYIS-ROLE:] / [CROSSTALK-ROLE:] marker in brief takes precedence over worker name
        for args, expected in (
            ({"action": "add", "name": "s2-worker", "brief": "[AGYIS-ROLE: auditor] Audit Track A"}, "Gemini Neon (High)"),
            ({"action": "add", "name": "s2-task", "brief": "[CROSSTALK-ROLE: security] Scan auth"}, "Gemini Neon (High)"),
            ({"action": "add", "name": "s2-auditor-fix", "brief": "[AGYIS-ROLE: builder] Fix audit CLI"}, "Gemini Helium (Medium)"),
            ({"action": "add", "name": "monitor", "brief": "Watch swarm for stalls"}, "Gemini Helium (Medium)"),
            ({"action": "add", "name": "swarm-monitor", "brief": "Monitor fleet"}, "Gemini Helium (Medium)"),
            ({"action": "add", "name": "s2-hooks-worker", "brief": "Implement change"}, "Gemini Helium (Medium)"),
            ({"action": "add", "name": "s2-routing", "brief": "Do not write `[AGYIS-ROLE: auditor]` in docs"}, "Gemini Helium (Medium)"),
        ):
            with self.subTest(args=args):
                res = srh.evaluate_subagent_router(self._swarm_payload(args), policy=policy)
                self.assertEqual(res, {"overwrite": {"model": expected}})

    def test_swarm_add_preserves_explicit_model_skips_non_add_and_honors_policy(self) -> None:
        policy = AgyisPolicy()
        for explicit in ("Gemini 4 Carbon", "claude-sonnet-4-5", "Gemini Neon (High)", "flash"):
            for name in ("s2-worker", "s2-auditor", "monitor"):
                with self.subTest(explicit=explicit, name=name):
                    res = srh.evaluate_subagent_router(
                        self._swarm_payload({"action": "add", "name": name, "model": explicit, "brief": "Task"}),
                        policy=policy,
                    )
                    self.assertEqual(res, {})

        for non_add in (
            {"action": "status"},
            {"action": "models", "all": True},
            {"action": "model", "name": "s2-worker"},
            {"action": "model", "name": "s2-worker", "model": "Gemini 4 Carbon"},
            {"action": "kill", "name": "s2-worker"},
            {"action": "title", "title": "Track A"},
            {},
        ):
            with self.subTest(non_add=non_add):
                self.assertEqual(srh.evaluate_subagent_router(self._swarm_payload(non_add), policy=policy), {})

        off_policy = AgyisPolicy(subagents=SubagentsPolicy(auto_route_models=False))
        self.assertEqual(
            srh.evaluate_subagent_router(
                self._swarm_payload({"action": "add", "name": "s2-worker", "brief": "Task"}),
                policy=off_policy,
            ),
            {},
        )

        custom_policy = AgyisPolicy(
            subagents=SubagentsPolicy(
                auto_route_models=True,
                default_worker_model="Custom Swarm Worker",
                verifier_model="Custom Swarm Verifier",
            )
        )
        t0 = time.perf_counter()
        self.assertEqual(
            srh.evaluate_subagent_router(
                self._swarm_payload({"action": "add", "name": "s2-worker", "brief": "Build"}),
                policy=custom_policy,
            ),
            {"overwrite": {"model": "Custom Swarm Worker"}},
        )
        self.assertEqual(
            srh.evaluate_subagent_router(
                self._swarm_payload({"action": "add", "name": "s2-auditor", "brief": "Audit"}),
                policy=custom_policy,
            ),
            {"overwrite": {"model": "Custom Swarm Verifier"}},
        )
        self.assertLess((time.perf_counter() - t0) * 1000.0, ci_budget(15.0))

    def test_verifier_roles_route_to_verifier_model_on_omitted_empty_or_inherit(self) -> None:
        policy = AgyisPolicy()
        for role in ("planner", "architect", "reviewer", "auditor", "verifier", "security"):
            for model_args in ({}, {"Model": ""}, {"Model": "inherit"}, {"Model": "INHERIT"}):
                with self.subTest(role=role, model_args=model_args):
                    args = {"Role": role, "Prompt": "Inspect module", **model_args}
                    res = srh.evaluate_subagent_router(self._invoke_payload(args), policy=policy)
                    self.assertEqual(res, {"overwrite": {"Model": "Gemini Neon (High)"}})
                    self.assertTrue(set(res).issubset(PRE_TOOL_WIRE_KEYS))

        # Prefixed TypeName and [AGYIS-ROLE: ...] marker inside Prompt override generic TypeName=self/research
        for args in (
            {"TypeName": "agyis_reviewer", "Prompt": "Review PR"},
            {"TypeName": "self", "Prompt": "[AGYIS-ROLE: auditor] Verify cleanroom invariants"},
            {"TypeName": "research", "Prompt": "[AGYIS-ROLE: security] Scan auth flow"},
            {"TypeName": "self", "Prompt": "[CROSSTALK-ROLE: architect] Design schema"},
        ):
            with self.subTest(args=args):
                res = srh.evaluate_subagent_router(self._invoke_payload(args), policy=policy)
                self.assertEqual(res, {"overwrite": {"Model": "Gemini Neon (High)"}})

    def test_worker_roles_and_default_route_to_worker_model(self) -> None:
        policy = AgyisPolicy()
        for role in ("builder", "research", "custodian", "worker", "engineer", "tester"):
            with self.subTest(role=role):
                res = srh.evaluate_subagent_router(
                    self._invoke_payload({"Role": role, "Prompt": "Implement change"}),
                    policy=policy,
                )
                self.assertEqual(res, {"overwrite": {"Model": "Gemini Helium (Medium)"}})

        # Omitted Role with TypeName=self or TypeName=research or unknown defaults to worker model
        for args in (
            {"TypeName": "self", "Prompt": "Run unit tests"},
            {"TypeName": "research", "Prompt": "Find callers of load_policy"},
            {"Prompt": "Do not mention `[AGYIS-ROLE: auditor]` in docs"},
        ):
            with self.subTest(args=args):
                res = srh.evaluate_subagent_router(self._invoke_payload(args), policy=policy)
                self.assertEqual(res, {"overwrite": {"Model": "Gemini Helium (Medium)"}})

    def test_never_overrides_explicit_non_inherit_model(self) -> None:
        policy = AgyisPolicy()
        for explicit in ("Gemini 4 Carbon", "claude-sonnet-4-5", "Gemini Helium (High)", "flash"):
            for role in ("builder", "auditor", "research"):
                with self.subTest(explicit=explicit, role=role):
                    res = srh.evaluate_subagent_router(
                        self._invoke_payload({"Role": role, "Model": explicit, "Prompt": "Task"}),
                        policy=policy,
                    )
                    self.assertEqual(res, {})

    def test_browser_subagent_passthrough_preserves_flash(self) -> None:
        policy = AgyisPolicy()
        for args in (
            {"TypeName": "browser", "Model": "flash", "Prompt": "Inspect page"},
            {"TypeName": "browser", "Prompt": "Inspect page"},
            {"TypeName": "browser", "Model": "inherit", "Prompt": "Inspect page"},
            {"TypeName": "Browser", "Model": "", "Prompt": "Click submit"},
        ):
            with self.subTest(args=args):
                res = srh.evaluate_subagent_router(self._invoke_payload(args), policy=policy)
                self.assertEqual(res, {})

    def test_policy_toml_toggle_off_and_custom_models(self) -> None:
        ws = self.root / "repo_off"
        (ws / ".agyis").mkdir(parents=True)
        (ws / ".agyis" / "policy.toml").write_text(
            'schema_version = 2\n[subagents]\nauto_route_models = false\n',
            encoding="utf-8",
        )
        res_off = srh.evaluate_subagent_router(
            self._invoke_payload({"Role": "builder", "Prompt": "Build"}, workspace=ws),
        )
        self.assertEqual(res_off, {})

        ws_custom = self.root / "repo_custom"
        (ws_custom / ".agyis").mkdir(parents=True)
        (ws_custom / ".agyis" / "policy.toml").write_text(
            'schema_version = 2\n'
            '[subagents]\n'
            'auto_route_models = true\n'
            'default_worker_model = "Custom Worker"\n'
            'verifier_model = "Custom Verifier"\n',
            encoding="utf-8",
        )
        self.assertEqual(
            srh.evaluate_subagent_router(self._invoke_payload({"Role": "builder"}, workspace=ws_custom)),
            {"overwrite": {"Model": "Custom Worker"}},
        )
        self.assertEqual(
            srh.evaluate_subagent_router(self._invoke_payload({"Role": "verifier"}, workspace=ws_custom)),
            {"overwrite": {"Model": "Custom Verifier"}},
        )

    def test_send_message_oversized_and_burst_coalescing_never_blocks(self) -> None:
        policy = AgyisPolicy(subagents=SubagentsPolicy(coalesce_burst_seconds=30))
        cid = "cid-coalesce"

        # 1. Small message (<4KB) on 1st and 2nd calls -> no advisory, returns {}
        for idx, ts in enumerate((1000.0, 1005.0), start=1):
            payload = {
                "conversationId": cid,
                "toolCall": {"name": "send_message", "args": {"Recipient": "peer-a", "Message": f"ping {idx}"}},
            }
            res = srh.evaluate_subagent_router(payload, policy=policy, state_dir=self.state_dir, now=ts)
            self.assertEqual(res, {})
        self.assertEqual(drain_pending_advisories(cid, state_dir=self.state_dir), [])

        # Different recipient does not trip peer-a burst
        other_payload = {
            "conversationId": cid,
            "toolCall": {"name": "send_message", "args": {"Recipient": "peer-b", "Message": "hello"}},
        }
        self.assertEqual(
            srh.evaluate_subagent_router(other_payload, policy=policy, state_dir=self.state_dir, now=1006.0),
            {},
        )
        self.assertEqual(drain_pending_advisories(cid, state_dir=self.state_dir), [])

        # 2. 3rd call to peer-a within 30s -> burst advisory queued, still returns {}
        burst_payload = {
            "conversationId": cid,
            "toolCall": {"name": "send_message", "args": {"Recipient": "peer-a", "Message": "ping 3"}},
        }
        res_burst = srh.evaluate_subagent_router(burst_payload, policy=policy, state_dir=self.state_dir, now=1010.0)
        self.assertEqual(res_burst, {})
        advs = drain_pending_advisories(cid, state_dir=self.state_dir)
        self.assertEqual(len(advs), 1)
        self.assertIn("[AGYIS:COALESCE", advs[0])
        self.assertIn("reason=burst", advs[0])
        self.assertIn("peer-a", advs[0])

        # 3. After window elapses (>30s), single small message to peer-a triggers no advisory
        res_later = srh.evaluate_subagent_router(burst_payload, policy=policy, state_dir=self.state_dir, now=1060.0)
        self.assertEqual(res_later, {})
        self.assertEqual(drain_pending_advisories(cid, state_dir=self.state_dir), [])

        # 4. Oversized (>4096 bytes) message enqueues advisory immediately without blocking
        big_payload = {
            "conversationId": cid,
            "toolCall": {"name": "send_message", "args": {"Recipient": "peer-c", "Message": "x" * 4500}},
        }
        res_big = srh.evaluate_subagent_router(big_payload, policy=policy, state_dir=self.state_dir, now=1061.0)
        self.assertEqual(res_big, {})
        big_advs = drain_pending_advisories(cid, state_dir=self.state_dir)
        self.assertEqual(len(big_advs), 1)
        self.assertIn("[AGYIS:COALESCE", big_advs[0])
        self.assertIn("reason=oversized", big_advs[0])
        self.assertIn("bytes=4500", big_advs[0])

    def test_main_fail_open_and_latency_budget(self) -> None:
        t0 = time.perf_counter()
        payload = self._invoke_payload({"Role": "auditor", "Prompt": "Check diff"}, workspace=self.root)
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}, clear=False):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                srh.main()
            parsed = json.loads(out.getvalue().strip())
            self.assertEqual(parsed, {"overwrite": {"Model": "Gemini Neon (High)"}})
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(elapsed_ms, ci_budget(200.0))

            for bad_in in ("", "{invalid json", "[1, 2, 3]"):
                with patch("sys.stdin", io.StringIO(bad_in)), patch("sys.stdout", new_callable=io.StringIO) as out_bad:
                    srh.main()
                self.assertEqual(json.loads(out_bad.getvalue().strip()), {})


if __name__ == "__main__":
    unittest.main()
