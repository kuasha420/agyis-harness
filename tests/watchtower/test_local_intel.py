# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for shared Local Gemma LiteRT runtime and Watchtower v2.1.2 local_intel."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from harness.cli import build_parser
from harness.commands.gui import cmd_gui
from harness.llm.client import LocalLlmClient, LocalLlmConfig, LocalLlmResponse
from harness.llm.litert import (
    run_local_gemma_json,
)
from harness.watchtower.local_intel import (
    MAX_BRIEF_DIGEST_BYTES,
    build_fleet_brief_digest,
    generate_personalized_fleet_brief,
    synthesize_heuristic_brief,
)

pytestmark = pytest.mark.unit


def _sample_state(*, with_p0s: bool = True, sleep_hours: int = 7, psy_score: int = 42, cache_hit: float = 88.5) -> dict:
    items = []
    if with_p0s:
        items.extend([
            {
                "id": "env:systemd_failed:agyis-sync.service",
                "kind": "env",
                "tier": "p0",
                "badge": "P0 · ENV",
                "title": "systemd service failed: agyis-sync.service",
                "sub": "Critical user daemon in failed state — auto-heal eligible",
                "age": "now",
                "remediation": {
                    "eligible": True,
                    "target_project": "agyis-harness",
                    "title": "Auto-Heal: failed user service agyis-sync.service",
                    "task": "Inspect status and restart non-destructively.",
                },
            },
            {
                "id": "health:telemetry_db_stall",
                "kind": "health",
                "tier": "p0",
                "badge": "P0 · HEALTH",
                "title": "agyis telemetry.db ingestion stalled",
                "sub": "Last session row 3h behind latest transcript",
                "age": "3h",
                "remediation": {
                    "eligible": True,
                    "target_project": "agyis-harness",
                    "title": "Auto-Heal: telemetry stall",
                    "task": "Check agyis-sync.service",
                },
            },
            {
                "id": "repo:~/Dev/app-dirty",
                "kind": "repo",
                "tier": "p0",
                "badge": "P0 · STALE WIP",
                "title": "~/Dev/app-dirty",
                "sub": "main@abc1234 · 4 dirty, 1 unpushed",
                "age": "2h",
            },
            {
                "id": "repo:~/Dev/app-wt",
                "kind": "repo",
                "tier": "p0",
                "badge": "P0 · WT",
                "title": "~/Dev/app-wt",
                "sub": "main@def5678 · 2 unmerged wt",
                "age": "1h",
            },
            {
                "id": "thread:11111111-1111-1111-1111-111111111111",
                "kind": "thread",
                "tier": "p0",
                "badge": "P0 · ASK",
                "title": "Deploy migration question",
                "sub": "Operator input or recovery needed",
                "age": "15m",
            },
        ])
    items.extend([
        {
            "id": "thread:22222222-2222-2222-2222-222222222222",
            "kind": "thread",
            "tier": "p1",
            "badge": "P1 · RUN",
            "title": "Watchtower backend implementation",
            "sub": "Antigravity · 42 steps",
            "age": "2m",
        },
        {
            "id": "thread:33333333-3333-3333-3333-333333333333",
            "kind": "thread",
            "tier": "p2",
            "badge": "P2 · COOL",
            "title": "Cooling thread",
            "sub": "Cooling · 10 steps",
            "age": "55m",
        },
    ])
    p0 = sum(1 for i in items if i["tier"] == "p0")
    p1 = sum(1 for i in items if i["tier"] == "p1")
    p2 = sum(1 for i in items if i["tier"] == "p2")
    return {
        "counts": {"p0": p0, "p1": p1, "p2": p2, "retired": 0, "priority": p0 + p1},
        "items": items,
        "metrics_24h": {
            "total_tokens_m": 120.5,
            "cache_hit_pct": cache_hit,
            "commits_24h": 6,
            "steps_24h": 480,
            "active_transcripts_24h": 8,
            "max_gen": 2,
            "sleep_hours": sleep_hours,
            "hourly_24h": [["00", 5, "active"] for _ in range(24)],
        },
        "vibe": {"score": 84, "sleep_hours": sleep_hours, "label": "Recharged" if sleep_hours >= 6 else "No-Sleep Grind"},
        "psychosis": {
            "score": psy_score,
            "tier": "Terminal Velocity" if psy_score >= 75 else "Prompt Curious",
            "short_tier": "Term. Vel." if psy_score >= 75 else "Prompting",
            "tooltip": "Long tooltip that should not enter compact digest.",
        },
        "health": {
            "telemetry_db_ok": not with_p0s,
            "telemetry_db_lag_s": 10800 if with_p0s else None,
            "failed_critical_units": ["agyis-sync.service"] if with_p0s else [],
            "disk_free_gb": 120.0,
            "disk_free_pct": 42.0,
            "watched_repos": 4,
        },
        "dispatches": {"mode": "dry_run", "records": []},
    }


class _FakeLlmClient:
    def __init__(self, reply_obj: dict | str | None, *, ok: bool = True, offline: bool = False, model: str = "ollama-gemma4:26b") -> None:
        self.config = LocalLlmConfig(base_url="http://127.0.0.1:11434/v1", model=model)
        self._reply_obj = reply_obj
        self._ok = ok
        self._offline = offline
        self.calls = 0

    def chat_completion(self, messages, *, json_mode: bool = False, max_tokens=None, temperature=None, model=None) -> LocalLlmResponse:
        self.calls += 1
        del messages, json_mode, max_tokens, temperature, model
        if not self._ok:
            return LocalLlmResponse(ok=False, offline=self._offline, model=self.config.model, error="offline" if self._offline else "http error")
        content = self._reply_obj if isinstance(self._reply_obj, str) else json.dumps(self._reply_obj)
        return LocalLlmResponse(ok=True, content=content, model=self.config.model, latency_ms=12.4)


class TestLocalGemmaRuntimeAndIntel(unittest.TestCase):  # agyis: no-smell SM006 (2 harness.llm.* tests relocated intact to tests/llm/test_litert_opt_in.py)
    """Hermetic unit tests for LiteRT runtime detection, digest hygiene, synthesis, and routing."""

    def test_build_fleet_brief_digest_redacts_anonymizes_and_caps_size(self) -> None:
        fake_home = Path("/home/tester_alice")
        state = _sample_state(with_p0s=True)
        # Inject secrets, home paths, and extra items
        state["items"][0]["sub"] = "Token ghp_abcdefghijklmnopqrstuvwxyz123456 in /home/tester_alice/Dev/secret"
        for idx in range(12):
            state["items"].append({
                "id": f"thread:extra-{idx}",
                "kind": "thread",
                "tier": "p1",
                "badge": "P1 · RUN",
                "title": f"Extra item {idx} " + ("x" * 200),
                "sub": "Authorization: Bearer supersecretvalue12345 " + ("y" * 200),
                "age": "5m",
            })

        digest = build_fleet_brief_digest(state, home_dir=fake_home)
        raw_bytes = json.dumps(digest, ensure_ascii=True).encode("utf-8")
        self.assertLessEqual(len(raw_bytes), MAX_BRIEF_DIGEST_BYTES)
        self.assertNotIn("hourly_24h", digest["metrics_24h"])
        self.assertNotIn("tooltip", digest["psychosis"])
        self.assertLessEqual(len(digest["items"]), 8)
        self.assertTrue(all(it["tier"] in ("p0", "p1") for it in digest["items"]))
        serialized = raw_bytes.decode("utf-8")
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", serialized)
        self.assertNotIn("supersecretvalue12345", serialized)
        self.assertNotIn("/home/tester_alice", serialized)
        self.assertIn("~/Dev/secret", serialized)
        self.assertTrue(digest["items"][0]["auto_heal_eligible"])
        self.assertFalse(digest["items"][2]["auto_heal_eligible"])
        self.assertEqual(digest["dispatches"]["mode"], "dry_run")

    def test_synthesize_heuristic_brief_p0_and_clean_modes(self) -> None:
        rt = {"active_backend": "heuristic", "model": "heuristic-v2", "litert_ready": False, "local_openai_ready": False}
        brief = synthesize_heuristic_brief(_sample_state(with_p0s=True, sleep_hours=2, psy_score=82), rt)
        self.assertLessEqual(len(brief["verdict"]), 180)
        self.assertLessEqual(len(brief["focus"]), 80)
        self.assertLessEqual(len(brief["operator_coaching"]), 220)
        self.assertIn("P0", brief["verdict"])
        self.assertIn("agyis-sync.service", brief["verdict"])
        self.assertIn("sleep", brief["operator_coaching"].lower())
        self.assertEqual(len(brief["recommendations"]), 3)
        self.assertTrue(brief["recommendations"][0]["auto_heal_eligible"])
        self.assertFalse(brief["recommendations"][2]["auto_heal_eligible"])
        self.assertIn("env:systemd_failed:agyis-sync.service", brief["item_hints"])
        self.assertIn("repo:~/Dev/app-wt", brief["item_hints"])
        self.assertIn("git-worktree-ops", brief["item_hints"]["repo:~/Dev/app-wt"])
        self.assertIn("thread:11111111-1111-1111-1111-111111111111", brief["item_hints"])

        clean_state = _sample_state(with_p0s=False, sleep_hours=8, psy_score=20, cache_hit=94.0)
        clean_state["items"] = []
        clean_state["counts"] = {"p0": 0, "p1": 0, "p2": 0, "retired": 0, "priority": 0}
        clean_brief = synthesize_heuristic_brief(clean_state, rt)
        self.assertIn("Clean fleet", clean_brief["verdict"])
        self.assertEqual(clean_brief["recommendations"], [])

    def test_generate_personalized_fleet_brief_litert_openai_heuristic_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "wt_state"
            state_dir.mkdir()
            # Pre-seed macro_verdict.json with tick=3 and muted_ids that must be preserved
            (state_dir / "macro_verdict.json").write_text(
                json.dumps({"tick": 3, "muted_ids": ["thread:keep-muted"]}),
                encoding="utf-8",
            )
            state = _sample_state(with_p0s=True)

            # 1. LiteRT injected runner succeeds, increments tick -> 4, preserves muted_ids, enforces allowlist on recs
            def ok_litert(digest: dict, model_name: str) -> dict:
                self.assertIn("counts", digest)
                self.assertTrue(model_name)
                return {
                    "verdict": "LiteRT verdict: heal agyis-sync.service and clear stale WIP.",
                    "focus": "Auto-heal agyis-sync.service",
                    "operator_coaching": "Good rest — resolve 2 infra P0s first.",
                    "recommendations": [
                        {"priority": "p0", "item_id": "env:systemd_failed:agyis-sync.service", "action": "Heal unit", "auto_heal_eligible": True},
                        # LLM tries to mark repo item auto_heal_eligible=True -> must be clamped to False!
                        {"priority": "p0", "item_id": "repo:~/Dev/app-dirty", "action": "Commit WIP", "auto_heal_eligible": True},
                    ],
                    "item_hints": {"env:systemd_failed:agyis-sync.service": "Restart unit via D6 auto-heal."},
                }

            b1 = generate_personalized_fleet_brief(
                state,
                state_dir=state_dir,
                prefer_backend="auto",
                litert_runner=ok_litert,
                persist=True,
                now_ts=1_700_000_000.0,
                home_dir=root,
            )
            self.assertEqual(b1["tick"], 4)
            self.assertEqual(b1["backend"], "litert")
            self.assertEqual(b1["cost_usd"], 0.0)
            self.assertEqual(b1["muted_ids"], ["thread:keep-muted"])
            self.assertTrue(b1["recommendations"][0]["auto_heal_eligible"])
            self.assertFalse(b1["recommendations"][1]["auto_heal_eligible"])
            persisted = json.loads((state_dir / "macro_verdict.json").read_text(encoding="utf-8"))
            self.assertEqual(persisted["tick"], 4)
            self.assertEqual(persisted["muted_ids"], ["thread:keep-muted"])

            # 2. Malformed LiteRT output falls back to LocalLlmClient OpenAI-compat
            fake_openai = _FakeLlmClient({
                "verdict": "OpenAI-compat verdict: heal telemetry stall.",
                "focus": "Restore telemetry.db sync",
                "operator_coaching": "Keep WIP scoped.",
            })
            b2 = generate_personalized_fleet_brief(
                state,
                state_dir=state_dir,
                prefer_backend="auto",
                litert_runner=lambda _d, _m: {"unexpected": 123},
                llm_client=fake_openai,
                persist=True,
                now_ts=1_700_000_060.0,
                home_dir=root,
            )
            self.assertEqual(b2["tick"], 5)
            self.assertEqual(b2["backend"], "local_openai")
            self.assertEqual(b2["model"], "ollama-gemma4:26b")
            self.assertEqual(fake_openai.calls, 1)
            self.assertTrue(b2["recommendations"])  # Filled from heuristic defaults when omitted

            # 3. Both LiteRT and OpenAI fail -> deterministic $0 heuristic fallback
            bad_openai = _FakeLlmClient(None, ok=False, offline=True)
            b3 = generate_personalized_fleet_brief(
                state,
                state_dir=state_dir,
                prefer_backend="auto",
                litert_runner=lambda _d, _m: None,
                llm_client=bad_openai,
                persist=False,
                now_ts=1_700_000_120.0,
                home_dir=root,
            )
            self.assertEqual(b3["backend"], "heuristic")
            self.assertEqual(b3["model"], "heuristic-v2")
            self.assertEqual(b3["cost_usd"], 0.0)
            # persist=False leaves macro_verdict.json at tick 5
            self.assertEqual(json.loads((state_dir / "macro_verdict.json").read_text(encoding="utf-8"))["tick"], 5)

            # 4. LiteRT CLI subprocess path works end-to-end when model + CLI exist
            fake_model = root / ".litert-lm" / "models" / "gemma4-26b" / "model.litertlm"
            fake_model.parent.mkdir(parents=True)
            fake_model.write_bytes(b"litert")
            proc_out = subprocess.CompletedProcess(
                args=["litert-lm", "run", str(fake_model)],
                returncode=0,
                stdout='```json\n{"verdict": "CLI LiteRT OK", "focus": "Ship v2.1.2"}\n```',
                stderr="",
            )
            with (
                patch("harness.llm.litert.shutil.which", return_value="/usr/bin/litert-lm"),
                patch("harness.llm.litert.subprocess.run", return_value=proc_out),
            ):
                res_cli = run_local_gemma_json("hello", prefer_backend="litert", home_dir=root)
            self.assertTrue(res_cli.ok)
            self.assertEqual(res_cli.backend, "litert")
            self.assertEqual(res_cli.parsed["verdict"], "CLI LiteRT OK")

            with self.assertRaises(ValueError):
                generate_personalized_fleet_brief(state, prefer_backend="invalid_backend", persist=False)

    # agyis: no-smell SM006 (test_shared_litert_stack_across_audit_scorer_and_re_summarize relocated intact to tests/llm/test_litert_opt_in.py)
    def test_cli_gui_gemma_brief_json_and_text(self) -> None:
        parser = build_parser()
        parsed = parser.parse_args(["gui", "--watchtower", "--gemma-brief", "--json"])
        self.assertTrue(parsed.gemma_brief)
        self.assertTrue(parsed.watchtower)
        self.assertTrue(parsed.json)

        from dataclasses import FrozenInstanceError
        from harness.llm.litert import LocalGemmaResult
        res_frozen = LocalGemmaResult(ok=False)
        with self.assertRaises(FrozenInstanceError):
            res_frozen.ok = True  # type: ignore[misc]

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            force_slow_calls: list[bool] = []
            def _get_state(force_slow: bool = False) -> dict:
                force_slow_calls.append(force_slow)
                return _sample_state(with_p0s=True)
            fake_engine = SimpleNamespace(get_state=_get_state)
            with (
                patch("harness.watchtower.engine.get_default_engine", return_value=fake_engine),
                patch("harness.llm.litert.shutil.which", return_value=None),
                patch("harness.llm.litert.importlib.util.find_spec", return_value=None),
                patch.object(LocalLlmClient, "health_check", return_value=LocalLlmResponse(ok=False, offline=True)),
                patch.dict(os.environ, {"WATCHTOWER_STATE_DIR": str(state_dir), "AGYIS_LITERT_MODEL_PATH": ""}, clear=False),
            ):
                buf_json = io.StringIO()
                with contextlib.redirect_stdout(buf_json):
                    rc_json = cmd_gui(parsed)
                self.assertEqual(rc_json, 0)
                data = json.loads(buf_json.getvalue())
                self.assertEqual(data["backend"], "heuristic")
                self.assertEqual(data["cost_usd"], 0.0)
                self.assertIn("verdict", data)

                buf_txt = io.StringIO()
                args_txt = parser.parse_args(["gui", "--gemma-brief"])
                with contextlib.redirect_stdout(buf_txt):
                    rc_txt = cmd_gui(args_txt)
                self.assertEqual(rc_txt, 0)
                self.assertIn("Watchtower Personalized Fleet Brief", buf_txt.getvalue())
                self.assertEqual(force_slow_calls, [True, True])

                # Explicit --backend flag on cmd_gui forwards non-default backend (kills logical_swap on gui.py:100)
                buf_heur = io.StringIO()
                args_heur = parser.parse_args(["gui", "--gemma-brief", "--backend", "heuristic", "--json"])
                with (
                    patch("harness.watchtower.local_intel.run_local_gemma_json", wraps=run_local_gemma_json) as spy_run,
                    contextlib.redirect_stdout(buf_heur),
                ):
                    rc_heur = cmd_gui(args_heur)
                self.assertEqual(rc_heur, 0)
                self.assertEqual(spy_run.call_args.kwargs.get("prefer_backend"), "heuristic")

            # Empty llm_res.model falls back to backend name for non-litert (kills condition_inversion on local_intel.py:470)
            with patch(
                "harness.watchtower.local_intel.run_local_gemma_json",
                return_value=LocalGemmaResult(
                    ok=True, parsed={"verdict": "Fallback model name"}, backend="gemini_api", model=""
                ),
            ):
                b_empty_model = generate_personalized_fleet_brief(
                    _sample_state(with_p0s=True),
                    state_dir=state_dir,
                    prefer_backend="gemini_api",
                    persist=False,
                )
            self.assertEqual(b_empty_model["model"], "gemini_api")

            # Strict P0 repo conflict and P2 untracked triage classification
            conflict_state = {
                "counts": {"p0": 1, "p1": 0, "p2": 1, "retired": 0, "priority": 1},
                "items": [
                    {
                        "id": "repo:~/Dev/conflicted",
                        "kind": "repo",
                        "tier": "p0",
                        "badge": "P0 · CONFLICT",
                        "title": "~/Dev/conflicted",
                        "sub": "main@abc1234 · 2 conflict",
                        "age": "2m",
                    },
                    {
                        "id": "repo:~/Dev/scratch-notes",
                        "kind": "repo",
                        "tier": "p2",
                        "badge": "P2 · UNTRACKED",
                        "title": "~/Dev/scratch-notes",
                        "sub": "main@def5678 · 1 untracked",
                        "age": "2h",
                    },
                ],
                "metrics_24h": {"cache_hit_pct": 90.0, "steps_24h": 200, "commits_24h": 4, "sleep_hours": 8},
                "vibe": {"score": 92, "sleep_hours": 8, "label": "Recharged"},
                "psychosis": {"score": 30, "tier": "Prompt Curious", "short_tier": "Prompting"},
                "health": {"watched_repos": 2},
            }
            c_brief = synthesize_heuristic_brief(conflict_state, {"active_backend": "heuristic", "model": "heuristic-v2"})
            self.assertIn("merge conflict", c_brief["verdict"].lower())
            self.assertIn("Resolve Git merge conflicts", c_brief["recommendations"][0]["action"])
            self.assertIn("gitignore", c_brief["item_hints"]["repo:~/Dev/scratch-notes"].lower())

        # 5. Opt-in gemini_api backend, privacy notice, warm local_openai precedence, and CLI --backend flags
        from harness.llm.gemini_api import (
            DEFAULT_GEMINI_API_MODEL,
            GEMINI_API_PRIVACY_NOTICE,
            run_gemini_api_cli_json,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            fake_model = root / ".litert-lm" / "models" / "gemma4-e4b" / "model.litertlm"
            fake_model.parent.mkdir(parents=True)
            fake_model.write_bytes(b"litert")

            # Auto mode prefers warm loopback local_openai over cold litert-lm CLI (avoids VRAM contention)
            # and NEVER calls gemini-api CLI automatically.
            warm_resp = LocalLlmResponse(
                ok=True,
                content='{"verdict": "Warm serve OK", "focus": "Stay warm"}',
                model="gemma4-e4b",
                latency_ms=420.0,
            )
            with (
                patch("harness.llm.litert.shutil.which", return_value="/usr/bin/litert-lm"),
                patch("harness.llm.gemini_api.shutil.which", return_value="/usr/bin/gemini-api"),
                patch.object(LocalLlmClient, "health_check", return_value=LocalLlmResponse(ok=True, model="gemma4-e4b")),
                patch.object(LocalLlmClient, "chat_completion", return_value=warm_resp),
                patch("harness.llm.litert.subprocess.run", side_effect=AssertionError("must not spawn cold litert CLI")),
                patch("harness.llm.gemini_api.subprocess.run", side_effect=AssertionError("auto must never call gemini-api")),
            ):
                res_auto = run_local_gemma_json("hello", workspace_root=ws, prefer_backend="auto", home_dir=root)
            self.assertTrue(res_auto.ok)
            self.assertEqual(res_auto.backend, "local_openai")
            self.assertEqual(res_auto.model, "gemma4-e4b")
            self.assertTrue(res_auto.runtime_status["gemini_api_cli"])
            self.assertEqual(res_auto.runtime_status["gemini_api_model"], DEFAULT_GEMINI_API_MODEL)
            self.assertIn("Free Tier", res_auto.runtime_status["gemini_api_privacy_notice"])

            # Explicit prefer_backend="gemini_api" invokes gemini-api CLI with --stream=false --store=false
            gapi_envelope = {
                "id": "v1_test",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": '```json\n{"verdict": "Hosted 26B OK", "focus": "Clear P0"}\n```',
                            }
                        ],
                    }
                ],
            }
            captured_cmds: list[list[str]] = []

            def _fake_gapi_run(cmd, **kwargs):
                captured_cmds.append(list(cmd))
                self.assertIn("input", kwargs)
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout=json.dumps(gapi_envelope), stderr=""
                )

            with (
                patch("harness.llm.gemini_api.shutil.which", return_value="/usr/bin/gemini-api"),
                patch("harness.llm.gemini_api.subprocess.run", side_effect=_fake_gapi_run),
            ):
                brief = generate_personalized_fleet_brief(
                    _sample_state(with_p0s=True),
                    state_dir=root / "wt_state",
                    workspace_root=ws,
                    prefer_backend="gemini_api",
                    model="gemma-4-31b-it",
                    persist=False,
                    home_dir=root,
                )
            self.assertEqual(brief["backend"], "gemini_api")
            self.assertEqual(brief["model"], "gemma-4-31b-it")
            self.assertEqual(brief["verdict"], "Hosted 26B OK")
            self.assertEqual(brief["privacy_notice"], GEMINI_API_PRIVACY_NOTICE)
            self.assertEqual(len(captured_cmds), 1)
            self.assertIn("--store=false", captured_cmds[0])
            self.assertIn("--stream=false", captured_cmds[0])
            self.assertIn("gemma-4-31b-it", captured_cmds[0])

            # HTTP 402 payment_required fails fast (no retry), while transient HTTP 503 retries and recovers
            err_402 = {
                "error": {"code": "payment_required", "message": "Prepayment credits depleted."},
                "error_type": "api_error",
                "status_code": 402,
            }
            err_503 = {
                "error": {"code": "service_unavailable", "message": "High demand, retry later."},
                "error_type": "server_error",
                "status_code": 503,
            }
            with (
                patch("harness.llm.gemini_api.shutil.which", return_value="/usr/bin/gemini-api"),
                patch("harness.llm.gemini_api.time.sleep") as sleep_402,
                patch(
                    "harness.llm.gemini_api.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        args=["gemini-api"], returncode=1, stdout=json.dumps(err_402), stderr=""
                    ),
                ) as run_402,
            ):
                parsed, _, model_used, _, offline, err = run_gemini_api_cli_json(
                    [{"role": "user", "content": "hi"}], workspace_root=ws
                )
            self.assertIsNone(parsed)
            self.assertEqual(model_used, DEFAULT_GEMINI_API_MODEL)
            self.assertFalse(offline)
            self.assertIn("402", err)
            self.assertIn("payment_required", err)
            self.assertEqual(run_402.call_count, 1)
            self.assertEqual(sleep_402.call_count, 0)

            with (
                patch("harness.llm.gemini_api.shutil.which", return_value="/usr/bin/gemini-api"),
                patch("harness.llm.gemini_api.time.sleep") as sleep_503,
                patch(
                    "harness.llm.gemini_api.subprocess.run",
                    side_effect=[
                        subprocess.CompletedProcess(args=["gemini-api"], returncode=1, stdout=json.dumps(err_503), stderr=""),
                        subprocess.CompletedProcess(args=["gemini-api"], returncode=0, stdout=json.dumps(gapi_envelope), stderr=""),
                    ],
                ) as run_503,
            ):
                parsed_503, _, _, _, offline_503, err_503_out = run_gemini_api_cli_json(
                    [{"role": "user", "content": "hi"}], workspace_root=ws, max_retries=2, retry_backoff_s=0.1
                )
            self.assertIsNotNone(parsed_503)
            self.assertEqual(parsed_503["verdict"], "Hosted 26B OK")
            self.assertFalse(offline_503)
            self.assertEqual(err_503_out, "")
            self.assertEqual(run_503.call_count, 2)
            self.assertEqual(sleep_503.call_count, 1)

            # Envelope with both steps + outputs does not concatenate both; explicit timeout_s is honored
            dual_env = {
                "status": "completed",
                "steps": [{"type": "model_output", "content": [{"type": "text", "text": '{"verdict": "StepWins"}'}]}],
                "outputs": [{"type": "thought", "content": "ignore"}, {"type": "text", "text": '{"verdict": "OutDup"}'}],
            }
            seen_timeouts: list[float] = []

            def _capture_timeout(cmd, **kwargs):
                seen_timeouts.append(float(kwargs["timeout"]))
                return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json.dumps(dual_env), stderr="")

            with (
                patch("harness.llm.gemini_api.shutil.which", return_value="/usr/bin/gemini-api"),
                patch("harness.llm.gemini_api.subprocess.run", side_effect=_capture_timeout),
            ):
                res_dual = run_local_gemma_json("hi", workspace_root=ws, prefer_backend="gemini_api", timeout_s=12.0)
            self.assertTrue(res_dual.ok)
            self.assertEqual(res_dual.parsed["verdict"], "StepWins")
            self.assertEqual(seen_timeouts, [12.0])

            # Policy gemini_api_model override + env override + outputs/error/local_openai model branches
            from harness.llm.gemini_api import (
                _extract_error_detail,
                _extract_interaction_text,
                resolve_gemini_api_model,
            )

            pol_ws = root / "pol_ws"
            (pol_ws / ".agyis").mkdir(parents=True)
            (pol_ws / ".agyis" / "policy.toml").write_text(
                'schema_version = 1\n[local_llm]\ngemini_api_model = "gemma-4-31b-it"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"AGYIS_GEMINI_API_MODEL": ""}, clear=False):
                self.assertEqual(resolve_gemini_api_model(workspace_root=pol_ws), "gemma-4-31b-it")
            with patch.dict(os.environ, {"AGYIS_GEMINI_API_MODEL": "gemma-4-env-override"}, clear=False):
                self.assertEqual(resolve_gemini_api_model(workspace_root=pol_ws), "gemma-4-env-override")
            self.assertEqual(
                _extract_interaction_text(
                    {"outputs": [{"type": "thought", "content": "skip"}, {"type": "text", "text": '{"a":1}'}]}
                ),
                '{"a":1}',
            )
            err_str_detail, err_str_off = _extract_error_detail('{"error": "boom"}', "", 1)
            self.assertIn("boom", err_str_detail)
            self.assertFalse(err_str_off)

            # Explicit model override is forwarded to local_openai client when llm_client is None
            with (
                patch("harness.llm.litert.shutil.which", return_value=None),
                patch.object(LocalLlmClient, "health_check", return_value=LocalLlmResponse(ok=True, model="gemma4-e4b")),
                patch.object(
                    LocalLlmClient,
                    "chat_completion",
                    side_effect=lambda msgs, **kw: LocalLlmResponse(
                        ok=True, content='{"verdict": "ok"}', model="custom-local", latency_ms=5.0
                    ),
                ),
            ):
                res_m = run_local_gemma_json("hi", workspace_root=ws, prefer_backend="local_openai", model="custom-local")
            self.assertTrue(res_m.ok)
            self.assertEqual(res_m.model, "custom-local")

            # CLI parsers expose --backend gemini_api on gui, audit, and re summarize
            p_gui = parser.parse_args(["gui", "--gemma-brief", "--backend", "gemini_api", "--model", "gemma-4-31b-it"])
            self.assertEqual(p_gui.backend, "gemini_api")
            self.assertEqual(p_gui.model, "gemma-4-31b-it")
            p_audit = parser.parse_args(["audit", "score", "--cid", "abc", "--backend", "gemini_api"])
            self.assertEqual(p_audit.backend, "gemini_api")
            from harness.re.cli_parsers import build_re_parser
            p_re = build_re_parser().parse_args(["summarize", "0x401000", "--backend", "gemini_api", "--model", "gemma-4-26b-a4b-it"])
            self.assertEqual(p_re.backend, "gemini_api")
            self.assertEqual(p_re.model, "gemma-4-26b-a4b-it")


if __name__ == "__main__":
    unittest.main()
