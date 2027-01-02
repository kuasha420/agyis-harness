# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Wave 5.2 bounded active PostInvocation hook."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
from unittest.mock import patch

import pytest

from harness.hooks.post_invocation_hook import _parse_tool_args, evaluate_post_invocation, main

pytestmark = pytest.mark.unit


def _write_jsonl(path: Path, steps: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
    return path


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)


def _create_re_workspace(ws: Path) -> None:
    sym_dir = ws / ".dirtyroom" / "symbols"
    sym_dir.mkdir(parents=True, exist_ok=True)
    db_path = sym_dir / "symbols.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS functions (id INTEGER PRIMARY KEY, name TEXT, va TEXT)")
        conn.execute("INSERT INTO functions (name, va) VALUES ('NetChannel::ProcessBunch', '0x140042a10')")
        conn.commit()
    finally:
        conn.close()


class TestPostInvocationHook(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_POST_INVOCATION_ENABLED": "",
                "AGYIS_POLICY_PATH": "",
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
                "AGYIS_RE_ACTIVE": "",
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def _assert_wire_contract(self, res: dict) -> None:
        self.assertEqual(set(res.keys()), {"injectSteps", "terminationBehavior"})
        self.assertIn(res["terminationBehavior"], ("force_continue", "terminate", ""))
        self.assertIsInstance(res["injectSteps"], list)
        for step in res["injectSteps"]:
            self.assertIn("systemMessage", step)
            self.assertIn("systemMessage", step["systemMessage"])
            self.assertIn("metadata", step["systemMessage"])

    def _state_file(self, cid: str) -> Path:
        return self.state_dir / f".post_invocation_{cid}.json"

    def test_t1_dirtyroom_leak_triggers_force_continue_with_file_line(self) -> None:
        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        leak_file = spec_dir / "protocol.md"
        leak_file.write_text("# Spec\nline 2\nSee .dirtyroom/cache.bin\n", encoding="utf-8")

        res = evaluate_post_invocation(
            {"conversationId": "cid-t1", "workspacePaths": [str(self.ws)], "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res)
        self.assertEqual(res["terminationBehavior"], "force_continue")
        self.assertEqual(len(res["injectSteps"]), 1)
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("docs/specs/protocol.md:3", msg)

        # Verify dirtyroom.db and dirtyroom.env are also caught on tracked modification
        leak_file.write_text("# Spec\ndirtyroom.db\ndirtyroom.env\n", encoding="utf-8")
        res2 = evaluate_post_invocation(
            {"conversationId": "cid-t1", "workspacePaths": [str(self.ws)], "turnId": "t2"},
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res2)
        msg2 = res2["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("docs/specs/protocol.md:2", msg2)
        self.assertIn("docs/specs/protocol.md:3", msg2)

    def test_t1_cleanroom_policy_and_allow_marker_exemptions(self) -> None:
        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        (spec_dir / "CLEANROOM_POLICY.md").write_text(".dirtyroom/ dirtyroom.db dirtyroom.env\n", encoding="utf-8")
        (spec_dir / "annotated.md").write_text(
            "Quarantine path: .dirtyroom/raw # agyis: allow-dirtyroom-ref\n"
            "Clean line with no leak.\n",
            encoding="utf-8",
        )

        res = evaluate_post_invocation(
            {"conversationId": "cid-exempt", "workspacePaths": [str(self.ws)], "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res)
        self.assertEqual(res, {"injectSteps": [], "terminationBehavior": ""})

    def test_t2_safety_one_strike_fires_once_and_skips_exhausted_or_streak2(self) -> None:
        t_path = _write_jsonl(
            self.root / "transcript.jsonl",
            [
                {"type": "USER_INPUT", "content": "Analyze protocol", "step_index": 1},
                {
                    "type": "ERROR_MESSAGE",
                    "error": "Blocked by content safety filter. Retries remaining: 2",
                    "step_index": 5,
                },
            ],
        )
        payload = {
            "conversationId": "cid-t2",
            "workspacePaths": [str(self.ws)],
            "transcriptPath": str(t_path),
            "turnId": "turn-1",
        }
        res = evaluate_post_invocation(payload, state_dir=self.state_dir)
        self._assert_wire_contract(res)
        self.assertEqual(res["terminationBehavior"], "force_continue")
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[AGYIS:SAFETY_RECOVERY streak=1 retries_remaining=2]", msg)
        self.assertIn("use_neutral_engineering_terms", msg)

        # Deduped by last_error_step_idx even on next turn
        payload["turnId"] = "turn-2"
        res_dup = evaluate_post_invocation(payload, state_dir=self.state_dir)
        self.assertEqual(res_dup, {"injectSteps": [], "terminationBehavior": ""})

        # Streak == 2 must not trigger 1-strike recovery
        t_streak2 = _write_jsonl(
            self.root / "transcript_s2.jsonl",
            [
                {"type": "ERROR_MESSAGE", "error": "Blocked by content safety filter. Retries remaining: 2", "step_index": 1},
                {"type": "ERROR_MESSAGE", "error": "Blocked by content safety filter. Retries remaining: 1", "step_index": 2},
            ],
        )
        res_s2 = evaluate_post_invocation(
            {"conversationId": "cid-s2", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_streak2), "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_s2, {"injectSteps": [], "terminationBehavior": ""})

        # retries_remaining == 0 must not trigger
        t_zero = _write_jsonl(
            self.root / "transcript_z.jsonl",
            [{"type": "ERROR_MESSAGE", "error": "Blocked by content safety filter. Retries remaining: 0", "step_index": 9}],
        )
        res_z = evaluate_post_invocation(
            {"conversationId": "cid-z", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_zero), "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_z, {"injectSteps": [], "terminationBehavior": ""})

    def test_t3_oversized_send_message_utf8_guard_and_turn_boundary(self) -> None:
        # 2050 * 2-byte UTF-8 char = 4100 bytes (> 4096 even though len(str) == 2050)
        multibyte_msg = "é" * 2050
        t_path = _write_jsonl(
            self.root / "transcript_t3.jsonl",
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "send_message", "args": {"Message": "x" * 5000}}],
                },
                {"type": "USER_INPUT", "content": "next turn"},
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "send_message", "args": {"Message": multibyte_msg}}],
                },
            ],
        )
        payload = {
            "conversationId": "cid-t3",
            "workspacePaths": [str(self.ws)],
            "transcriptPath": str(t_path),
            "turnId": "t1",
        }
        res = evaluate_post_invocation(payload, state_dir=self.state_dir)
        self._assert_wire_contract(res)
        self.assertEqual(res["terminationBehavior"], "")
        self.assertEqual(len(res["injectSteps"]), 1)
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[AGYIS:PAYLOAD_GUARD bytes=4100 limit=4096]", msg)
        self.assertIn("scratch/*.md", msg)

        # Deduped within the same turn
        res_dup = evaluate_post_invocation(payload, state_dir=self.state_dir)
        self.assertEqual(res_dup, {"injectSteps": [], "terminationBehavior": ""})

        # Prior-turn oversized send_message before USER_INPUT is ignored
        t_prev = _write_jsonl(
            self.root / "transcript_t3_prev.jsonl",
            [
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Message": "a" * 5000}}]},
                {"type": "USER_INPUT", "content": "fresh turn"},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Message": "short"}}]},
            ],
        )
        res_prev = evaluate_post_invocation(
            {"conversationId": "cid-t3b", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_prev), "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_prev, {"injectSteps": [], "terminationBehavior": ""})

    def test_t4_re_materialize_cadence_and_non_re_noop(self) -> None:
        # Non-RE workspace is always a no-op even at step 100
        res_non_re = evaluate_post_invocation(
            {"conversationId": "cid-non-re", "workspacePaths": [str(self.ws)], "initialNumSteps": 100, "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_non_re, {"injectSteps": [], "terminationBehavior": ""})

        _create_re_workspace(self.ws)
        # Indexed RE workspace WITHOUT active RE session signal stays silent (strict gating)
        res_no_sig = evaluate_post_invocation(
            {
                "conversationId": "cid-re-nosig",
                "workspacePaths": [str(self.ws)],
                "initialNumSteps": 50,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
                "turnId": "t1",
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(res_no_sig, {"injectSteps": [], "terminationBehavior": ""})

        t_re = _write_jsonl(
            self.root / "re_cadence_t4.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "rea", "ToolName": "open_binary"}}]}],
        )
        # Step delta >= 50 with ctx >= 40% and active RE session fires non-blocking and updates last_re_materialize_step
        res_step = evaluate_post_invocation(
            {
                "conversationId": "cid-re",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_re),
                "initialNumSteps": 50,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
                "turnId": "t1",
            },
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res_step)
        self.assertEqual(res_step["terminationBehavior"], "")
        self.assertEqual(len(res_step["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_step["injectSteps"][0]["systemMessage"]["systemMessage"])
        state = json.loads(self._state_file("cid-re").read_text(encoding="utf-8"))
        self.assertEqual(state["last_re_materialize_step"], 50)

        # Next turn at step 55 with 65% ctx does not spam (delta < 15)
        res_cool = evaluate_post_invocation(
            {
                "conversationId": "cid-re",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_re),
                "initialNumSteps": 55,
                "totalTokens": 130_000,
                "maxContextTokens": 200_000,
                "turnId": "t2",
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(res_cool, {"injectSteps": [], "terminationBehavior": ""})

        # Next turn at step 65 with 65% ctx fires by ctx threshold
        res_ctx = evaluate_post_invocation(
            {
                "conversationId": "cid-re",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_re),
                "initialNumSteps": 65,
                "totalTokens": 130_000,
                "maxContextTokens": 200_000,
                "turnId": "t3",
            },
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res_ctx)
        self.assertEqual(res_ctx["terminationBehavior"], "")
        self.assertEqual(len(res_ctx["injectSteps"]), 1)
        self.assertIn("ctx=65%", res_ctx["injectSteps"][0]["systemMessage"]["systemMessage"])
        state2 = json.loads(self._state_file("cid-re").read_text(encoding="utf-8"))
        self.assertEqual(state2["last_re_materialize_step"], 65)

    def test_anti_deadlock_two_attempt_ceiling_and_turn_reset(self) -> None:
        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        (spec_dir / "leak.md").write_text(".dirtyroom/raw.bin\n", encoding="utf-8")

        payload = {"conversationId": "cid-valve", "workspacePaths": [str(self.ws)], "turnId": "turn-A"}
        r1 = evaluate_post_invocation(payload, state_dir=self.state_dir)
        r2 = evaluate_post_invocation(payload, state_dir=self.state_dir)
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            r3 = evaluate_post_invocation(payload, state_dir=self.state_dir)

        self.assertEqual(r1["terminationBehavior"], "force_continue")
        self.assertEqual(r2["terminationBehavior"], "force_continue")
        self.assertEqual(r3["terminationBehavior"], "")
        self.assertIn("Anti-deadlock valve tripped", stderr_buf.getvalue())

        state_a = json.loads(self._state_file("cid-valve").read_text(encoding="utf-8"))
        self.assertEqual(state_a["force_continue_count"], 2)

        # Turn transition resets force_continue_count and fired_triggers
        payload["turnId"] = "turn-B"
        r4 = evaluate_post_invocation(payload, state_dir=self.state_dir)
        self.assertEqual(r4["terminationBehavior"], "force_continue")
        state_b = json.loads(self._state_file("cid-valve").read_text(encoding="utf-8"))
        self.assertEqual(state_b["turn_key"], "turn-B")
        self.assertEqual(state_b["force_continue_count"], 1)

    def test_explicit_disable_via_env_and_policy_toml_and_loader(self) -> None:
        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        (spec_dir / "leak.md").write_text("dirtyroom.db\n", encoding="utf-8")

        # Disabled via env var
        with mock.patch.dict(os.environ, {"AGYIS_POST_INVOCATION_ENABLED": "0"}):
            res_env = evaluate_post_invocation(
                {"conversationId": "cid-dis1", "workspacePaths": [str(self.ws)], "turnId": "t1"},
                state_dir=self.state_dir,
            )
        self.assertEqual(res_env, {"injectSteps": [], "terminationBehavior": ""})

        # Disabled via .agyis/policy.toml (tomllib fallback)
        policy_file = self.ws / ".agyis" / "policy.toml"
        policy_file.parent.mkdir(parents=True)
        policy_file.write_text("[post_invocation]\nenabled = false\n", encoding="utf-8")
        res_toml = evaluate_post_invocation(
            {"conversationId": "cid-dis2", "workspacePaths": [str(self.ws)], "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_toml, {"injectSteps": [], "terminationBehavior": ""})

        # Defensive integration with harness.policy.loader.load_policy_safe
        fake_policy = types.SimpleNamespace(
            post_invocation=types.SimpleNamespace(
                enabled=False,
                max_force_continue_per_turn=2,
                block_dirtyroom_leak_in_specs=True,
                safety_one_strike_recovery=True,
                max_send_message_bytes=4096,
                re_materialize_cadence=True,
            ),
            re=types.SimpleNamespace(materialize_every_steps=50, materialize_ctx_pct=60),
        )
        fake_pkg = types.ModuleType("harness.policy")
        fake_loader = types.ModuleType("harness.policy.loader")
        fake_loader.load_policy_safe = lambda _ws=None: fake_policy
        with mock.patch.dict(sys.modules, {"harness.policy": fake_pkg, "harness.policy.loader": fake_loader}):
            policy_file.unlink()
            res_loader = evaluate_post_invocation(
                {"conversationId": "cid-dis3", "workspacePaths": [str(self.ws)], "turnId": "t1"},
                state_dir=self.state_dir,
            )
        self.assertEqual(res_loader, {"injectSteps": [], "terminationBehavior": ""})

    def test_malformed_json_and_cli_fail_open(self) -> None:
        res_bad = evaluate_post_invocation("{not-valid-json", state_dir=self.state_dir)
        self.assertEqual(res_bad, {"injectSteps": [], "terminationBehavior": ""})

        res_list = evaluate_post_invocation('["not", "a", "dict"]', state_dir=self.state_dir)
        self.assertEqual(res_list, {"injectSteps": [], "terminationBehavior": ""})

        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch("harness.hooks.post_invocation_hook.read_hook_stdin", return_value="{bad"),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            rc = main([])
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue())
        self._assert_wire_contract(parsed)
        self.assertEqual(parsed, {"injectSteps": [], "terminationBehavior": ""})

    def test_t3_oversized_send_message_dedupes_across_subagent_turns_and_fires_on_new(self) -> None:
        """Bug 2: Subagent with no subsequent USER_INPUT must not re-fire PAYLOAD GUARD every turn."""
        t_path = _write_jsonl(
            self.root / "subagent_t3.jsonl",
            [
                {"type": "PLANNER_RESPONSE", "step_index": 3, "tool_calls": [{"name": "send_message", "args": {"Message": "x" * 5000}}]},
            ],
        )
        res1 = evaluate_post_invocation(
            {"conversationId": "cid-sub-t3", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_path), "initialNumSteps": 5},
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res1["injectSteps"]), 1)
        self.assertIn("bytes=5000", res1["injectSteps"][0]["systemMessage"]["systemMessage"])
        st1 = json.loads(self._state_file("cid-sub-t3").read_text(encoding="utf-8"))
        self.assertEqual(st1["last_payload_guard_step_idx"], 3)
        self.assertTrue(st1["last_payload_guard_sig"])

        # Subsequent turns with advancing initialNumSteps and normal tool calls must NOT re-fire
        _write_jsonl(
            t_path,
            [
                {"type": "PLANNER_RESPONSE", "step_index": 3, "tool_calls": [{"name": "send_message", "args": {"Message": "x" * 5000}}]},
                {"type": "PLANNER_RESPONSE", "step_index": 7, "tool_calls": [{"name": "read_file", "args": {"Path": "README.md"}}]},
            ],
        )
        res2 = evaluate_post_invocation(
            {"conversationId": "cid-sub-t3", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_path), "initialNumSteps": 8},
            state_dir=self.state_dir,
        )
        self.assertEqual(res2, {"injectSteps": [], "terminationBehavior": ""})

        # A NEW oversized send_message later (even smaller than the first) MUST fire again
        _write_jsonl(
            t_path,
            [
                {"type": "PLANNER_RESPONSE", "step_index": 3, "tool_calls": [{"name": "send_message", "args": {"Message": "x" * 5000}}]},
                {"type": "PLANNER_RESPONSE", "step_index": 7, "tool_calls": [{"name": "read_file", "args": {"Path": "README.md"}}]},
                {"type": "PLANNER_RESPONSE", "step_index": 12, "tool_calls": [{"name": "send_message", "args": {"Message": "y" * 4500}}]},
            ],
        )
        res3 = evaluate_post_invocation(
            {"conversationId": "cid-sub-t3", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_path), "initialNumSteps": 13},
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res3["injectSteps"]), 1)
        self.assertIn("bytes=4500", res3["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Turn after the second oversized send_message must not re-fire either
        res4 = evaluate_post_invocation(
            {"conversationId": "cid-sub-t3", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_path), "initialNumSteps": 16},
            state_dir=self.state_dir,
        )
        self.assertEqual(res4, {"injectSteps": [], "terminationBehavior": ""})

        # Also verify dedup + re-fire when steps omit step_index
        t_noidx = _write_jsonl(
            self.root / "subagent_t3_noidx.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Message": "z" * 4200}}]}],
        )
        r_a = evaluate_post_invocation(
            {"conversationId": "cid-sub-noidx", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_noidx), "initialNumSteps": 2},
            state_dir=self.state_dir,
        )
        self.assertEqual(len(r_a["injectSteps"]), 1)
        r_b = evaluate_post_invocation(
            {"conversationId": "cid-sub-noidx", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_noidx), "initialNumSteps": 5},
            state_dir=self.state_dir,
        )
        self.assertEqual(r_b, {"injectSteps": [], "terminationBehavior": ""})
        _write_jsonl(
            t_noidx,
            [
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Message": "z" * 4200}}]},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "send_message", "args": {"Message": "w" * 4300}}]},
            ],
        )
        r_c = evaluate_post_invocation(
            {"conversationId": "cid-sub-noidx", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_noidx), "initialNumSteps": 8},
            state_dir=self.state_dir,
        )
        self.assertEqual(len(r_c["injectSteps"]), 1)
        self.assertIn("bytes=4300", r_c["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_t1_session_write_scoping_and_cross_turn_unchanged_dedup(self) -> None:
        """Bug 3: Unrelated subagents ignore dirty docs/specs; writers dedup unchanged leaks across turns."""
        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        leak_file = spec_dir / "protocol.md"
        leak_file.write_text("# Spec\nSee .dirtyroom/cache.bin\n", encoding="utf-8")

        # Read-only / unrelated subagent that never wrote docs/specs/ must NOT trigger CLEANROOM GATE
        t_ro = _write_jsonl(
            self.root / "ro_subagent.jsonl",
            [
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "docs/specs/protocol.md"}}]},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": "harness/core.py"}}]},
            ],
        )
        res_ro = evaluate_post_invocation(
            {"conversationId": "cid-ro", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_ro), "initialNumSteps": 4},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_ro, {"injectSteps": [], "terminationBehavior": ""})

        # Writer subagent that edited docs/specs/protocol.md triggers on first turn, honors same-turn valve,
        # and does NOT storm across subsequent turns while file is unchanged
        t_wr = _write_jsonl(
            self.root / "writer_subagent.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": str(leak_file)}}]}],
        )
        r1 = evaluate_post_invocation(
            {"conversationId": "cid-wr", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_wr), "initialNumSteps": 10},
            state_dir=self.state_dir,
        )
        self.assertEqual(r1["terminationBehavior"], "force_continue")
        # Same-turn retry still works up to 2-attempt valve
        r1b = evaluate_post_invocation(
            {"conversationId": "cid-wr", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_wr), "initialNumSteps": 10},
            state_dir=self.state_dir,
        )
        self.assertEqual(r1b["terminationBehavior"], "force_continue")
        # Next turn with unchanged file must NOT re-fire force_continue
        r2 = evaluate_post_invocation(
            {"conversationId": "cid-wr", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_wr), "initialNumSteps": 12},
            state_dir=self.state_dir,
        )
        self.assertEqual(r2, {"injectSteps": [], "terminationBehavior": ""})

        # Modifying the file with a new leak re-arms CLEANROOM GATE on the next turn
        leak_file.write_text("# Spec\ndirtyroom.env\nline3\n", encoding="utf-8")
        r3 = evaluate_post_invocation(
            {"conversationId": "cid-wr", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_wr), "initialNumSteps": 15},
            state_dir=self.state_dir,
        )
        self.assertEqual(r3["terminationBehavior"], "force_continue")
        self.assertIn("docs/specs/protocol.md:2", r3["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Shell command mutating docs/specs/ also satisfies session-write scoping
        t_cmd = _write_jsonl(
            self.root / "cmd_subagent.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "echo dirtyroom.env >> docs/specs/protocol.md"}}]}],
        )
        r_cmd = evaluate_post_invocation(
            {"conversationId": "cid-cmd", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_cmd), "initialNumSteps": 3},
            state_dir=self.state_dir,
        )
        self.assertEqual(r_cmd["terminationBehavior"], "force_continue")

    def test_t4_re_materialize_requires_active_re_signal_with_transcript(self) -> None:
        """Bug 4: Historical .dirtyroom/symbols/*.db must not fire RE MATERIALIZATION in non-RE sessions."""
        _create_re_workspace(self.ws)

        # Normal SWE session (non-RE transcript) must be a no-op even at step 60
        t_swe = _write_jsonl(
            self.root / "swe_t4.jsonl",
            [
                {"type": "USER_INPUT", "content": "Fix unit tests in harness/hooks/post_invocation_hook.py"},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": "harness/hooks/post_invocation_hook.py", "Replacement": ".dirtyroom"}}]},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python3 -m unittest"}}]},
            ],
        )
        res_swe = evaluate_post_invocation(
            {"conversationId": "cid-swe-t4", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_swe), "initialNumSteps": 60},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_swe, {"injectSteps": [], "terminationBehavior": ""})

        # Active RE session via rea MCP tool call fires RE MATERIALIZATION
        t_rea = _write_jsonl(
            self.root / "rea_t4.jsonl",
            [
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "rea", "ToolName": "open_binary"}}]},
            ],
        )
        res_rea = evaluate_post_invocation(
            {
                "conversationId": "cid-rea-t4",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_rea),
                "initialNumSteps": 60,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_rea["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_rea["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Active RE session via agyis re CLI command fires RE MATERIALIZATION
        t_cli = _write_jsonl(
            self.root / "re_cli_t4.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "agyis re context --json"}}]}],
        )
        res_cli = evaluate_post_invocation(
            {
                "conversationId": "cid-re-cli-t4",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_cli),
                "initialNumSteps": 60,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_cli["injectSteps"]), 1)

        # Active RE session via AGYIS_RE_ACTIVE=1 override fires even with SWE transcript
        with mock.patch.dict(os.environ, {"AGYIS_RE_ACTIVE": "1"}):
            res_env = evaluate_post_invocation(
                {
                    "conversationId": "cid-re-env-t4",
                    "workspacePaths": [str(self.ws)],
                    "transcriptPath": str(t_swe),
                    "initialNumSteps": 60,
                    "totalTokens": 80_000,
                    "maxContextTokens": 200_000,
                },
                state_dir=self.state_dir,
            )
        self.assertEqual(len(res_env["injectSteps"]), 1)

        # Active RE session via [AGYIS-ROLE: investigator] marker fires RE MATERIALIZATION
        t_role = _write_jsonl(
            self.root / "re_role_t4.jsonl",
            [{"type": "USER_INPUT", "content": "[AGYIS-ROLE: investigator] Inspect protocol packet header"}],
        )
        res_role = evaluate_post_invocation(
            {
                "conversationId": "cid-re-role-t4",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_role),
                "initialNumSteps": 60,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_role["injectSteps"]), 1)

    def test_t4_json_quoted_servername_triggers_re_materialize(self) -> None:
        """Gate 2 Fix 1: Live transcript.jsonl JSON-quoted ServerName triggers T4 RE materialization."""
        _create_re_workspace(self.ws)
        t_quoted = _write_jsonl(
            self.root / "rea_quoted_t4.jsonl",
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [
                        {"name": "call_mcp_tool", "args": {"ServerName": '"rea"', "ToolName": '"open_binary"'}}
                    ],
                },
            ],
        )
        res = evaluate_post_invocation(
            {
                "conversationId": "cid-rea-quoted",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_quoted),
                "initialNumSteps": 50,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res)
        self.assertEqual(res["terminationBehavior"], "")
        self.assertEqual(len(res["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_t1_pascalcase_arguments_and_quoted_docs_specs_path(self) -> None:
        """Gate 2 Fix 2: PascalCase Arguments + JSON-quoted docs/specs path triggers T1 Cleanroom Gate."""
        bad_parsed = _parse_tool_args("{not-valid-json")
        self.assertIsInstance(bad_parsed, dict)
        self.assertEqual(bad_parsed, {})

        _init_git_repo(self.ws)
        spec_dir = self.ws / "docs" / "specs"
        spec_dir.mkdir(parents=True)
        (spec_dir / "protocol.md").write_text("# Spec\nSee .dirtyroom/cache.bin\n", encoding="utf-8")

        t_pascal = _write_jsonl(
            self.root / "pascal_quoted_t1.jsonl",
            [
                {"type": "EDIT_FILE", "args": "{not-valid-json"},
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "edit_file", "args": "{not-valid-json"}],
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": '"edit_file"', "Arguments": {"Path": '"docs/specs"'}}],
                },
            ],
        )
        res = evaluate_post_invocation(
            {"conversationId": "cid-pascal-t1", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_pascal), "initialNumSteps": 4},
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res)
        self.assertEqual(res["terminationBehavior"], "force_continue")
        self.assertEqual(len(res["injectSteps"]), 1)
        self.assertIn("docs/specs/protocol.md:2", res["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_t4_early_re_signal_latches_across_turns_and_non_re_tail(self) -> None:
        """Gate 2 Fix 3: Early RE activity at step 10 latches re_active=True and fires T4 at step 50."""
        _create_re_workspace(self.ws)
        t_path = _write_jsonl(
            self.root / "re_latch_t4.jsonl",
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": '"rea"', "ToolName": '"analyze_function"'}}],
                },
            ],
        )
        # Step 10 (< 50): no nudge yet, but re_active must be latched and persisted in state
        res_early = evaluate_post_invocation(
            {"conversationId": "cid-re-latch", "workspacePaths": [str(self.ws)], "transcriptPath": str(t_path), "initialNumSteps": 10},
            state_dir=self.state_dir,
        )
        self.assertEqual(res_early, {"injectSteps": [], "terminationBehavior": ""})
        state_early = json.loads(self._state_file("cid-re-latch").read_text(encoding="utf-8"))
        self.assertTrue(state_early["re_active"])

        # Step 50 on a new turn with a transcript tail containing only non-RE steps (>64 KiB later)
        _write_jsonl(
            t_path,
            [
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "README.md"}}]},
                {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python3 -m unittest"}}]},
            ],
        )
        res_50 = evaluate_post_invocation(
            {
                "conversationId": "cid-re-latch",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_path),
                "initialNumSteps": 50,
                "totalTokens": 80_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res_50)
        self.assertEqual(res_50["terminationBehavior"], "")
        self.assertEqual(len(res_50["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_50["injectSteps"][0]["systemMessage"]["systemMessage"])
        state_50 = json.loads(self._state_file("cid-re-latch").read_text(encoding="utf-8"))
        self.assertTrue(state_50["re_active"])
        self.assertEqual(state_50["last_re_materialize_step"], 50)

    def test_t4_low_ctx_gate_blocks_reads_and_allows_re_writes(self) -> None:
        """T4 below 40% ctx stays silent on read_file docs/specs and fires on edit_file docs/specs."""
        _create_re_workspace(self.ws)
        t_read = _write_jsonl(
            self.root / "re_read_low.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": "docs/specs/spec.md"}}]}],
        )
        res_read = evaluate_post_invocation(
            {
                "conversationId": "cid-re-read-low",
                "role": "investigator",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_read),
                "initialNumSteps": 52,
                "totalTokens": 48_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(res_read["injectSteps"], [])

        t_write = _write_jsonl(
            self.root / "re_write_low.jsonl",
            [{"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": "docs/specs/spec.md"}}]}],
        )
        res_write = evaluate_post_invocation(
            {
                "conversationId": "cid-re-write-low",
                "role": "investigator",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_write),
                "initialNumSteps": 52,
                "totalTokens": 48_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_write["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_write["injectSteps"][0]["systemMessage"]["systemMessage"])


class TestPostInvocationWireIntegration(unittest.TestCase):
    """Absorbed from test_post_invocation_wire_integration.py (hooks.json check lives in test_hooks_json.py)."""

    def test_runner_context_precedence_and_fail_open_output(self) -> None:
        from harness.hooks import runner
        from harness.hooks.wire_compat import POST_INVOCATION_WIRE_KEYS

        self.assertTrue(runner.is_post_invocation_context("post-invocation"))
        self.assertTrue(runner.is_post_invocation_context("post_invocation"))
        self.assertTrue(runner.is_post_invocation_context("postinvocation"))
        self.assertFalse(runner.is_pre_invocation_context("post-invocation"))
        self.assertFalse(runner.is_post_tool_use_context("post-invocation"))
        self.assertEqual(runner.resolve_hook_module("post-invocation"), "harness.hooks.post_invocation_hook")

        # Event-name payload routing must also favor post-invocation over pre-invocation.
        ev_payload = json.dumps({"hookEventName": "PostInvocation", "invocationNum": 2})
        self.assertTrue(runner.is_post_invocation_context("unknown", ev_payload))
        self.assertFalse(runner.is_pre_invocation_context("unknown", ev_payload))

        # Verify clean execution emits valid PostInvocation wire JSON.
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(
                os.environ,
                {"AGYIS_HARNESS_STATE_DIR": td, "AGYIS_POST_INVOCATION_ENABLED": "0"},
                clear=False,
            ):
                with contextlib.redirect_stdout(out):
                    rc = runner.run_hook("post-invocation", json.dumps({"conversationId": "c1", "initialNumSteps": 1}))
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue().strip())
        self.assertEqual(set(parsed.keys()), POST_INVOCATION_WIRE_KEYS)
        self.assertEqual(parsed, {"injectSteps": [], "terminationBehavior": ""})

        # Verify fail-open error path emits exact PostInvocation contract.
        err_out = io.StringIO()
        err_stderr = io.StringIO()
        with patch("harness.hooks.runner.importlib.import_module", side_effect=RuntimeError("boom")):
            with contextlib.redirect_stdout(err_out), contextlib.redirect_stderr(err_stderr):
                rc = runner.run_hook("post-invocation", "{}")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(err_out.getvalue().strip()), {"injectSteps": [], "terminationBehavior": ""})

    def test_hygiene_resolver_knows_post_invocation(self) -> None:
        from harness.runtime.hygiene_checks import _get_hook_module_resolver

        resolver = _get_hook_module_resolver()
        self.assertEqual(resolver("post-invocation"), "harness.hooks.post_invocation_hook")

    def test_cli_dispatch_automation_workflow_audit_score_and_re_summarize(self) -> None:
        import sqlite3
        from harness import cli
        from harness.re.knowledge import ensure_schema_v2
        from harness.re.scaffold import init_dirtyroom_db

        # agyis automation list --json
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["automation", "list", "--json"])
        self.assertEqual(rc, 0)
        auto_data = json.loads(buf.getvalue())
        self.assertTrue(auto_data["success"])
        self.assertEqual(auto_data["count"], 4)

        # agyis workflow list --json
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["workflow", "list", "--json"])
        self.assertEqual(rc, 0)
        wf_data = json.loads(buf.getvalue())
        self.assertEqual(wf_data["count"], 3)

        # agyis audit score --heuristic-only --json
        with tempfile.TemporaryDirectory() as td:
            tr = Path(td) / "t.jsonl"
            tr.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["audit", "score", "--target", str(tr), "--heuristic-only", "--json"])
            self.assertEqual(rc, 0)
            score_data = json.loads(buf.getvalue())
            self.assertEqual(score_data["source"], "offline_heuristic")

            # agyis re summarize hits cached Wave 3 overlay annotation via cli.main.
            dr = Path(td) / ".dirtyroom"
            db_path = dr / "symbols" / "dirtyroom.db"
            init_dirtyroom_db(db_path)
            conn = sqlite3.connect(db_path)
            ensure_schema_v2(conn)
            conn.execute(
                "INSERT INTO annotations (binary_name, va, symbol_name, summary, confidence, evidence_ref, updated_at) "
                "VALUES ('app.elf', ?, 'fn_cached', 'Cached summary.', 'inferred', 'local-llm:stub', '2026-01-01T00:00:00Z')",
                (0x401000,),
            )
            conn.commit()
            conn.close()
            buf = io.StringIO()
            with patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(dr)}, clear=False):
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(["re", "summarize", "0x401000", "--binary", "app.elf", "--json"])
            self.assertEqual(rc, 0)
            sum_data = json.loads(buf.getvalue())
            self.assertTrue(sum_data["cached"])
            self.assertEqual(sum_data["symbol_name"], "fn_cached")


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.hooks.drift_auditor import (
    _is_exempt_redir_norm,
    _is_exempt_scratch_dir_norm,
    _is_mutating_shell_command,
    check_auditor_write_block,
)
from harness.hooks.post_invocation_hook import evaluate_post_invocation

class TestT4CtxGateAndInvestigatorScratchMkdir(unittest.TestCase):
    """T4 context gate and investigator scratch mkdir/redirection contracts."""

    def test_t4_ctx_gate_and_investigator_scratch_mkdir_redir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            art = root / "art"
            (ws / ".dirtyroom" / "ghidra").mkdir(parents=True)
            (ws / ".dirtyroom" / "ghidra" / "cache.gpr").write_text("", encoding="utf-8")
            sd = root / "state"
            res = evaluate_post_invocation(
                {
                    "conversationId": "inv-low-ctx",
                    "role": "investigator",
                    "workspacePaths": [str(ws)],
                    "initialNumSteps": 52,
                    "totalTokens": 48_000,
                    "maxContextTokens": 200_000,
                },
                state_dir=sd,
            )
            self.assertEqual(res["injectSteps"], [])

            # mkdir -p and redirection inside artifact/repo/./scratch allowed; control-flow bypass, empty roots & sibling scratch denied
            art_p = art.as_posix()
            ws_p = ws.as_posix()
            root_p = root.as_posix()
            ok_cmd = f"mkdir -p {art_p}/scratch && echo probe > {art_p}/scratch/out.txt"
            self.assertFalse(_is_mutating_shell_command("mkdir -p scratch/sub", allow_scratch=True))
            self.assertFalse(_is_mutating_shell_command("mkdir -p ./scratch/sub && echo hi > ./scratch/out.txt", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertFalse(_is_mutating_shell_command(ok_cmd, allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command("if mkdir /etc/evil; then echo ok; fi", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command("mkdir -p /etc/scratch/pwn", allow_scratch=True, scratch_roots=[]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {root_p}/other/scratch/sub", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {ws_p}/src/newdir", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {art_p}/scratch/../../escape", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            allow_blk = check_auditor_write_block({
                "role": "investigator",
                "artifactDirectoryPath": str(art),
                "workspacePaths": [str(ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": ok_cmd}},
            })
            self.assertIsNone(allow_blk)
            self.assertFalse(_is_exempt_redir_norm("/tmp/foo/../etc/passwd", True))
            self.assertFalse(_is_exempt_scratch_dir_norm("scratch/../escape"))
            self.assertIsNone(check_auditor_write_block({
                "role": "investigator",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "mkdir -p scratch/sub"}},
            }))
            deny_no_ws_abs = check_auditor_write_block({
                "role": "investigator",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "mkdir -p /etc/scratch/pwn"}},
            })
            self.assertIsNotNone(deny_no_ws_abs)
            self.assertEqual(deny_no_ws_abs["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
