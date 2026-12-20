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
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from harness.hooks.post_invocation_hook import evaluate_post_invocation, main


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
    (sym_dir / "symbols.db").write_bytes(b"SQLite format 3\x00")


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
        self.assertIn("neutral engineering terminology", msg)
        self.assertIn("Retries remaining: 2", msg)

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
        self.assertIn("4100 bytes", msg)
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
        # Step delta >= 50 fires non-blocking and updates last_re_materialize_step
        res_step = evaluate_post_invocation(
            {"conversationId": "cid-re", "workspacePaths": [str(self.ws)], "initialNumSteps": 50, "turnId": "t1"},
            state_dir=self.state_dir,
        )
        self._assert_wire_contract(res_step)
        self.assertEqual(res_step["terminationBehavior"], "")
        self.assertEqual(len(res_step["injectSteps"]), 1)
        state = json.loads(self._state_file("cid-re").read_text(encoding="utf-8"))
        self.assertEqual(state["last_re_materialize_step"], 50)

        # Next turn at step 55 with 65% ctx does not spam (delta < 15)
        res_cool = evaluate_post_invocation(
            {
                "conversationId": "cid-re",
                "workspacePaths": [str(self.ws)],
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
        self.assertIn("ctx 65%", res_ctx["injectSteps"][0]["systemMessage"]["systemMessage"])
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


if __name__ == "__main__":
    unittest.main()
