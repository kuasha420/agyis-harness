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
    REMOTE_AGENT_TOOL_ALIASES,
    drain_pending_advisories,
    is_remote_agent_4b_payload,
    normalize_hook_payload,
    normalize_tool_name,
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


if __name__ == "__main__":
    unittest.main()
