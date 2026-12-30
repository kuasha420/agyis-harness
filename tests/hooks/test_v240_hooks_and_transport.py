# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Phase 3 (v2.40.0 / agy 1.5.30) hook & transport upgrades."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error


class TestSourceMetadataSSOT(unittest.TestCase):
    """Tests parse_antigravity_source_metadata and its 4 canonical consumers."""

    def test_parse_nested_and_toplevel_fields(self) -> None:
        from harness.utils.context import parse_antigravity_source_metadata

        raw = json.dumps({
            "conversationId": "top-cid",
            "rootConversationId": "root-cid-1",
            "stepIndex": "42",
            "tool": {"toolCall": {"name": "run_command"}},
        })
        parsed = parse_antigravity_source_metadata({"ANTIGRAVITY_SOURCE_METADATA": raw})
        self.assertEqual(parsed["conversation_id"], "top-cid")
        self.assertEqual(parsed["root_conversation_id"], "root-cid-1")
        self.assertEqual(parsed["step_index"], 42)
        self.assertEqual(parsed["tool_name"], "run_command")
        self.assertEqual(parse_antigravity_source_metadata({"ANTIGRAVITY_SOURCE_METADATA": "{bad"}), {})

    def test_resolve_conv_and_brain_ambient_run_cmd_guard(self) -> None:
        from harness.hooks.role_state_store import resolve_conv_and_brain

        meta = json.dumps({"tool": {"conversationId": "cid-ambient", "toolCall": {"name": "run_command"}}})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta, "AGYIS_CONVERSATION_ID": ""}, clear=False):
            os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
            os.environ.pop("GEMINI_CONVERSATION_ID", None)
            cid, _ = resolve_conv_and_brain({})
            self.assertEqual(cid, "default")

        meta_read = json.dumps({"tool": {"conversationId": "cid-read", "toolCall": {"name": "read_file"}}})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta_read, "AGYIS_CONVERSATION_ID": ""}, clear=False):
            os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
            os.environ.pop("GEMINI_CONVERSATION_ID", None)
            cid_read, _ = resolve_conv_and_brain({})
            self.assertEqual(cid_read, "cid-read")

        # When metadata CID differs from ANTIGRAVITY_CONVERSATION_ID, ambient_run_cmd is False -> resolves active_cid
        meta_other = json.dumps({"tool": {"conversationId": "cid-other", "toolCall": {"name": "run_command"}}})
        with patch.dict(
            os.environ,
            {"ANTIGRAVITY_CONVERSATION_ID": "cid-active", "ANTIGRAVITY_SOURCE_METADATA": meta_other},
            clear=False,
        ):
            cid_active, _ = resolve_conv_and_brain({})
            self.assertEqual(cid_active, "cid-active")

    def test_resolve_checkpoint_step_count_metadata_fallback(self) -> None:
        from harness.trajectory.sqlite_reader import resolve_checkpoint_step_count

        meta = json.dumps({"conversationId": "cid-match", "stepIndex": 17})
        with patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta}, clear=False):
            self.assertEqual(resolve_checkpoint_step_count({}, conv_id="cid-match"), 17)
            self.assertIsNone(resolve_checkpoint_step_count({}, conv_id="cid-other"))

    def test_resolve_active_root_conversation_id_honors_root_metadata(self) -> None:
        from harness.subagents.liveness import resolve_active_root_conversation_id

        meta = json.dumps({"tool": {"conversationId": "child-1", "rootConversationId": "root-direct-1"}})
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"ANTIGRAVITY_SOURCE_METADATA": meta}, clear=False):
            for k in ("ANTIGRAVITY_CONVERSATION_ID", "CONVERSATION_ID", "AGYIS_CONVERSATION_ID"):
                os.environ.pop(k, None)
            self.assertEqual(resolve_active_root_conversation_id(app_data_dir=Path(td)), "root-direct-1")


class TestCommandSafetyV1530(unittest.TestCase):
    """Tests conditional PATH= injection, grep remediation, and omitted-decision overwrite."""

    def test_inject_path_shims_skips_when_already_first(self) -> None:
        from harness.hooks.command_safety_hook import inject_path_shims

        with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
             patch("harness.hooks.command_safety_hook.os.pathsep", ":"), \
             patch("harness.hooks.command_safety_hook.get_user_path_shims", return_value=["/opt/shims/bin"]):
            with patch.dict(os.environ, {"PATH": "/opt/shims/bin:/usr/bin"}, clear=False):
                mod, changed = inject_path_shims("rea verify")
                self.assertFalse(changed)
                self.assertEqual(mod, "rea verify")
            with patch.dict(os.environ, {"PATH": "/usr/bin:/opt/shims/bin"}, clear=False):
                mod2, changed2 = inject_path_shims("rea verify")
                self.assertTrue(changed2)
                self.assertTrue(mod2.startswith('export PATH="/opt/shims/bin:$PATH";'))

    def test_hermetic_python_path_skips_when_already_first(self) -> None:
        from harness.hooks.command_safety_hook import sanitize_command

        fake_bin = Path("/opt/uv/py314/bin")
        with patch("harness.hooks.command_safety_hook.find_hermetic_uv_python_bin", return_value=fake_bin):
            with patch.dict(os.environ, {"PATH": f"{fake_bin}:/usr/bin"}, clear=False):
                dec, mod, _ = sanitize_command("python3 -V")
                self.assertEqual(dec, "allow")
                self.assertIsNone(mod)

    def test_strict_permission_passthrough_omits_decision_on_overwrite(self) -> None:
        from harness.hooks.command_safety_hook import main as safety_main

        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "grep -rn foo ."}}}
        with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
             patch.dict(os.environ, {"AGYIS_STRICT_PERMISSION_PASSTHROUGH": "1"}, clear=False):
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as out:
                safety_main()
                res = json.loads(out.getvalue().strip())
                self.assertNotIn("decision", res)
                self.assertEqual(res["overwrite"]["CommandLine"], "grep -rn foo . || [ $? -eq 1 ]")


class TestAntiLoopV240(unittest.TestCase):
    """Tests tightened edit_file/read_file thresholds and tool-specific recovery guidance."""

    def test_read_file_and_edit_file_deny_on_third_identical_call(self) -> None:
        from harness.hooks.anti_loop_hook import check_anti_loop

        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            read_args = {"Path": "/tmp/a.py", "StartLine": 1, "EndLine": 20}
            self.assertEqual(check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)["decision"], "allow")
            res_r = check_anti_loop("read_file", read_args, "cid-r", state_dir=sd)
            self.assertEqual(res_r["decision"], "deny")
            self.assertIn("StartLine/EndLine/ByteOffset", res_r["reason"])
            # Paginated read_file with different StartLine is allowed
            self.assertEqual(
                check_anti_loop("read_file", {"Path": "/tmp/a.py", "StartLine": 21, "EndLine": 40}, "cid-r", state_dir=sd)["decision"],
                "allow",
            )

            edit_args = {"Path": "/tmp/a.py", "Target": "x = 1", "Replacement": "x = 2"}
            self.assertEqual(check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)["decision"], "allow")
            res_e = check_anti_loop("edit_file", edit_args, "cid-e", state_dir=sd)
            self.assertEqual(res_e["decision"], "deny")
            self.assertIn("Target", res_e["reason"])

            # view_file preserves MAX_REPEATS = 3
            view_args = {"AbsolutePath": "/tmp/a.py", "StartLine": 1, "EndLine": 10}
            for _ in range(3):
                self.assertEqual(check_anti_loop("view_file", view_args, "cid-v", state_dir=sd)["decision"], "allow")
            self.assertEqual(check_anti_loop("view_file", view_args, "cid-v", state_dir=sd)["decision"], "deny")


class TestRunnerAndUserMarkdownBadges(unittest.TestCase):
    """Tests Stop termination keys and high-signal metadata.user_markdown badges."""

    def test_runner_stop_termination_and_continuation_keys(self) -> None:
        from harness.hooks.runner import is_post_tool_use_context

        self.assertFalse(is_post_tool_use_context("stop-fence", json.dumps({"terminationReason": "completed"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"terminationReason": "USER_CANCELED", "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"termination_reason": "completed", "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"continuationActive": True, "toolCall": {"name": "x"}, "output": "ok"})))
        self.assertFalse(is_post_tool_use_context("hook", json.dumps({"continuation_active": True, "toolCall": {"name": "x"}, "output": "ok"})))

    def test_high_signal_user_markdown_badges(self) -> None:
        from harness.hooks.compaction_advisory import evaluate_red_zone_advisory, evaluate_safety_retry_advisory
        from harness.hooks.pre_invocation_steps import _build_pinning_and_reanchor_steps, _maybe_emit_horizon_advisory
        from harness.hooks.session_start_hook import evaluate_session_start
        from harness.trajectory import get_scaled_step_horizon

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # 1. Horizon badge vs routine step 20 (zero periodic cadence re-anchors)
            horizon_256k = get_scaled_step_horizon(256_000)
            steps_h: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps_h,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=horizon_256k,
                state_dir=None,
            )
            self.assertIn("user_markdown", steps_h[0]["systemMessage"].get("metadata", {}))

            steps_c: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps_c,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=20,
                state_dir=None,
            )
            self.assertEqual(steps_c, [])

            # 2. Post-compaction badge vs Turn-0 persona prompt
            pc_steps, _, _ = _build_pinning_and_reanchor_steps(
                role="deep_execution",
                conv_id="cid-pc",
                cp_idx=1,
                cp_rel=".agents/artifacts/checkpoints/cid-pc.md",
                max_ctx=256_000,
                has_explicit_step=True,
                step_count=0,
                is_post_compaction=True,
                is_fallback=False,
                defer_fallback_step0=False,
                state_dir=ws / "state",
                alert_file=None,
                existing_alert={},
                workspace_dir=ws,
            )
            self.assertIn("user_markdown", pc_steps[0]["systemMessage"].get("metadata", {}))

            t0_steps, _, _ = _build_pinning_and_reanchor_steps(
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                cp_rel="",
                max_ctx=256_000,
                has_explicit_step=True,
                step_count=0,
                is_post_compaction=False,
                is_fallback=False,
                defer_fallback_step0=False,
                state_dir=None,
                alert_file=None,
                existing_alert={},
                workspace_dir=ws,
            )
            self.assertNotIn("user_markdown", t0_steps[0]["systemMessage"].get("metadata", {}))

            # 3. Red-Zone & safety retry badges (512k & 0 max_ctx edge)
            rz = evaluate_red_zone_advisory(
                conv_id="cid-rz",
                cp_idx=0,
                role="deep_execution",
                tokens=470_000,
                eff_thresh=460_000,
                max_ctx=512_000,
                cp_rel=".agents/artifacts/checkpoints/cid-rz.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=10,
                state_dir=ws / "state",
                alert_file=ws / "state" / "alert.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            rz_md = rz[0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("/ 512,000", rz_md)
            self.assertIn("92%", rz_md)

            rz_zero = evaluate_red_zone_advisory(
                conv_id="cid-rz-zero",
                cp_idx=0,
                role="deep_execution",
                tokens=100,
                eff_thresh=100,
                max_ctx=0,
                cp_rel=".agents/artifacts/checkpoints/cid-rz-zero.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=1,
                state_dir=ws / "state",
                alert_file=ws / "state" / "alert_zero.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            self.assertIn("0%", rz_zero[0]["systemMessage"]["metadata"]["user_markdown"])

            t_dir = ws / "brain" / ".system_generated" / "logs"
            t_dir.mkdir(parents=True)
            (t_dir / "transcript.jsonl").write_text("{}\n", encoding="utf-8")
            with patch(
                "harness.hooks.compaction_advisory.inspect_safety_retry_tail",
                return_value={
                    "safety_warning": True,
                    "safety_retry_streak": 2,
                    "last_error_step_index": 6,
                    "safety_retries_remaining": 3,
                },
            ):
                sr = evaluate_safety_retry_advisory(conv_id="cid-sr", brain_path=ws / "brain", state_dir=ws / "state")
            self.assertIn("user_markdown", sr[0]["systemMessage"].get("metadata", {}))

            # 4. Pause gate session-start banner (explicit workspace & None fallback)
            from harness.hooks.session_start_hook import _build_pause_gate_session_step

            self.assertIsNone(_build_pause_gate_session_step([], None))
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
            self.assertIsNotNone(_build_pause_gate_session_step([], ws))
            ss_res = evaluate_session_start({"hookEventName": "SessionStart", "workspace": str(ws)}, workspace_dir=ws)
            self.assertTrue(any("Pause Gate Active" in (s.get("systemMessage", {}).get("metadata", {}).get("user_markdown") or "") for s in ss_res["injectSteps"]))

    def test_ui_only_update_notice_emits_empty_system_message_while_steering_keeps_text(self) -> None:
        from harness.hooks.compaction_advisory import evaluate_red_zone_advisory
        from harness.hooks.pre_invocation_steps import _maybe_emit_horizon_advisory
        from harness.hooks.session_start_hook import _build_update_notice_step

        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td)
            fake_notice = {
                "update_available": True,
                "installed_version": "2.0.0-rc4",
                "latest_version": "2.0.0",
                "channel": "rc",
            }
            with patch("harness.delivery.upgrade_notifier.is_update_check_disabled", return_value=False), \
                 patch("harness.delivery.upgrade_notifier.read_cached_update_notice", return_value=fake_notice):
                step = _build_update_notice_step("cid-ui-only", state_dir)

            self.assertIsNotNone(step)
            assert step is not None
            self.assertEqual(step["systemMessage"]["systemMessage"], "")
            self.assertIn("Agyis Update Available", step["systemMessage"]["metadata"]["user_markdown"])

            # Steering nudges retain non-empty model-facing systemMessage alongside user_markdown
            horizon_steps: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=horizon_steps,
                prompt_state={},
                role="deep_execution",
                conv_id="default",
                cp_idx=0,
                max_ctx=256_000,
                step_count=80,
                state_dir=None,
            )
            self.assertTrue(horizon_steps[0]["systemMessage"]["systemMessage"].strip())
            self.assertTrue(horizon_steps[0]["systemMessage"]["metadata"]["user_markdown"].strip())

            rz = evaluate_red_zone_advisory(
                conv_id="cid-steer-rz",
                cp_idx=0,
                role="deep_execution",
                tokens=235_000,
                eff_thresh=230_000,
                max_ctx=256_000,
                cp_rel=".agents/artifacts/checkpoints/cid-steer-rz.md",
                is_subagent=False,
                suppress_red_gauge=False,
                step_count=10,
                state_dir=state_dir,
                alert_file=state_dir / "alert.json",
                existing_alert={},
                eff_ws=None,
                brain_path=None,
            )
            self.assertTrue(rz[0]["systemMessage"]["systemMessage"].strip())
            self.assertTrue(rz[0]["systemMessage"]["metadata"]["user_markdown"].strip())


class TestLivenessSwarmPaneAndTransport(unittest.TestCase):
    """Tests 2.40.0 swarm_pane plan.json/channels discovery and shared ConversationService transport."""

    def test_extract_swarm_plan_tokens_and_channels(self) -> None:
        from harness.subagents.liveness import _extract_swarm_plan_tokens

        with tempfile.TemporaryDirectory() as td:
            b_dir = Path(td)
            swarm_dir = b_dir / "root-1" / ".system_generated" / "swarm"
            (swarm_dir / "channels").mkdir(parents=True)
            (swarm_dir / "plan.json").write_text(
                json.dumps({
                    "tasks": {"t1": {"conversationId": "worker-cid-1"}},
                    "threads": [{"id": "worker-cid-2"}, "worker-1", "", 123],
                    "channels": {"ch-alpha": {"agent_id": "worker-cid-3"}},
                }),
                encoding="utf-8",
            )
            (swarm_dir / "channels" / "chan-beta.json").write_text(
                json.dumps({"conversation_id": "worker-cid-4"}),
                encoding="utf-8",
            )
            tokens = _extract_swarm_plan_tokens(b_dir, "root-1")
            for expected in ("worker-cid-1", "worker-cid-2", "worker-cid-3", "worker-cid-4", "worker-1", "chan-beta", "t1", "ch-alpha"):
                self.assertIn(expected, tokens)

    def test_shared_conversation_api_and_summarizer_enrichment(self) -> None:
        from harness.crosstalk import crosstalk_db
        from harness.trajectory.checkpoint_summarizer import summarize_conversation
        from harness.utils import conversation_api

        self.assertIs(crosstalk_db.call_conversation_service, conversation_api.call_conversation_service)
        self.assertIs(crosstalk_db.get_live_conversation_metadata, conversation_api.get_live_conversation_metadata)

        # Offline / missing credentials fails open
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(conversation_api.get_live_conversation_metadata("cid-1"))

        # Sandbox refusal fails open
        with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, clear=False):
            with patch("urllib.request.OpenerDirector.open", side_effect=urllib.error.URLError(PermissionError("sandbox"))):
                self.assertIsNone(conversation_api.get_live_conversation_metadata("cid-1"))

        # Summarizer enrichment via mocked live metadata
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            logs = root / "brain" / "cid-live" / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            (logs / "transcript.jsonl").write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "user_input": "hello"}) + "\n",
                encoding="utf-8",
            )
            live_payload = {"title": "Live RPC Title", "run_state": "RUNNING", "tags": ["v2.40"], "parent_conversation_id": "root-0"}
            with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, clear=False):
                with patch("harness.utils.conversation_api.get_live_conversation_metadata", return_value=live_payload):
                    res = summarize_conversation("cid-live", brain_dir=root / "brain", app_data_roots=[root], use_rpc=True)
                    self.assertTrue(res["success"])
                    self.assertIn("Live RPC", res["title"])
                    self.assertNotEqual(res["run_state"], "UNKNOWN")
                    self.assertEqual(res["tags"], ["v2.40"])
                    self.assertIn("root-", res["parent_conversation_id"])
                    self.assertTrue(res["live_rpc_enriched"])

    def test_query_single_summaries_db_returns_normalized_rows(self) -> None:
        import sqlite3
        from harness.crosstalk.crosstalk_db import _query_single_summaries_db

        with tempfile.TemporaryDirectory() as td:
            app_root = Path(td)
            db_path = app_root / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER, "
                "last_modified_time TEXT, workspace_uris TEXT, parent_conversation_id TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES "
                "('cid-sum-1', 'Summary Title', 'Preview body', 4, '2026-12-15T12:00:00Z', 'file:///repo', '')"
            )
            conn.commit()
            conn.close()

            rows = _query_single_summaries_db(
                db_path,
                app_root,
                "desktop",
                query=None,
                project_id=None,
                norm_ws_uri=None,
                parent_conversation_id=None,
                include_children=True,
                limit=10,
                timeout=0.5,
            )
            self.assertIsInstance(rows, list)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["conversation_id"], "cid-sum-1")
            self.assertEqual(rows[0]["title"], "Summary Title")


if __name__ == "__main__":
    unittest.main()
