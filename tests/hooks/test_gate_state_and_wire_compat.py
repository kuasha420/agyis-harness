# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for harness.hooks.gate_state and harness.hooks.wire_compat helpers."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

import types

from harness.hooks import command_safety_hook as csh
from harness.hooks import composite_dispatch as cd
from harness.hooks.inline_script_guard import promote_inline_script_to_scratch
from harness.hooks.wire_compat import (
    LEGACY_WIRE_EVENT_ALIASES,
    LEGACY_WIRE_TOOL_ALIASES,
    REMOTE_AGENT_EVENT_ALIASES,
    REMOTE_AGENT_TOOL_ALIASES,
    drain_pending_advisories,
    get_legacy_wire_alias_hits,
    is_remote_agent_4b_payload,
    normalize_hook_payload,
    normalize_tool_name,
    reset_legacy_wire_alias_hits,
)


from harness.hooks.gate_state import (
    PauseGateStatus,
    is_pause_gate_active,
    is_plan_mode_active,
    read_pause_gate_status,
)
from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    extract_hook_event_name,
    parse_hook_payload,
    read_hook_stdin,
)


class _FakeBufferStream:
    def __init__(self, data: bytes, *, is_tty: bool = False, fail: bool = False) -> None:
        self.buffer = io.BytesIO(data)
        self._is_tty = is_tty
        self._fail = fail
        if fail:
            self.buffer.read = self._raise  # type: ignore[method-assign]

    def isatty(self) -> bool:
        return self._is_tty

    def _raise(self, _n: int = -1) -> bytes:
        raise OSError("boom")


class _FakeTextStream:
    def __init__(self, text: str, *, is_tty: bool = False) -> None:
        self._inner = io.StringIO(text)
        self._is_tty = is_tty

    def isatty(self) -> bool:
        return self._is_tty

    def read(self, n: int = -1) -> str:
        return self._inner.read(n)


class TestGateState(unittest.TestCase):
    def test_absent_gate_is_inactive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = read_pause_gate_status(Path(td), check_sentinel=True, check_parked_md=True)
            self.assertIsInstance(st, PauseGateStatus)
            self.assertFalse(st.active)
            self.assertEqual(st.status, "none")
            self.assertFalse(st.corrupt)
            self.assertFalse(is_pause_gate_active(Path(td)))

    def test_paused_and_pausing_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)
            for status in ("paused", "pausing", "PAUSED"):
                gate.write_text(json.dumps({"status": status}), encoding="utf-8")
                st = read_pause_gate_status(ws)
                self.assertTrue(st.active)
                self.assertEqual(st.status, status.lower())
                self.assertEqual(st.source_path, gate)
                self.assertTrue(is_pause_gate_active(ws))

    def test_resumed_is_authoritative_no_fallthrough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            art = ws / ".agents" / "artifacts"
            art.mkdir(parents=True)
            (art / "pause_gate.json").write_text(json.dumps({"status": "resumed"}), encoding="utf-8")
            (ws / ".pause_gate").write_text("paused", encoding="utf-8")
            (art / "PARKED_STATE.md").write_text("status: paused\n", encoding="utf-8")
            st = read_pause_gate_status(ws, check_sentinel=True, check_parked_md=True)
            self.assertFalse(st.active)
            self.assertEqual(st.status, "resumed")
            self.assertFalse(st.corrupt)

    def test_corrupt_and_non_object_json_fail_closed_vs_open(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)

            for raw in ("{bad json", '["not-a-dict"]'):
                gate.write_text(raw, encoding="utf-8")
                closed = read_pause_gate_status(ws, fail_closed=True)
                self.assertTrue(closed.active)
                self.assertTrue(closed.corrupt)
                self.assertEqual(closed.status, "corrupt")
                self.assertTrue(bool(closed.reason))

                opened = read_pause_gate_status(ws, fail_closed=False)
                self.assertFalse(opened.active)
                self.assertTrue(opened.corrupt)
                self.assertEqual(opened.status, "corrupt")

    def test_max_age_seconds_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            gate = ws / ".agents" / "artifacts" / "pause_gate.json"
            gate.parent.mkdir(parents=True)
            gate.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
            old_ts = time.time() - 7200
            os.utime(gate, (old_ts, old_ts))

            self.assertFalse(read_pause_gate_status(ws, max_age_seconds=3600).active)
            self.assertTrue(read_pause_gate_status(ws, max_age_seconds=10800).active)

    def test_parked_md_and_extra_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            tw = ws / ".agents" / "teamwork"
            tw.mkdir(parents=True)
            (tw / "PARKED_STATE.md").write_text("- **status**: paused\n", encoding="utf-8")
            st = read_pause_gate_status(ws, check_parked_md=True, extra_dirs=(".agents/artifacts", ".agents/teamwork"))
            self.assertTrue(st.active)
            self.assertEqual(st.source_path, tw / "PARKED_STATE.md")

    def test_is_plan_mode_active_variants(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            clean_env: dict[str, str] = {}
            self.assertFalse(is_plan_mode_active(ws, {}, env=clean_env))
            self.assertTrue(is_plan_mode_active(ws, {"mode": "plan"}, env=clean_env))
            self.assertTrue(is_plan_mode_active(ws, {"agentMode": "plan"}, env=clean_env))
            self.assertTrue(is_plan_mode_active(ws, {}, env={"AGY_MODE": "plan"}))
            self.assertTrue(is_plan_mode_active(ws, {}, env={"AGYIS_MODE": "plan"}))

            pf = ws / ".agents" / "artifacts" / "plan_mode.json"
            pf.parent.mkdir(parents=True)
            pf.write_text(json.dumps({"active": True}), encoding="utf-8")
            self.assertTrue(is_plan_mode_active(ws, check_file=True, env=clean_env))
            self.assertFalse(is_plan_mode_active(ws, check_file=False, env=clean_env))

            pf.write_text(json.dumps({"active": False}), encoding="utf-8")
            self.assertFalse(is_plan_mode_active(ws, check_file=True, env=clean_env))

            pf.write_text("{corrupt", encoding="utf-8")
            self.assertTrue(is_plan_mode_active(ws, check_file=True, fail_closed=True, env=clean_env))
            self.assertFalse(is_plan_mode_active(ws, check_file=True, fail_closed=False, env=clean_env))


class TestWireCompatHelpers(unittest.TestCase):
    def test_max_hook_payload_bytes_constant(self) -> None:
        self.assertEqual(MAX_HOOK_PAYLOAD_BYTES, 10_485_760)

    def test_read_hook_stdin_modes_and_truncation(self) -> None:
        self.assertEqual(read_hook_stdin(stream=_FakeBufferStream(b"ignored", is_tty=True)), "")
        self.assertEqual(read_hook_stdin(max_bytes=5, stream=_FakeBufferStream(b"abcdefgh")), "abcde")
        self.assertEqual(read_hook_stdin(max_bytes=4, stream=_FakeTextStream("123456")), "1234")
        err = io.StringIO()
        with patch("sys.stderr", err):
            self.assertEqual(read_hook_stdin(stream=_FakeBufferStream(b"", fail=True), label="TEST HOOK"), "")
        self.assertIn("TEST HOOK", err.getvalue())

    def test_parse_hook_payload(self) -> None:
        self.assertEqual(parse_hook_payload({"a": 1}), {"a": 1})
        self.assertEqual(parse_hook_payload(b'{"b": 2}'), {"b": 2})
        self.assertEqual(parse_hook_payload('{"c": 3}'), {"c": 3})
        self.assertEqual(parse_hook_payload("not json"), {})
        self.assertEqual(parse_hook_payload("[1, 2]"), {})
        self.assertEqual(parse_hook_payload(None), {})
        self.assertEqual(parse_hook_payload('{"k": "123456"}', max_bytes=8), {})

    def test_extract_hook_event_name(self) -> None:
        self.assertEqual(extract_hook_event_name({"hookEventName": "  PreToolUse "}), "pretooluse")
        self.assertEqual(extract_hook_event_name({"hookEvent": "PostToolUse"}), "posttooluse")
        self.assertEqual(extract_hook_event_name({"hook_event": "SessionStart"}), "sessionstart")
        self.assertEqual(extract_hook_event_name({"event": "Stop"}), "stop")
        self.assertEqual(extract_hook_event_name({}), "")


class TestWireCompatSurface4B(unittest.TestCase):
    def test_normalize_tool_name_aliases_and_passthrough(self) -> None:
        expected = {
            "code_execution": "run_command",
            "view_file": "read_file",
            "write_to_file": "write_file",
            "replace_file_content": "edit_file",
            "list_dir": "list_dir",
            "delete_file": "delete_file",
        }
        self.assertEqual(REMOTE_AGENT_TOOL_ALIASES, expected)
        for src, dst in expected.items():
            self.assertEqual(normalize_tool_name(src), dst)
            self.assertEqual(normalize_tool_name(f"  {src.upper()} "), dst)

        for passthrough in ("run_command", "read_file", "edit_file", "invoke_subagent", "mcp_cua-driver_click"):
            self.assertEqual(normalize_tool_name(passthrough), passthrough)
        self.assertEqual(normalize_tool_name(""), "")
        self.assertEqual(normalize_tool_name(None), "")

    def test_normalize_surface_4b_snake_case_payloads(self) -> None:
        pre_4b = {
            "hook_event": "pre_tool_execution",
            "environment_id": "env_cloud_01",
            "tool_call": {"id": "tc_1", "name": "code_execution", "args": {"command": "git status"}},
            "step_idx": 4,
            "workspace_paths": ["/workspace/repo"],
        }
        self.assertTrue(is_remote_agent_4b_payload(pre_4b))
        norm_pre = normalize_hook_payload(pre_4b)
        self.assertEqual(norm_pre["hookEventName"], "PreToolUse")
        self.assertEqual(norm_pre["toolName"], "run_command")
        self.assertEqual(norm_pre["rawToolName"], "code_execution")
        self.assertEqual(norm_pre["toolCall"], {"id": "tc_1", "name": "run_command", "args": {"command": "git status"}})
        self.assertEqual(norm_pre["toolInput"], {"command": "git status"})
        self.assertEqual(norm_pre["conversationId"], "env_cloud_01")
        self.assertEqual(norm_pre["stepIdx"], 4)
        self.assertEqual(norm_pre["workspacePaths"], ["/workspace/repo"])

        post_4b = {
            "event": "post_tool_execution",
            "environment_id": "env_cloud_02",
            "tool_name": "replace_file_content",
            "tool_input": {"TargetFile": "/workspace/a.py", "TargetContent": "x = 1"},
            "tool_output": "Replaced 1 block",
            "exit_code": 0,
        }
        self.assertTrue(is_remote_agent_4b_payload(post_4b))
        norm_post = normalize_hook_payload(post_4b)
        self.assertEqual(norm_post["hookEventName"], "PostToolUse")
        self.assertEqual(norm_post["toolName"], "edit_file")
        self.assertEqual(norm_post["rawToolName"], "replace_file_content")
        self.assertEqual(norm_post["toolCall"]["name"], "edit_file")
        self.assertEqual(norm_post["toolInput"]["TargetFile"], "/workspace/a.py")
        self.assertEqual(norm_post["toolOutput"], "Replaced 1 block")
        self.assertEqual(norm_post["toolResponse"], "Replaced 1 block")
        self.assertEqual(norm_post["exitCode"], 0)
        self.assertEqual(norm_post["conversationId"], "env_cloud_02")

        # Remaining 4B container tools + hook_event_name + tool_call.input aliases
        for raw_tool, expected_tool in (
            ("view_file", "read_file"),
            ("write_to_file", "write_file"),
            ("list_dir", "list_dir"),
            ("delete_file", "delete_file"),
        ):
            norm = normalize_hook_payload({"tool_name": raw_tool, "tool_input": {"path": "x"}})
            self.assertEqual(norm["toolName"], expected_tool)
            self.assertEqual(norm["toolCall"]["name"], expected_tool)

        hook_ev_name_payload = {
            "hook_event_name": "pre_tool_execution",
            "environment_id": "env_cloud_03",
            "tool_call": {"name": "view_file", "input": {"Path": "/workspace/README.md"}},
        }
        self.assertTrue(is_remote_agent_4b_payload(hook_ev_name_payload))
        norm_ev = normalize_hook_payload(hook_ev_name_payload)
        self.assertEqual(norm_ev["hookEventName"], "PreToolUse")
        self.assertEqual(norm_ev["toolName"], "read_file")
        self.assertEqual(norm_ev["toolInput"], {"Path": "/workspace/README.md"})
        self.assertEqual(norm_ev["toolCall"]["args"], {"Path": "/workspace/README.md"})

    def test_normalize_standard_desktop_camelcase_and_invalid_inputs(self) -> None:
        desktop = {
            "hookEventName": "PostToolUse",
            "conversationId": "cid-desktop",
            "toolName": "edit_file",
            "toolInput": {"Path": "/repo/app.py", "Target": "a"},
            "toolResponse": {"output": "Made 1 replacement"},
        }
        self.assertFalse(is_remote_agent_4b_payload(desktop))
        norm = normalize_hook_payload(desktop)
        self.assertEqual(norm["hookEventName"], "PostToolUse")
        self.assertEqual(norm["toolName"], "edit_file")
        self.assertEqual(norm["toolCall"], {"name": "edit_file", "args": {"Path": "/repo/app.py", "Target": "a"}})
        self.assertEqual(norm["toolResponse"], {"output": "Made 1 replacement"})
        self.assertEqual(norm["conversationId"], "cid-desktop")

        # JSON string and bytes inputs + fail-open on garbage
        self.assertEqual(
            normalize_hook_payload(json.dumps({"hook_event": "pre_tool_execution", "tool_name": "view_file"}))["toolName"],
            "read_file",
        )
        self.assertEqual(
            normalize_hook_payload(b'{"tool_name": "code_execution"}')["toolName"],
            "run_command",
        )
        self.assertEqual(normalize_hook_payload("not-json"), {})
        self.assertEqual(normalize_hook_payload(None), {})

    def test_composite_dispatch_handles_surface_4b_payloads_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(root / "state")}, clear=False):
                # 1. Surface 4B pre_tool_execution code_execution -> command-safety adds PAGER=cat
                pre_4b = json.dumps({
                    "hook_event": "pre_tool_execution",
                    "environment_id": "env_dispatch_1",
                    "tool_call": {"name": "code_execution", "args": {"command": "git status"}},
                    "workspace_paths": [str(root)],
                })
                with patch("harness.hooks.command_safety_hook.sys.platform", "linux"):
                    pre_res = cd.run_pre_tool_use(pre_4b)
                self.assertEqual(pre_res.get("decision"), "allow")
                self.assertIn("PAGER=cat", pre_res.get("overwrite", {}).get("CommandLine", ""))

                # 2. Surface 4B post_tool_execution replace_file_content -> edit-guard catches broken .py
                bad_py = root / "broken_4b.py"
                bad_py.write_text("def broken(:\n", encoding="utf-8")
                post_4b = json.dumps({
                    "hook_event": "post_tool_execution",
                    "environment_id": "env_dispatch_1",
                    "tool_name": "replace_file_content",
                    "tool_input": {"TargetFile": str(bad_py)},
                    "tool_output": "Replaced 1 block",
                    "workspace_paths": [str(root)],
                })
                post_res = cd.run_post_tool_use(post_4b)
                self.assertIn("overwriteResult", post_res)
                self.assertIn("[AGYIS:SYNTAX_ERR ", post_res["overwriteResult"])


def _fake_mod(main_fn):
    mod = types.ModuleType("_fake_hook")
    mod.main = main_fn
    return mod


class TestPreToolUseAllowReasonWireSafety(unittest.TestCase):
    """Ensures non-blocking PreToolUse responses never emit a wire `reason` key."""

    def test_composite_dispatch_strips_reason_on_non_blocking_decisions(self) -> None:
        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})
        cases = (
            ("allow_no_overwrite", {"decision": "allow", "reason": "[AGYIS COGNITIVE HINT] skipped SyntaxError"}),
            (
                "allow_with_overwrite",
                {
                    "decision": "allow",
                    "overwrite": {"CommandLine": "PAGER=cat git status"},
                    "reason": "[AGYIS COMMAND SAFETY] injected hermetic CPython / PAGER=cat / PATH",
                },
            ),
            (
                "auto_approve_no_overwrite",
                {"decision": "auto_approve", "reason": "read-only allowlist match"},
            ),
            (
                "auto_approve_with_overwrite",
                {
                    "decision": "auto_approve",
                    "overwrite": {"CommandLine": "PAGER=cat git status"},
                    "reason": "[AGYIS COMMAND SAFETY] enforced PAGER=cat",
                },
            ),
            (
                "passthrough_overwrite_only",
                {
                    "overwrite": {"CommandLine": "PAGER=cat git status"},
                    "reason": "[AGYIS COMMAND SAFETY] enforced PAGER=cat",
                },
            ),
        )
        for label, member_resp in cases:
            with self.subTest(case=label):
                def _mk(resp=member_resp):
                    def fake_import(mod_name: str):
                        def _main() -> None:
                            if mod_name == "harness.hooks.command_safety_hook":
                                print(json.dumps(resp))
                            else:
                                print(json.dumps({"decision": "allow"}))
                        return _fake_mod(_main)
                    return fake_import

                with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=_mk()):
                    out = cd.run_pre_tool_use(payload)
                self.assertNotIn("reason", out, f"{label} leaked wire reason: {out}")

    def test_composite_dispatch_preserves_reason_on_blocking_decisions(self) -> None:
        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}})
        for blocking_dec in ("ask", "force_ask", "deny_unless_prior_grant", "deny"):
            with self.subTest(decision=blocking_dec):
                def fake_import(mod_name: str, dec=blocking_dec):
                    def _main() -> None:
                        if mod_name == "harness.hooks.command_safety_hook":
                            print(json.dumps({"decision": "allow", "reason": "benign note"}))
                        elif mod_name == "harness.hooks.anti_drift_hook":
                            print(json.dumps({"decision": dec, "reason": f"blocked:{dec}"}))
                        else:
                            print(json.dumps({"decision": "allow"}))
                    return _fake_mod(_main)

                with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import):
                    out = cd.run_pre_tool_use(payload)
                self.assertEqual(out.get("decision"), blocking_dec)
                self.assertEqual(out.get("reason"), f"blocked:{blocking_dec}")

    def test_command_safety_hook_syntax_error_passthrough_has_no_wire_reason(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            broken_cmd = (
                "python3 -c 'import json; b={\"port\":1}; pad=\""
                + ("x" * 240)
                + "\"; print(f\"http://127.0.0.1:{b[\\\"port\\\"]}/api\")'"
            )
            payload = {
                "workspacePaths": [str(ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": broken_cmd}},
            }
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
                     patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                     patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    csh.main()
                resp = json.loads(mock_out.getvalue().strip())
                self.assertEqual(resp.get("decision"), "allow")
                self.assertNotIn("reason", resp)
                self.assertNotIn("inline_exec", json.dumps(resp.get("overwrite") or {}))
                self.assertIn("SyntaxError", mock_err.getvalue())

    def test_command_safety_hook_rewrite_and_crosstalk_omit_wire_reason(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                # 1. PAGER=cat / CPython rewrite
                payload = {
                    "workspacePaths": [str(ws)],
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                }
                with patch("harness.hooks.command_safety_hook.sys.platform", "linux"), \
                     patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                     patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    csh.main()
                resp = json.loads(mock_out.getvalue().strip())
                self.assertEqual(resp.get("decision"), "allow")
                self.assertNotIn("reason", resp)
                self.assertIn("PAGER=cat", resp.get("overwrite", {}).get("CommandLine", ""))
                self.assertIn("PAGER=cat", mock_err.getvalue())

                # 2. Crosstalk advisory stays off wire, still logged to stderr and enqueued
                xt_payload = {
                    "conversationId": "rc2-xt-test",
                    "workspacePaths": [str(ws)],
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "echo ConversationService/DeleteConversation"},
                    },
                }
                with patch("sys.stdin", io.StringIO(json.dumps(xt_payload))), \
                     patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
                     patch("sys.stderr", new_callable=io.StringIO) as mock_err:
                    csh.main()
                xt_resp = json.loads(mock_out.getvalue().strip())
                self.assertIn(xt_resp.get("decision"), ("allow", "auto_approve"))
                self.assertNotIn("reason", xt_resp)
                self.assertIn("CROSSTALK ADVISORY", mock_err.getvalue())
                advisories = drain_pending_advisories("rc2-xt-test", state_dir=state_dir)
                self.assertTrue(any("DeleteConversation" in a for a in advisories))

    def test_single_quoted_multiline_python_scripts_promote_without_syntax_error(self) -> None:
        cases = (
            ("escaped_single_quote", "python3 -c 'print('\\''hi'\\'');\nprint(2)\n'"),
            ("triple_double_quote", "python3 -c 's = \"\"\"\nhello\nworld\n\"\"\"\nprint(s)'"),
            ("pep701_fstring", "python3 -c 'd = {\"k\": \"v\"}\nprint(f\"{d[\"k\"]}\")'"),
            ("raw_regex", "python3 -c 'import re\nprint(re.findall(r\"\\d+\", \"a1b2\"))\n'"),
            ("comment_with_apostrophe", "python3 -c '# don'\\''t break\nprint(1)\n'"),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws, state_dir = root / "ws", root / "state"
            ws.mkdir()
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                for label, cmd in cases:
                    with self.subTest(case=label):
                        dec, mod, hint = promote_inline_script_to_scratch(cmd, workspace_dir=ws)
                        self.assertEqual(dec, "allow", f"{label}: {hint}")
                        self.assertIsNotNone(mod, f"{label}: expected promotion, got hint={hint}")
                        self.assertNotIn("SyntaxError", hint or "")
                        promoted_path = Path(mod.split()[1])
                        self.assertTrue(promoted_path.is_file())


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import contextlib
from harness.hooks import wire_compat
from harness.hooks.anti_loop_hook import main as anti_loop_main
from harness.hooks.completion_fence_hook import main as completion_fence_main
from harness.hooks.fence_state import get_brain_dir, record_edit
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.role_pinning import resolve_cid_state_dir
from harness.hooks.wire_compat import (
    PRE_TOOL_WIRE_KEYS,
    STOP_WIRE_KEYS,
    drain_pending_advisories,
    emit_stderr_diagnostic,
    enqueue_pending_advisory,
    strip_wire_keys,
)
from harness.subagents import truth as truth_mod
from harness.subagents.routing import build_stage_transition_payload
from harness.telemetry.extractor import extract_session
from harness.telemetry.models import normalize_model
from harness.trajectory import ROLE_DEEP_EXECUTION, infer_model_context_window

class TestAppDataDirAndSystemMessageEmitted(unittest.TestCase):
    """ANTIGRAVITY_APP_DATA_DIR resolution and systemMessage wire schema."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_app_data_dir_and_system_message_emitted(self) -> None:
        custom_brain = self.state_dir / "custom_app_data" / "brain"
        cid = "44444444-4444-4444-4444-444444444444"
        (custom_brain / cid / ".agyis").mkdir(parents=True, exist_ok=True)

        with patch.dict(os.environ, {"ANTIGRAVITY_APP_DATA_DIR": str(custom_brain.parent)}):
            resolved_brain = get_brain_dir(cid)
            self.assertEqual(resolved_brain, custom_brain / cid)
            resolved_state = resolve_cid_state_dir(cid)
            self.assertEqual(resolved_state, custom_brain / cid / ".agyis")

        payload = {"tokens": 245_000, "role": "deep_execution"}
        res = evaluate_pre_invocation(payload, threshold=230_000)
        inject_steps = res.get("injectSteps", [])
        self.assertEqual(len(inject_steps), 1)
        self.assertIn("systemMessage", inject_steps[0])
        self.assertNotIn("ephemeralMessage", inject_steps[0])
        self.assertIsInstance(inject_steps[0]["systemMessage"], dict)
        self.assertIn("[AGYIS:CTX zone=red", inject_steps[0]["systemMessage"]["systemMessage"])



class TestLegacyPslTransitionPayloadDropped(unittest.TestCase):
    """Drops legacy psl_stage_transition_payload.json fallback in truth validation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True)
        self.app_dir = self.root / "app"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.state_dir = self.root / "state"
        for d in (self.brain_dir, self.db_dir, self.state_dir):
            d.mkdir(parents=True)

        self._env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "USERPROFILE": str(self.root),
                "AGYIS_APP_DATA_DIR": str(self.app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
                "AGYIS_BRAIN_DIR": str(self.brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(self.brain_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
                "AGYIS_RE_ACTIVE": "",
            },
            clear=True,
        )
        self._env.start()
        self.addCleanup(self._env.stop)


    def test_legacy_psl_stage_transition_payload_fallback_dropped(self) -> None:
        """harness.subagents.truth drops psl_stage_transition_payload.json fallback completely."""
        self.assertFalse(hasattr(truth_mod, "LEGACY_TRANSITION_PAYLOAD_FILENAME"))
        plan_file = self.ws / "plan.md"
        plan_file.write_text("# Plan\n", encoding="utf-8")
        payload = build_stage_transition_payload(
            task_id="W0-TRUTH",
            phase="Wave 0",
            stage="BUILD",
            status="PASS",
            plan_path=str(plan_file),
            exit_code=0,
            total_tests=5,
            passed_tests=5,
            failed_tests=0,
        )
        (self.ws / "psl_stage_transition_payload.json").write_text(json.dumps(payload), encoding="utf-8")
        ok_legacy, errs_legacy = truth_mod.validate_transition_payload_truth(self.ws, allow_synthetic=True)
        self.assertFalse(ok_legacy)
        self.assertTrue(any("agyis_stage_transition_payload.json" in e for e in errs_legacy))

        (self.ws / "agyis_stage_transition_payload.json").write_text(json.dumps(payload), encoding="utf-8")
        ok_canon, errs_canon = truth_mod.validate_transition_payload_truth(self.ws, allow_synthetic=True)
        self.assertTrue(ok_canon, errs_canon)



class TestStrictWireKeysAndPendingAdvisoryDrain(unittest.TestCase):
    """Strict PreToolUse/Stop wire keys and pending advisory drain."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_strict_wire_keys_and_pending_advisory_drain(self) -> None:
        sdir = self.root / "wire_state"
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf), patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(sdir)}, clear=False):
            with patch("sys.stdin", io.StringIO(json.dumps({
                "conversationId": "wire-conv",
                "role": "deep_execution",
                "step_count": 82,
                "toolCall": {"name": "grep_search", "args": {"Query": "foo"}},
            }))), patch("sys.stdout", new_callable=io.StringIO) as out_loop:
                anti_loop_main()
            parsed_loop = json.loads(out_loop.getvalue().strip())
            self.assertTrue(set(parsed_loop).issubset(PRE_TOOL_WIRE_KEYS))
            self.assertNotIn("advisory", parsed_loop)

            record_edit("src/app.py", conv_id="wire-stop", state_dir=sdir)
            for _ in range(3):
                with patch("sys.stdin", io.StringIO(json.dumps({"conversationId": "wire-stop", "stateDir": str(sdir)}))), \
                     patch("sys.stdout", new_callable=io.StringIO) as out_stop:
                    completion_fence_main()
                parsed_stop = json.loads(out_stop.getvalue().strip())
                self.assertTrue(set(parsed_stop).issubset(STOP_WIRE_KEYS))
                self.assertNotIn("warning", parsed_stop)

            pre_res = evaluate_pre_invocation({"conversationId": "wire-stop", "stepIdx": 5}, workspace_dir=self.root)
            steps = [s.get("systemMessage", {}).get("systemMessage", "") for s in pre_res.get("injectSteps", [])]
            self.assertTrue(any("Anti-deadlock valve tripped" in m for m in steps))
            self.assertEqual(drain_pending_advisories("wire-stop", state_dir=sdir), [])



class TestPendingAdvisoryUserMarkdownDrain(unittest.TestCase):
    """Pending advisory user_markdown drain and plain string compatibility."""

    def test_pending_advisory_user_markdown_drain_and_plain_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            cid = "cid-adv-1"
            wire_compat.enqueue_pending_advisory(
                cid,
                "[AGYIS CROSSTALK] Model note",
                user_markdown="> **Banner**",
                state_dir=state_dir,
            )
            steps = wire_compat.drain_pending_advisory_steps(cid, state_dir=state_dir)
            self.assertEqual(len(steps), 1)
            self.assertEqual(steps[0]["systemMessage"]["systemMessage"], "[AGYIS CROSSTALK] Model note")
            self.assertEqual(steps[0]["systemMessage"]["metadata"]["user_markdown"], "> **Banner**")
            self.assertEqual(wire_compat.drain_pending_advisory_steps(cid, state_dir=state_dir), [])

            wire_compat.enqueue_pending_advisory(cid, "Plain msg", user_markdown="> Plain md", state_dir=state_dir)
            plain_list = wire_compat.drain_pending_advisories(cid, state_dir=state_dir)
            self.assertEqual(plain_list, ["Plain msg"])



class TestWireCompatAndV2352Models(unittest.TestCase):
    """Verifies bounded pending_advisories queue, PreInvocation drain, and 2.35.2 model taxonomy."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True)


    def tearDown(self) -> None:
        self._tmp.cleanup()


    def test_wire_compat_queue_bounds_drain_and_strip(self) -> None:
        cid = "wire-compat-cid-1"
        with patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}, clear=True):
            for i in range(10):
                enqueue_pending_advisory(cid, f"advisory-{i}", max_items=8)
            enqueue_pending_advisory(cid, "advisory-5", max_items=8)  # dedup moves to tail

            res1 = evaluate_pre_invocation({"conversationId": cid, "step_count": 1, "role": ROLE_DEEP_EXECUTION})
            msgs1 = [s["systemMessage"]["systemMessage"] for s in res1.get("injectSteps", [])]
            self.assertEqual(len(msgs1), 8)
            self.assertEqual(msgs1[0], "advisory-2")
            self.assertEqual(msgs1[-1], "advisory-5")

            # One-shot drain: second invocation gets none
            self.assertEqual(drain_pending_advisories(cid), [])
            res2 = evaluate_pre_invocation({"conversationId": cid, "step_count": 2, "role": ROLE_DEEP_EXECUTION})
            self.assertEqual(res2, {"injectSteps": []})

        err_buf = io.StringIO()
        with patch("sys.stderr", err_buf):
            emit_stderr_diagnostic("diagnostic trace line")
        self.assertEqual(err_buf.getvalue(), "diagnostic trace line\n")

        self.assertEqual(
            strip_wire_keys({"decision": "allow", "reason": "ok", "advisory": "drop", "warning": "drop", "direct_edits_count": 3}),
            {"decision": "allow", "reason": "ok"},
        )
        self.assertEqual(
            strip_wire_keys({"decision": "deny", "reason": "blocked", "warning": "drop"}, allowed_keys=STOP_WIRE_KEYS),
            {"decision": "deny", "reason": "blocked"},
        )
        self.assertIn("permissionOverrides", PRE_TOOL_WIRE_KEYS)


    def test_v2352_model_windows_efforts_and_extractor(self) -> None:
        self.assertEqual(infer_model_context_window("claude-opus-5-5"), 840_000)
        self.assertEqual(infer_model_context_window("Claude Opus 5.5"), 840_000)
        self.assertEqual(infer_model_context_window("claude-5-5-opus"), 840_000)
        self.assertEqual(infer_model_context_window("claude-5.5-opus"), 840_000)
        self.assertEqual(infer_model_context_window("gemini-4-carbon"), 512_000)
        self.assertEqual(infer_model_context_window("Gemini 4 Carbon"), 512_000)
        self.assertEqual(infer_model_context_window("gemini-pro-orchestrator"), 512_000)
        self.assertEqual(infer_model_context_window("gemini-pro-orchestrator-neon"), 512_000)
        self.assertEqual(infer_model_context_window("gemini-pro-coordinator"), 512_000)
        self.assertEqual(infer_model_context_window("Orchestrator (Carbon)"), 512_000)

        m_carbon = normalize_model("gemini-4-carbon (Max)")
        self.assertEqual((m_carbon.family, m_carbon.canonical_model, m_carbon.reasoning_effort, m_carbon.context_window_tokens),
                         ("gemini-4", "gemini-4-carbon", "max", 512_000))

        m_opus = normalize_model("claude-opus-5-5-max")
        self.assertEqual((m_opus.family, m_opus.canonical_model, m_opus.reasoning_effort, m_opus.context_window_tokens),
                         ("claude-5.5", "claude-opus-5-5", "max", 840_000))

        for raw, expected_can in (
            ("gemini-pro-orchestrator-neon", "gemini-pro-orchestrator-neon"),
            ("gemini-pro-orchestrator-argon", "gemini-pro-orchestrator-argon"),
            ("gemini-pro-orchestrator-g1-pro", "gemini-pro-orchestrator-g1-pro"),
            ("Orchestrator (Carbon)", "gemini-pro-orchestrator"),
            ("gemini-pro-coordinator", "gemini-pro-coordinator"),
        ):
            info = normalize_model(raw)
            self.assertEqual(info.canonical_model, expected_can)
            self.assertEqual(info.context_window_tokens, 512_000)

        # Transcript extractor recognizes gemini-4-carbon & gemini-pro-orchestrator-*
        sdir = self.root / "brain" / "sess-2352" / ".system_generated" / "logs"
        sdir.mkdir(parents=True)
        tfile = sdir / "transcript_full.jsonl"
        tfile.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Using gemini-4-carbon to build"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "ok"}) + "\n",
            encoding="utf-8",
        )
        extracted = extract_session(tfile)
        self.assertIsNotNone(extracted)
        assert extracted is not None
        s_row, _, _, _ = extracted
        self.assertEqual(s_row["model"], "gemini-4-carbon")
        self.assertEqual(s_row["max_context_tokens"], 512_000)

    def test_legacy_wire_aliases_remain_functional_and_track_bounded_hits(self) -> None:
        reset_legacy_wire_alias_hits()
        self.assertEqual(get_legacy_wire_alias_hits(), {})

        # Active Surface 4B and canonical PascalCase events are NOT legacy
        for active_ev in ("pre_tool_execution", "post_tool_execution", "pretooluse", "posttooluse", "stop"):
            self.assertNotIn(active_ev, LEGACY_WIRE_EVENT_ALIASES)

        # Deprecated kebab/snake event aliases and tool aliases remain mapped in v2.3.x
        self.assertIn("pre-tool-use", LEGACY_WIRE_EVENT_ALIASES)
        self.assertIn("pre_tool_use", LEGACY_WIRE_EVENT_ALIASES)
        self.assertTrue(LEGACY_WIRE_EVENT_ALIASES.issubset(REMOTE_AGENT_EVENT_ALIASES.keys()))
        self.assertEqual(
            LEGACY_WIRE_TOOL_ALIASES,
            frozenset({"code_execution", "view_file", "write_to_file", "replace_file_content"}),
        )

        # Active events do not increment legacy hits
        self.assertEqual(extract_hook_event_name({"hookEventName": "PreToolUse"}), "pretooluse")
        self.assertEqual(extract_hook_event_name({"hook_event": "pre_tool_execution"}), "pre_tool_execution")
        self.assertEqual(get_legacy_wire_alias_hits(), {})

        # Legacy event and tool aliases still normalize identically while counting hits
        self.assertEqual(extract_hook_event_name({"hook_event": "pre-tool-use"}), "pre-tool-use")
        self.assertEqual(normalize_tool_name("code_execution"), "run_command")
        self.assertEqual(normalize_tool_name("view_file"), "read_file")
        hits = get_legacy_wire_alias_hits()
        self.assertEqual(hits.get("event:pre-tool-use"), 1)
        self.assertEqual(hits.get("tool:code_execution"), 1)
        self.assertEqual(hits.get("tool:view_file"), 1)

        reset_legacy_wire_alias_hits()
        self.assertEqual(get_legacy_wire_alias_hits(), {})


if __name__ == "__main__":
    unittest.main()
