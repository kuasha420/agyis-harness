# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and CLI contract tests for Watchtower D6 /crosstalk auto-heal."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from harness.cli_parsers_crosstalk import register_crosstalk_parser
from harness.commands.crosstalk import _handle_autoheal, cmd_crosstalk
from harness.crosstalk.autoheal import (
    ALLOWED_KINDS,
    DEFAULT_POLICY,
    _local_tz,
    default_handoff_runner,
    evaluate_gate,
    extract_preflight_summary,
    format_autoheal_report,
    is_eligible_item,
    load_ledger,
    load_policy,
    run_dispatch_cycle,
    update_policy,
)

pytestmark = pytest.mark.unit


def _health_p0(
    iid: str = "health:telemetry_db_stall",
    *,
    kind: str = "health",
    tier: str = "p0",
    eligible: object = True,
) -> dict:
    return {
        "id": iid,
        "kind": kind,
        "tier": tier,
        "title": "Telemetry ingestion stalled",
        "sub": "Last row 4h behind latest transcript",
        "remediation": {
            "eligible": eligible,
            "target_project": "agyis-harness",
            "role": "investigator",
            "title": "Heal telemetry ingestion stall",
            "summary": "telemetry.db lag exceeded threshold",
            "task": "Inspect agyis-sync service configuration and verify telemetry.db ingestion.",
        },
    }


def _ok_handoff_resp(*, send: bool, cid: str = "11111111-2222-3333-4444-555555555555") -> dict:
    return {
        "success": True,
        "status": "dispatched" if send else "dry_run",
        "blocked": False,
        "sandbox_blocked": False,
        "dry_run": not send,
        "conversation_id": cid if send else None,
        "hop": 1,
        "max_hops": 2,
        "target": {"status": "resolved", "name": "agyis-harness"},
        "redaction": {
            "dirtyroom_detected": False,
            "has_blocked_refs": False,
            "blocked_categories": [],
            "secrets_redacted": 0,
            "paths_anonymized": 1,
        },
    }


class TestCrosstalkAutoheal(unittest.TestCase):
    """Validates allowlist isolation, D6 preflight blocks, cooldown/daily cap, reconciliation, and CLI."""

    def test_allowlist_hard_rejects_repo_and_thread_p0_items(self) -> None:
        self.assertEqual(ALLOWED_KINDS, frozenset({"health", "env"}))
        repo_wip = _health_p0("repo:dirty_wip", kind="repo", tier="p0", eligible=True)
        thread_p0 = _health_p0("thread:stale_session", kind="thread", tier="p0", eligible=True)
        p1_health = _health_p0("health:minor", kind="health", tier="p1", eligible=True)
        truthy_non_bool = _health_p0("health:str_flag", kind="health", tier="p0", eligible="yes")
        empty_id = _health_p0("", kind="health", tier="p0", eligible=True)
        blank_id = _health_p0("   ", kind="env", tier="p0", eligible=True)
        env_ok = _health_p0("env:disk_low", kind="env", tier="p0", eligible=True)

        self.assertFalse(is_eligible_item(repo_wip))
        self.assertFalse(is_eligible_item(thread_p0))
        self.assertFalse(is_eligible_item(p1_health))
        self.assertFalse(is_eligible_item(truthy_non_bool))
        self.assertFalse(is_eligible_item(empty_id))
        self.assertFalse(is_eligible_item(blank_id))
        self.assertTrue(is_eligible_item(env_ok))

        calls: list[bool] = []

        def fake_runner(item, policy, *, send: bool) -> dict:
            calls.append(send)
            return _ok_handoff_resp(send=send)

        with tempfile.TemporaryDirectory() as tmp:
            out = run_dispatch_cycle(
                {"items": [repo_wip, thread_p0, p1_health, empty_id, blank_id]},
                mode="send",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_000.0,
            )
            self.assertEqual(calls, [])
            self.assertEqual(out["results"], [])

    def test_default_policy_is_disarmed_dry_run_until_armed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pol = load_policy(state_dir=tmp)
            self.assertFalse(pol["armed"])
            self.assertFalse(pol["paused"])
            self.assertEqual(pol["cooldown_s"], DEFAULT_POLICY["cooldown_s"])

            calls: list[bool] = []

            def fake_runner(item, policy, *, send: bool) -> dict:
                calls.append(send)
                return _ok_handoff_resp(send=send)

            state = {"items": [_health_p0()]}
            out_disarmed = run_dispatch_cycle(
                state,
                mode="auto",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_000.0,
            )
            self.assertEqual(out_disarmed["mode"], "dry_run")
            self.assertEqual(calls, [False])
            self.assertEqual(out_disarmed["results"][0]["action"], "DRY_RUN_OK")

            armed = update_policy(arm=True, state_dir=tmp)
            self.assertTrue(armed["armed"])
            out_armed = run_dispatch_cycle(
                state,
                mode="auto",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_060.0,
            )
            self.assertEqual(out_armed["mode"], "armed")
            self.assertEqual(calls, [False, False, True])
            self.assertEqual(out_armed["results"][0]["action"], "DISPATCHED")

        with self.subTest("local_tz_preserves_non_utc_offset"):
            non_utc = datetime.timezone(datetime.timedelta(hours=6))
            for fake_tz, expected_tz in ((non_utc, non_utc), (None, datetime.timezone.utc)):
                class _FakeDT:
                    @staticmethod
                    def now():
                        return SimpleNamespace(astimezone=lambda: SimpleNamespace(tzinfo=fake_tz))

                fake_mod = SimpleNamespace(datetime=_FakeDT, timezone=datetime.timezone)
                with patch("harness.crosstalk.autoheal.datetime", fake_mod):
                    self.assertEqual(_local_tz(), expected_tz)

    def test_mandatory_d6_preflight_blocks_before_send(self) -> None:
        block_cases = [
            ("dirtyroom", {"success": True, "status": "dry_run", "redaction": {"dirtyroom_detected": True}}),
            ("secrets", {"success": True, "status": "dry_run", "redaction": {"blocked_categories": ["secrets"]}}),
            ("sandbox", {"success": True, "status": "dry_run", "sandbox_blocked": True}),
            ("blocked_refs", {"success": True, "status": "dry_run", "redaction": {"has_blocked_refs": True}}),
            ("status_blocked", {"success": False, "status": "blocked", "blocked": True}),
            ("unexpected_status", {"success": True, "status": "unexpected"}),
            ("missing_status", {"success": True}),
        ]
        for label, resp in block_cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                calls: list[bool] = []

                def blocking_runner(item, policy, *, send: bool, _resp=resp) -> dict:
                    calls.append(send)
                    return dict(_resp)

                out = run_dispatch_cycle(
                    {"items": [_health_p0()]},
                    mode="send",
                    state_dir=tmp,
                    runner=blocking_runner,
                    now_ts=1_700_000_000.0,
                )
                self.assertEqual(calls, [False])
                self.assertEqual(len(out["results"]), 1)
                self.assertEqual(out["results"][0]["action"], "BLOCKED_D6")
                self.assertFalse(extract_preflight_summary(resp)["ok"])

        # Live send must require status == "dispatched" even if success=True and cid is present
        with tempfile.TemporaryDirectory() as tmp:
            def bad_send_runner(item, policy, *, send: bool) -> dict:
                if not send:
                    return _ok_handoff_resp(send=False)
                return {**_ok_handoff_resp(send=True, cid="cid-bad-status"), "status": "unexpected"}

            out_fail = run_dispatch_cycle(
                {"items": [_health_p0()]},
                mode="send",
                state_dir=tmp,
                runner=bad_send_runner,
                now_ts=1_700_000_000.0,
            )
            self.assertEqual(out_fail["results"][0]["action"], "SEND_FAILED")

    def test_cooldown_daily_cap_pause_and_resolved_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls: list[bool] = []
            seq = 0

            def fake_runner(item, policy, *, send: bool) -> dict:
                nonlocal seq
                calls.append(send)
                if send:
                    seq += 1
                return _ok_handoff_resp(send=send, cid=f"cid-000{seq}")

            item = _health_p0()
            t0 = 1_700_000_000.0

            # 1st live dispatch succeeds
            out1 = run_dispatch_cycle({"items": [item]}, mode="send", state_dir=tmp, runner=fake_runner, now_ts=t0)
            self.assertEqual(out1["results"][0]["action"], "DISPATCHED")
            self.assertEqual(out1["results"][0]["conversation_id"], "cid-0001")
            self.assertEqual(calls, [False, True])

            # Within 7200s cooldown -> skipped, runner not invoked
            out_cd = run_dispatch_cycle(
                {"items": [item]}, mode="send", state_dir=tmp, runner=fake_runner, now_ts=t0 + 1800
            )
            self.assertEqual(out_cd["results"][0]["action"], "SKIPPED")
            self.assertTrue(out_cd["results"][0]["reason"].startswith("COOLDOWN("))
            self.assertEqual(calls, [False, True])

            # 2nd and 3rd dispatches after cooldowns reach daily cap 3/3 (within same local day via small cooldown)
            pol = load_policy(state_dir=tmp)
            pol["cooldown_s"] = 60
            from harness.crosstalk.autoheal import save_policy

            save_policy(pol, state_dir=tmp)
            out2 = run_dispatch_cycle({"items": [item]}, mode="send", state_dir=tmp, runner=fake_runner, now_ts=t0 + 120)
            out3 = run_dispatch_cycle({"items": [item]}, mode="send", state_dir=tmp, runner=fake_runner, now_ts=t0 + 240)
            self.assertEqual(out2["results"][0]["action"], "DISPATCHED")
            self.assertEqual(out3["results"][0]["action"], "DISPATCHED")

            # 4th dispatch same day hits DAILY_CAP(3/3)
            out_cap = run_dispatch_cycle(
                {"items": [item]}, mode="send", state_dir=tmp, runner=fake_runner, now_ts=t0 + 360
            )
            self.assertEqual(out_cap["results"][0]["action"], "SKIPPED")
            self.assertEqual(out_cap["results"][0]["reason"], "DAILY_CAP(3/3)")

            # Pause circuit breaker supersedes readiness
            update_policy(pause=True, state_dir=tmp)
            ok_gate, reason = evaluate_gate(item, {"records": {}}, load_policy(state_dir=tmp), t0 + 90000)
            self.assertFalse(ok_gate)
            self.assertEqual(reason, "PAUSED")
            update_policy(resume=True, state_dir=tmp)

            # Once P0 clears from items, DISPATCHED auto-reconciles to RESOLVED
            out_res = run_dispatch_cycle({"items": []}, mode="dry_run", state_dir=tmp, runner=fake_runner, now_ts=t0 + 500)
            self.assertEqual(out_res["resolved"], ["health:telemetry_db_stall"])
            ledger = load_ledger(state_dir=tmp)
            self.assertEqual(ledger["records"]["health:telemetry_db_stall"]["status"], "RESOLVED")
            report = format_autoheal_report(out_res)
            self.assertIn("RESOLVED: health:telemetry_db_stall", report)

            # Cleared DRY_RUN ghost record (daily_count == 0) is pruned automatically once its P0 disappears
            dry_ghost_item = _health_p0("env:systemd_failed:ghost.service", kind="env", tier="p0", eligible=True)
            run_dispatch_cycle({"items": [dry_ghost_item]}, mode="dry_run", state_dir=tmp, runner=fake_runner, now_ts=t0 + 600)
            self.assertIn("env:systemd_failed:ghost.service", load_ledger(state_dir=tmp)["records"])
            run_dispatch_cycle({"items": []}, mode="dry_run", state_dir=tmp, runner=fake_runner, now_ts=t0 + 700)
            self.assertNotIn("env:systemd_failed:ghost.service", load_ledger(state_dir=tmp)["records"])

    def test_default_runner_calls_handoff_conversation_directly(self) -> None:
        item = _health_p0()
        with patch("harness.crosstalk.autoheal.handoff_conversation", return_value=_ok_handoff_resp(send=False)) as mock_hc:
            res = default_handoff_runner(item, DEFAULT_POLICY, send=False)
        self.assertTrue(res["success"])
        mock_hc.assert_called_once()
        kwargs = mock_hc.call_args.kwargs
        self.assertEqual(kwargs["target"], "agyis-harness")
        self.assertEqual(kwargs["intent"], "handoff")
        self.assertEqual(kwargs["role_hint"], "investigator")
        self.assertEqual(kwargs["max_hops"], 2)
        self.assertEqual(kwargs["tags"], ["watchtower-autoheal", "env-health", "p0"])
        self.assertTrue(kwargs["strict"])
        self.assertTrue(kwargs["dry_run"])

    def test_cli_autoheal_policy_and_dry_run_json(self) -> None:
        parser = argparse.ArgumentParser(prog="agyis")
        sub = parser.add_subparsers(dest="subcommand")
        register_crosstalk_parser(sub)

        with tempfile.TemporaryDirectory() as tmp:
            for flag, expect_armed, expect_paused in (
                ("--arm", True, False),
                ("--pause", True, True),
                ("--resume", True, False),
                ("--disarm", False, False),
            ):
                args = parser.parse_args(["crosstalk", "autoheal", flag, "--state-dir", tmp, "--json"])
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cmd_crosstalk(args)
                self.assertEqual(rc, 0)
                parsed = json.loads(buf.getvalue())
                self.assertEqual(parsed["policy_updated"]["armed"], expect_armed)
                self.assertEqual(parsed["policy_updated"]["paused"], expect_paused)

            class _FakeEngine:
                def get_state(self, force_slow: bool = False) -> dict:
                    return {"items": [_health_p0()]}

            args_dry = parser.parse_args(["crosstalk", "autoheal", "--dry-run", "--state-dir", tmp, "--json"])
            buf = io.StringIO()
            with (
                patch("harness.watchtower.engine.get_default_engine", return_value=_FakeEngine()),
                patch("harness.crosstalk.autoheal.handoff_conversation", return_value=_ok_handoff_resp(send=False)),
                contextlib.redirect_stdout(buf),
            ):
                rc = cmd_crosstalk(args_dry)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["mode"], "dry_run")
            self.assertEqual(payload["results"][0]["action"], "DRY_RUN_OK")
            self.assertEqual(Path(payload["policy_path"]).parent, Path(tmp))

            with self.subTest("handle_autoheal_default_attrs"), tempfile.TemporaryDirectory() as default_tmp:
                class _EmptyEngine:
                    def get_state(self, force_slow: bool = False) -> dict:
                        return {"items": []}

                buf_def = io.StringIO()
                with (
                    patch("harness.watchtower.engine.get_default_engine", return_value=_EmptyEngine()),
                    contextlib.redirect_stdout(buf_def),
                ):
                    rc_def = _handle_autoheal(
                        SimpleNamespace(state_dir=default_tmp, dry_run=True, json=True),
                        is_json=True,
                    )
                self.assertEqual(rc_def, 0)
                def_payload = json.loads(buf_def.getvalue())
                self.assertEqual(def_payload["mode"], "dry_run")
                self.assertNotIn("policy_updated", def_payload)
                self.assertFalse(load_policy(state_dir=default_tmp)["armed"])

            # Mutually exclusive flags must fail CLI parse cleanly
            for bad_argv in (
                ["crosstalk", "autoheal", "--arm", "--disarm"],
                ["crosstalk", "autoheal", "--pause", "--resume"],
            ):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as cm:
                    parser.parse_args(bad_argv)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("not allowed with argument", err_buf.getvalue())

    def test_scoped_single_item_autoheal_and_allowlist_rejection(self) -> None:
        item_a = _health_p0("health:telemetry_db_stall", kind="health", tier="p0", eligible=True)
        item_b = _health_p0("env:systemd_failed:agyis-sync.service", kind="env", tier="p0", eligible=True)
        repo_p0 = _health_p0("repo:dirty_wip", kind="repo", tier="p0", eligible=True)
        state = {"items": [item_a, item_b, repo_p0]}

        with tempfile.TemporaryDirectory() as tmp:
            dispatched_ids: list[tuple[str, bool]] = []

            def fake_runner(item, policy, *, send: bool) -> dict:
                dispatched_ids.append((item["id"], send))
                return _ok_handoff_resp(send=send, cid=f"cid-{item['id']}")

            # 1. Scoped item_id processes ONLY item_b, leaving item_a untouched
            out_scoped = run_dispatch_cycle(
                state,
                mode="send",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_000.0,
                item_id="env:systemd_failed:agyis-sync.service",
            )
            self.assertTrue(out_scoped["ok"])
            self.assertEqual(len(out_scoped["results"]), 1)
            self.assertEqual(out_scoped["results"][0]["id"], "env:systemd_failed:agyis-sync.service")
            self.assertEqual(out_scoped["results"][0]["action"], "DISPATCHED")
            self.assertEqual(
                dispatched_ids,
                [("env:systemd_failed:agyis-sync.service", False), ("env:systemd_failed:agyis-sync.service", True)],
            )

            # 2. Scoped cooldown prevents second dispatch of item_b
            out_cd = run_dispatch_cycle(
                state,
                mode="send",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_300.0,
                item_id="env:systemd_failed:agyis-sync.service",
            )
            self.assertTrue(out_cd["ok"])
            self.assertEqual(out_cd["results"][0]["action"], "SKIPPED")
            self.assertTrue(out_cd["results"][0]["reason"].startswith("COOLDOWN("))

            # 3. Ineligible repo P0 and missing item are rejected with ok=False without dispatching,
            #    while resolved reconciliation still executes when item_b clears
            dispatched_ids.clear()
            out_rej = run_dispatch_cycle(
                {"items": [item_a, repo_p0]},
                mode="send",
                state_dir=tmp,
                runner=fake_runner,
                now_ts=1_700_000_600.0,
                item_id="repo:dirty_wip",
            )
            self.assertFalse(out_rej["ok"])
            self.assertIn("not eligible for D6 auto-heal", out_rej["error"])
            self.assertEqual(out_rej["results"], [])
            self.assertEqual(out_rej["resolved"], ["env:systemd_failed:agyis-sync.service"])
            self.assertEqual(dispatched_ids, [])
            self.assertIn("ERROR:", format_autoheal_report(out_rej))

            # 4. CLI --item routes cleanly and returns exit 1 on ineligible item
            parser = argparse.ArgumentParser(prog="agyis")
            sub = parser.add_subparsers(dest="subcommand")
            register_crosstalk_parser(sub)

            class _FakeEngine:
                def get_state(self, force_slow: bool = False) -> dict:
                    return state

            args_ok = parser.parse_args([
                "crosstalk", "autoheal", "--dry-run", "--item", "health:telemetry_db_stall", "--state-dir", tmp, "--json",
            ])
            buf_ok = io.StringIO()
            with (
                patch("harness.watchtower.engine.get_default_engine", return_value=_FakeEngine()),
                patch("harness.crosstalk.autoheal.handoff_conversation", return_value=_ok_handoff_resp(send=False)),
                contextlib.redirect_stdout(buf_ok),
            ):
                rc_ok = cmd_crosstalk(args_ok)
            self.assertEqual(rc_ok, 0)
            payload_ok = json.loads(buf_ok.getvalue())
            self.assertTrue(payload_ok["ok"])
            self.assertEqual([r["id"] for r in payload_ok["results"]], ["health:telemetry_db_stall"])

            args_bad = parser.parse_args([
                "crosstalk", "autoheal", "--send", "--item", "repo:dirty_wip", "--state-dir", tmp, "--json",
            ])
            buf_bad = io.StringIO()
            with (
                patch("harness.watchtower.engine.get_default_engine", return_value=_FakeEngine()),
                contextlib.redirect_stdout(buf_bad),
            ):
                rc_bad = cmd_crosstalk(args_bad)
            self.assertEqual(rc_bad, 1)
            self.assertFalse(json.loads(buf_bad.getvalue())["ok"])

            # 5. Combining policy flag (--arm) with --item must proceed to dispatch, not short-circuit
            args_arm_item = parser.parse_args([
                "crosstalk", "autoheal", "--arm", "--item", "health:telemetry_db_stall", "--state-dir", tmp, "--json",
            ])
            buf_ai = io.StringIO()
            with (
                patch("harness.watchtower.engine.get_default_engine", return_value=_FakeEngine()),
                patch("harness.crosstalk.autoheal.handoff_conversation", return_value=_ok_handoff_resp(send=False)),
                contextlib.redirect_stdout(buf_ai),
            ):
                rc_ai = cmd_crosstalk(args_arm_item)
            self.assertEqual(rc_ai, 0)
            payload_ai = json.loads(buf_ai.getvalue())
            self.assertNotIn("policy_updated", payload_ai)
            self.assertEqual([r["id"] for r in payload_ai["results"]], ["health:telemetry_db_stall"])
            self.assertTrue(load_policy(state_dir=tmp)["armed"])


if __name__ == "__main__":
    unittest.main()
