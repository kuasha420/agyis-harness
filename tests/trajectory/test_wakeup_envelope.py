# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic black-box tests for Atomic CID-Scoped Wake-Up Envelope & `agyis checkpoint prep` (Wave 3, Issue #162).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from typing import Dict, Iterator, Optional

from harness.cli import build_parser, main as cli_main
from harness.cli_parsers_ops_ext import register_checkpoint_parser
from harness.commands.checkpoint import cmd_checkpoint
from harness.trajectory.wakeup_envelope import (
    MAX_WAKEUP_ENVELOPE_BYTES,
    _resolve_conv_id,
    consume_wakeup_envelope,
    format_wakeup_prompt_block,
    get_wakeup_envelope_path,
    read_wakeup_envelope,
    write_wakeup_envelope,
)

import pytest

pytestmark = pytest.mark.integration


@contextmanager
def _env_override(updates: Dict[str, Optional[str]]) -> Iterator[None]:
    """Hermetically applies temporary os.environ overrides and restores original values."""
    keys = set(updates.keys())
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k, v in updates.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, orig in saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig


def _init_real_git_repo(ws: Path) -> None:
    """Initializes a real local git repository with one committed file and one dirty modification."""
    subprocess.run(["git", "init", "-b", "feat/wave3-test"], cwd=str(ws), check=True, capture_output=True)
    tracked = ws / "app.py"
    tracked.write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(ws), check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=Agyis Test", "-c", "user.email=test@agyis.local", "commit", "-m", "init"],
        cwd=str(ws),
        check=True,
        capture_output=True,
    )
    tracked.write_text("VALUE = 2\n", encoding="utf-8")
    (ws / "untracked.txt").write_text("wip\n", encoding="utf-8")


def _seed_brain_subagents(brain_dir: Path, root_cid: str) -> None:
    """Creates real root and child subagent transcript fixtures (ACTIVE, STALE, PARKED, COMPLETED, DEAD)."""
    now = time.time()

    root_logs = brain_dir / root_cid / ".system_generated" / "logs"
    root_logs.mkdir(parents=True, exist_ok=True)
    root_transcript = root_logs / "transcript.jsonl"
    root_steps = [
        {"role": "user", "content": "[AGYIS-ROLE: coordinator] Coordinate Wave 3"},
        {
            "role": "assistant",
            "tool_calls": [
                {"name": "invoke_subagent", "args": {"typeName": "self", "role": "Active Builder"}},
                {"name": "invoke_subagent", "args": {"typeName": "research", "role": "Stale Investigator"}},
                {"name": "swarm", "args": {"action": "add", "name": "parked-worker"}},
                {"name": "invoke_subagent", "args": {"typeName": "self", "role": "Dead Builder"}},
            ],
        },
    ]
    root_transcript.write_text("\n".join(json.dumps(s) for s in root_steps) + "\n", encoding="utf-8")

    # 1. ACTIVE child subagent
    active_cid = "sub-active-1"
    active_logs = brain_dir / active_cid / ".system_generated" / "logs"
    active_logs.mkdir(parents=True, exist_ok=True)
    active_t = active_logs / "transcript.jsonl"
    active_t.write_text(
        "\n".join([
            json.dumps({
                "conversation_id": active_cid,
                "parent_conversation_id": root_cid,
                "role": "user",
                "content": "[AGYIS-ROLE: builder] Implement wakeup module",
            }),
            json.dumps({"role": "assistant", "content": "Working on implementation", "token_count": 12000}),
        ]) + "\n",
        encoding="utf-8",
    )

    # 2. STALE child subagent (>300s, <1800s)
    stale_cid = "sub-stale-2"
    stale_logs = brain_dir / stale_cid / ".system_generated" / "logs"
    stale_logs.mkdir(parents=True, exist_ok=True)
    stale_t = stale_logs / "transcript.jsonl"
    stale_t.write_text(
        json.dumps({
            "conversation_id": stale_cid,
            "parent_conversation_id": root_cid,
            "role": "user",
            "content": "[AGYIS-ROLE: investigator] Audit edge cases",
            "token_count": 8000,
        }) + "\n",
        encoding="utf-8",
    )
    stale_ts = now - 600.0
    os.utime(stale_t, (stale_ts, stale_ts))

    # 3. PARKED child subagent (swarm_wait without [done])
    parked_cid = "sub-parked-3"
    parked_logs = brain_dir / parked_cid / ".system_generated" / "logs"
    parked_logs.mkdir(parents=True, exist_ok=True)
    parked_t = parked_logs / "transcript.jsonl"
    parked_t.write_text(
        "\n".join([
            json.dumps({
                "conversation_id": parked_cid,
                "parent_conversation_id": root_cid,
                "role": "user",
                "content": "[AGYIS-ROLE: reviewer] Review PR diff",
            }),
            json.dumps({
                "role": "assistant",
                "tool_calls": [{"name": "swarm_wait", "args": {}}],
                "token_count": 4000,
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # 4. COMPLETED child subagent (must NOT be preserved as live)
    done_cid = "sub-done-4"
    done_logs = brain_dir / done_cid / ".system_generated" / "logs"
    done_logs.mkdir(parents=True, exist_ok=True)
    done_t = done_logs / "transcript.jsonl"
    done_t.write_text(
        "\n".join([
            json.dumps({
                "conversation_id": done_cid,
                "parent_conversation_id": root_cid,
                "role": "user",
                "content": "[AGYIS-ROLE: custodian] Old task",
            }),
            json.dumps({
                "role": "assistant",
                "tool_calls": [{"name": "finish", "args": {}}],
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # 5. DEAD child subagent (>1800s; must NOT be preserved as live)
    dead_cid = "sub-dead-5"
    dead_logs = brain_dir / dead_cid / ".system_generated" / "logs"
    dead_logs.mkdir(parents=True, exist_ok=True)
    dead_t = dead_logs / "transcript.jsonl"
    dead_t.write_text(
        json.dumps({
            "conversation_id": dead_cid,
            "parent_conversation_id": root_cid,
            "role": "user",
            "content": "[AGYIS-ROLE: builder] Timed out task",
            "token_count": 3000,
        }) + "\n",
        encoding="utf-8",
    )
    dead_ts = now - 3600.0
    os.utime(dead_t, (dead_ts, dead_ts))


class TestWakeupEnvelope(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir = self.root / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir = self.root / "app_data"
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self._env_ctx = _env_override({
            "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
            "AGYIS_APP_DATA_DIR": str(self.app_dir),
            "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
            "AGYIS_BRAIN_DIR": str(self.brain_dir),
            "ANTIGRAVITY_BRAIN_DIR": str(self.brain_dir),
            "AGYIS_CONVERSATIONS_DIR": str(self.app_dir / "conversations"),
            "ANTIGRAVITY_CONVERSATION_ID": None,
            "AGYIS_CONVERSATION_ID": None,
            "GEMINI_CONVERSATION_ID": None,
            "ANTIGRAVITY_SOURCE_METADATA": None,
        })
        self._env_ctx.__enter__()

    def tearDown(self) -> None:
        self._env_ctx.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_write_preserves_live_subagents_git_plan_without_pause_gate(self) -> None:
        _init_real_git_repo(self.ws)
        plan_file = self.ws / ".agents" / "artifacts" / "implementation_plan.md"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(
            "# Wave 3 Plan\n\n"
            "### Phase 1: Core\n"
            "- [x] Write leaf module\n"
            "- [ ] Wire CLI prep\n",
            encoding="utf-8",
        )
        cid = "root-wave3-cid-1"
        _seed_brain_subagents(self.brain_dir, cid)

        env = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            note="Resume Wave 3 CLI wiring and run full gates.",
            state_dir=self.state_dir,
            brain_dir=self.brain_dir,
            plan_path=plan_file,
            orchestrator_role="flight_director",
        )

        cp_file = self.ws / ".agents" / "artifacts" / "checkpoints" / f"{cid}.md"
        env_file = get_wakeup_envelope_path(cid, state_dir=self.state_dir)
        pause_gate = self.ws / ".agents" / "artifacts" / "pause_gate.json"

        self.assertTrue(cp_file.is_file())
        self.assertTrue(env_file.is_file())
        self.assertTrue((self.state_dir / f".wakeup_{cid}.lock").exists())
        self.assertFalse(pause_gate.exists())

        self.assertEqual(env["conversation_id"], cid)
        self.assertEqual(env["note"], "Resume Wave 3 CLI wiring and run full gates.")
        self.assertTrue(env["preserve_active_subagents"])
        self.assertFalse(env["consumed"])
        self.assertEqual(env["git"]["branch"], "feat/wave3-test")
        self.assertTrue(env["git"]["is_dirty"])
        self.assertIn("app.py", env["git"]["modified_files"])
        self.assertIn("untracked.txt", env["git"]["untracked_files"])
        self.assertEqual(env["plan"]["completed_tasks"], 1)
        self.assertEqual(env["plan"]["total_tasks"], 2)
        self.assertEqual(env["plan"]["next_pending_task"], "Wire CLI prep")

        by_cid = {item["conversation_id"]: item for item in env["live_subagents"]}
        self.assertIn("sub-active-1", by_cid)
        self.assertIn("sub-stale-2", by_cid)
        self.assertIn("sub-parked-3", by_cid)
        self.assertNotIn("sub-done-4", by_cid)
        self.assertNotIn("sub-dead-5", by_cid)
        self.assertNotIn(cid, by_cid)
        self.assertEqual(by_cid["sub-active-1"]["liveness_state"], "ACTIVE")
        self.assertEqual(by_cid["sub-stale-2"]["liveness_state"], "STALE")
        self.assertEqual(by_cid["sub-parked-3"]["liveness_state"], "PARKED")
        self.assertTrue(by_cid["sub-parked-3"]["is_parked"])

        block = format_wakeup_prompt_block(env)
        self.assertIn("[AGYIS WAKE-UP ENVELOPE]", block)
        self.assertIn("Resume Wave 3 CLI wiring and run full gates.", block)
        self.assertIn("sub-active-1", block)
        self.assertIn("sub-parked-3", block)
        self.assertIn("zero /pause", block)
        self.assertEqual(format_wakeup_prompt_block(None), "")
        self.assertEqual(format_wakeup_prompt_block({}), "")

    def test_preserve_existing_note_and_consumed_cycle_reset(self) -> None:
        cid = "cid-note-preserve"
        write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            note="Keep this operator instruction",
            state_dir=self.state_dir,
        )
        refreshed = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            note=None,
            preserve_existing_note=True,
            state_dir=self.state_dir,
        )
        self.assertEqual(refreshed["note"], "Keep this operator instruction")
        self.assertFalse(refreshed["consumed"])

        consumed = consume_wakeup_envelope(cid, consumed_by=cid, state_dir=self.state_dir)
        self.assertIsNotNone(consumed)
        assert consumed is not None
        self.assertTrue(consumed["consumed"])
        self.assertIsInstance(consumed["consumed_at"], float)
        self.assertTrue(str(consumed["consumed_iso"]).endswith("Z"))
        self.assertEqual(consumed["consumed_by"], cid)

        # After consumption, preserve_existing_note=True must NOT resurrect old consumed notes
        next_cycle = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            note=None,
            preserve_existing_note=True,
            state_dir=self.state_dir,
        )
        self.assertIsNone(next_cycle["note"])
        self.assertFalse(next_cycle["consumed"])
        self.assertIsNone(next_cycle["consumed_at"])

    def test_atomic_one_shot_consume_idempotency_under_concurrency(self) -> None:
        cid = "cid-concurrent-consume"
        write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            note="One-shot invariant",
            state_dir=self.state_dir,
        )

        def _worker(idx: int) -> Optional[Dict[str, object]]:
            return consume_wakeup_envelope(cid, consumed_by=f"reader-{idx}", state_dir=self.state_dir)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_worker, range(6)))

        winners = [r for r in results if r is not None]
        self.assertEqual(len(winners), 1)
        self.assertTrue(winners[0]["consumed"])
        self.assertIsNone(consume_wakeup_envelope(cid, state_dir=self.state_dir))
        self.assertIsNone(read_wakeup_envelope(cid, state_dir=self.state_dir, include_consumed=False))
        stored = read_wakeup_envelope(cid, state_dir=self.state_dir, include_consumed=True)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertTrue(stored["consumed"])

    def test_corrupt_and_oversized_envelope_fail_open(self) -> None:
        cid_corrupt = "cid-corrupt"
        p_corrupt = get_wakeup_envelope_path(cid_corrupt, state_dir=self.state_dir)
        p_corrupt.write_text("{broken json", encoding="utf-8")
        self.assertIsNone(read_wakeup_envelope(cid_corrupt, state_dir=self.state_dir))
        self.assertIsNone(consume_wakeup_envelope(cid_corrupt, state_dir=self.state_dir))

        cid_list = "cid-non-dict"
        get_wakeup_envelope_path(cid_list, state_dir=self.state_dir).write_text("[1, 2, 3]", encoding="utf-8")
        self.assertIsNone(read_wakeup_envelope(cid_list, state_dir=self.state_dir))

        cid_big = "cid-oversized"
        p_big = get_wakeup_envelope_path(cid_big, state_dir=self.state_dir)
        p_big.write_text(json.dumps({"pad": "x" * (MAX_WAKEUP_ENVELOPE_BYTES + 128)}), encoding="utf-8")
        self.assertIsNone(read_wakeup_envelope(cid_big, state_dir=self.state_dir))
        self.assertIsNone(consume_wakeup_envelope(cid_big, state_dir=self.state_dir))

    def test_cli_checkpoint_prep_and_pre_post_flag_ordering(self) -> None:
        (self.ws / "cli_work.py").write_text("CLI = True\n", encoding="utf-8")
        cid_post = "cid/cli:post"
        cid_pre = "cid-cli-pre"
        parser = build_parser()

        # Verify register_checkpoint_parser directly registers prep with --note/--cid/--session-id
        standalone = argparse.ArgumentParser(prog="agyis")
        standalone_sub = standalone.add_subparsers(dest="cmd")
        register_checkpoint_parser(standalone_sub)
        ns_direct = standalone.parse_args([
            "checkpoint", "prep", "--cid", cid_pre, "--note", "Direct parser note", "--workspace", str(self.ws), "--json",
        ])
        self.assertEqual(ns_direct.checkpoint_action, "prep")
        self.assertEqual(ns_direct.session_id, cid_pre)
        self.assertEqual(ns_direct.note, "Direct parser note")
        out_direct = io.StringIO()
        with redirect_stdout(out_direct):
            rc_direct = cmd_checkpoint(ns_direct)
        self.assertEqual(rc_direct, 0)
        self.assertEqual(json.loads(out_direct.getvalue())["note"], "Direct parser note")

        # Verify parser accepts pre/post ordering for --cid / --session-id / --note / --json
        ns_pre = parser.parse_args([
            "checkpoint", "--cid", cid_pre, "--note", "Pre flag note", "--workspace", str(self.ws), "--json", "prep",
        ])
        self.assertEqual(ns_pre.checkpoint_action, "prep")
        self.assertEqual(ns_pre.session_id, cid_pre)
        self.assertEqual(ns_pre.note, "Pre flag note")
        self.assertTrue(ns_pre.json)

        ns_post = parser.parse_args([
            "checkpoint", "prep", "--session-id", cid_post, "--note", "Post flag note", "-w", str(self.ws), "--json",
        ])
        self.assertEqual(ns_post.checkpoint_action, "prep")
        self.assertEqual(ns_post.session_id, cid_post)
        self.assertEqual(ns_post.note, "Post flag note")
        self.assertTrue(ns_post.json)

        # Verify pre- and post-subcommand --cid / --session-id work across shared subparsers
        ns_status = parser.parse_args(["checkpoint", "--cid", cid_pre, "status"])
        self.assertEqual(ns_status.session_id, cid_pre)
        ns_verify = parser.parse_args(["checkpoint", "--cid", cid_pre, "verify"])
        self.assertEqual(ns_verify.session_id, cid_pre)
        for sub_name in ("create", "generate", "verify", "status", "prune"):
            ns_sub_post = parser.parse_args(["checkpoint", sub_name, "--cid", cid_post])
            self.assertEqual(ns_sub_post.session_id, cid_post)
            ns_sub_alias = parser.parse_args(["checkpoint", sub_name, "--session-id", cid_pre])
            self.assertEqual(ns_sub_alias.session_id, cid_pre)

        rc_json = 0
        out_json = io.StringIO()
        with redirect_stdout(out_json):
            rc_json = cli_main([
                "checkpoint", "prep",
                "--cid", cid_post,
                "--note", "Preserve subagent pool",
                "--workspace", str(self.ws),
                "--json",
            ])
        self.assertEqual(rc_json, 0)
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["conversation_id"], cid_post)
        self.assertEqual(payload["note"], "Preserve subagent pool")
        self.assertTrue(payload["preserve_active_subagents"])
        self.assertTrue(Path(payload["envelope_path"]).is_file())
        self.assertTrue((self.ws / payload["checkpoint_path"]).is_file())

        out_txt = io.StringIO()
        with redirect_stdout(out_txt):
            rc_txt = cli_main([
                "checkpoint", "--cid", cid_pre, "--note", "Human text check", "-w", str(self.ws), "prep",
            ])
        self.assertEqual(rc_txt, 0)
        txt = out_txt.getvalue()
        self.assertIn("Pre-Compaction Wake-Up Envelope Prepared", txt)
        self.assertIn(cid_pre, txt)
        self.assertIn("Human text check", txt)
        self.assertIn("zero /pause", txt)
        stored = read_wakeup_envelope(cid_pre, state_dir=self.state_dir)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertEqual(stored["note"], "Human text check")

    def test_session_scoped_brain_dir_non_git_fallbacks_and_prompt_formatting(self) -> None:
        cid = "root-session-brain-1"
        _seed_brain_subagents(self.brain_dir, cid)

        # Passing session-scoped brain_dir (b_path.name == eff_cid) normalizes to parent brain_dir
        env_scoped = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            brain_dir=self.brain_dir / cid,
            state_dir=self.state_dir,
        )
        scoped_cids = {s["conversation_id"] for s in env_scoped["live_subagents"]}
        self.assertEqual(scoped_cids, {"sub-active-1", "sub-stale-2", "sub-parked-3"})

        # Non-git workspace + missing CID -> 'session' fallback & detached/unknown git state
        non_git_ws = self.root / "plain_ws"
        non_git_ws.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(_resolve_conv_id(None, fallback_session=False))
        self.assertIsNone(_resolve_conv_id("default", fallback_session=False))
        self.assertEqual(_resolve_conv_id(None, fallback_session=True), "session")
        self.assertIsNone(read_wakeup_envelope("default", state_dir=self.state_dir))
        self.assertIsNone(consume_wakeup_envelope("default", state_dir=self.state_dir))

        env_plain = write_wakeup_envelope(workspace_dir=non_git_ws, conv_id=None, state_dir=self.state_dir)
        self.assertEqual(env_plain["conversation_id"], "session")
        self.assertEqual(env_plain["git"]["branch"], "detached")
        self.assertEqual(env_plain["git"]["commit_short"], "unknown")
        self.assertFalse(env_plain["git"]["is_dirty"])

        with _env_override({"ANTIGRAVITY_CONVERSATION_ID": "env-root-fallback-1"}):
            self.assertEqual(_resolve_conv_id(None, fallback_session=False), "env-root-fallback-1")
            env_from_env = write_wakeup_envelope(workspace_dir=non_git_ws, conv_id=None, state_dir=self.state_dir)
            self.assertEqual(env_from_env["conversation_id"], "env-root-fallback-1")

        # format_wakeup_prompt_block: clean git + empty live_subagents, and >20 subagent cap
        clean_block = format_wakeup_prompt_block({
            "conversation_id": "cid-clean",
            "orchestrator_role": "coordinator",
            "git": {"branch": "main", "commit_short": "abc1234", "is_dirty": False},
            "live_subagents": [],
            "preserve_active_subagents": True,
        })
        self.assertIn("Git: main @ abc1234 (CLEAN)", clean_block)
        self.assertIn("Preserved Live Subagents: none (preserve_active_subagents=True, zero /pause)", clean_block)

        many_subs = [
            {
                "conversation_id": f"sub-{idx:02d}",
                "role": "builder",
                "liveness_state": "ACTIVE",
                "health_zone": "HEALTHY",
                "step_count": idx,
            }
            for idx in range(25)
        ]
        capped_block = format_wakeup_prompt_block({
            "conversation_id": "cid-capped",
            "live_subagents": many_subs,
            "preserve_active_subagents": True,
        })
        self.assertIn("Preserved Live Subagents (25", capped_block)
        self.assertIn("sub-19", capped_block)
        self.assertNotIn("sub-20", capped_block)

    def test_invalid_workspace_and_os_error_guards(self) -> None:
        missing_ws = self.root / "nonexistent_workspace"
        reg_file = self.root / "regular_file.txt"
        reg_file.write_text("not a dir\n", encoding="utf-8")

        for subcmd in ("prep", "create"):
            for bad_ws in (missing_ws, reg_file):
                # JSON mode -> exit 1, structured error, no directory created
                out_j, err_j = io.StringIO(), io.StringIO()
                with redirect_stdout(out_j), redirect_stderr(err_j):
                    rc_j = cli_main(["checkpoint", subcmd, "--workspace", str(bad_ws), "--json"])
                self.assertEqual(rc_j, 1)
                err_payload = json.loads(out_j.getvalue())
                self.assertEqual(err_payload["status"], "error")
                self.assertEqual(err_payload["workspace"], str(bad_ws))
                self.assertTrue(err_payload["error"])

                # Text mode -> exit 1, stderr FAIL badge, empty stdout
                out_t, err_t = io.StringIO(), io.StringIO()
                with redirect_stdout(out_t), redirect_stderr(err_t):
                    rc_t = cli_main(["checkpoint", subcmd, "--workspace", str(bad_ws)])
                self.assertEqual(rc_t, 1)
                self.assertEqual(out_t.getvalue(), "")
                self.assertIn("✕", err_t.getvalue())
                self.assertIn(str(bad_ws), err_t.getvalue())

        self.assertFalse(missing_ws.exists())
        self.assertTrue(reg_file.is_file())

        # OSError during write (impossible parent under regular file via --out)
        bad_out = reg_file / "impossible" / "cp.md"
        for subcmd in ("prep", "create"):
            out_os_j, err_os_j = io.StringIO(), io.StringIO()
            with redirect_stdout(out_os_j), redirect_stderr(err_os_j):
                rc_os_j = cli_main([
                    "checkpoint", subcmd, "--workspace", str(self.ws), "--out", str(bad_out), "--json",
                ])
            self.assertEqual(rc_os_j, 1)
            os_payload = json.loads(out_os_j.getvalue())
            self.assertEqual(os_payload["status"], "error")
            self.assertEqual(os_payload["workspace"], str(self.ws))

            out_os_t, err_os_t = io.StringIO(), io.StringIO()
            with redirect_stdout(out_os_t), redirect_stderr(err_os_t):
                rc_os_t = cli_main([
                    "checkpoint", subcmd, "--workspace", str(self.ws), "--out", str(bad_out),
                ])
            self.assertEqual(rc_os_t, 1)
            self.assertIn("✕", err_os_t.getvalue())


if __name__ == "__main__":
    unittest.main()
