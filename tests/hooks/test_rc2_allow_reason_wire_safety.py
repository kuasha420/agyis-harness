#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for P0-3: PreToolUse allow/auto_approve wire reason safety."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from harness.hooks import command_safety_hook as csh
from harness.hooks import composite_dispatch as cd
from harness.hooks.inline_script_guard import promote_inline_script_to_scratch
from harness.hooks.wire_compat import drain_pending_advisories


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
