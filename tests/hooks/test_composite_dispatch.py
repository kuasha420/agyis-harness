# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and integration tests for composite PreToolUse/PostToolUse hook dispatch."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from harness.hooks import composite_dispatch as cd
from harness.hooks import runner
from harness.runtime.hygiene_checks import check_hooks_health

REPO_ROOT = Path(__file__).resolve().parents[2]


def _fake_mod(fn) -> types.SimpleNamespace:
    return types.SimpleNamespace(main=fn)


class TestCompositeHookDispatch(unittest.TestCase):
    def test_hooks_json_consolidates_pre_and_post_tool_use(self) -> None:
        cfg = json.loads((REPO_ROOT / "harness" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cfg), 5)
        self.assertEqual(set(cfg.keys()), {
            "agyis-pre-tool-use",
            "agyis-post-tool-use",
            "agyis-stop-verification-fence",
            "agyis-compaction-advisory",
            "agyis-post-invocation",
        })
        pre_entries = [name for name, spec in cfg.items() if "PreToolUse" in spec]
        post_entries = [name for name, spec in cfg.items() if "PostToolUse" in spec]
        self.assertEqual(pre_entries, ["agyis-pre-tool-use"])
        self.assertEqual(post_entries, ["agyis-post-tool-use"])
        self.assertEqual(
            cfg["agyis-pre-tool-use"]["PreToolUse"][0]["hooks"][0]["command"],
            'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner pre-tool-use',
        )
        self.assertEqual(
            cfg["agyis-post-tool-use"]["PostToolUse"][0]["hooks"][0]["command"],
            'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner post-tool-use',
        )
        self.assertIn("Stop", cfg["agyis-stop-verification-fence"])
        self.assertIn("PreInvocation", cfg["agyis-compaction-advisory"])
        self.assertIn("SessionStart", cfg["agyis-compaction-advisory"])

    def test_doctor_health_check_expands_composite_members(self) -> None:
        res = check_hooks_health(REPO_ROOT / "harness" / "hooks" / "hooks.json")
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["failures"], [])
        checked = set(res["checked_hooks"])
        for name in (
            "pre-tool-use",
            "post-tool-use",
            "command-safety",
            "anti-drift",
            "subagent-router",
            "anti-loop",
            "verification-fence",
            "token-proximity",
            "compactor",
            "edit-guard",
            "post-verification-fence",
            "pre-invocation",
        ):
            self.assertIn(name, checked)

    def test_runner_resolves_composite_and_preserves_legacy_aliases(self) -> None:
        for slug in ("pre-tool-use", "pre_tool_use", "pretooluse", "post-tool-use", "post_tool_use", "posttooluse"):
            self.assertEqual(runner.resolve_hook_module(slug), "harness.hooks.composite_dispatch")
        self.assertFalse(runner.is_post_tool_use_context("pre-tool-use", json.dumps({"toolCall": {"name": "run_command"}, "result": "x"})))
        self.assertTrue(runner.is_post_tool_use_context("post-tool-use", json.dumps({"toolCall": {"name": "run_command"}})))
        for legacy, mod_path in (
            ("anti-drift", "harness.hooks.anti_drift_hook"),
            ("anti-loop", "harness.hooks.anti_loop_hook"),
            ("command-safety", "harness.hooks.command_safety_hook"),
            ("compactor", "harness.hooks.output_compactor_hook"),
            ("edit-guard", "harness.hooks.edit_guard"),
            ("subagent-router", "harness.hooks.subagent_router_hook"),
            ("verification-fence", "harness.hooks.completion_fence_hook"),
            ("post-verification-fence", "harness.hooks.completion_fence_hook"),
            ("token-proximity", "harness.hooks.token_proximity_guard"),
            ("pre-invocation", "harness.hooks.pre_invocation_hook"),
        ):
            self.assertEqual(runner.resolve_hook_module(legacy), mod_path)
        self.assertTrue(runner.is_post_tool_use_context("edit-guard", "{}"))

    def test_pre_tool_use_honors_matchers(self) -> None:
        called: list[str] = []

        def fake_import(mod_name: str):
            def _main() -> None:
                called.append(mod_name)
                print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        payload = json.dumps({"toolCall": {"name": "read_resource", "args": {}}})
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import):
            res = cd.run_pre_tool_use(payload)

        self.assertEqual(res, {"decision": "allow"})
        self.assertEqual(called, ["harness.hooks.anti_loop_hook", "harness.hooks.token_proximity_guard"])

        for swarm_tool in ("read_board", "swarm_wait"):
            with self.subTest(swarm_tool=swarm_tool):
                called.clear()
                swarm_payload = json.dumps({"toolCall": {"name": swarm_tool, "args": {"since": 1}}})
                with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import):
                    swarm_res = cd.run_pre_tool_use(swarm_payload)
                self.assertEqual(swarm_res, {"decision": "allow"})
                self.assertEqual(called, ["harness.hooks.anti_loop_hook", "harness.hooks.token_proximity_guard"])

    def test_pre_tool_use_chains_overwrite_dedups_reasons_and_isolates_errors(self) -> None:
        seen_cmds: list[str] = []

        def fake_import(mod_name: str):
            def _main() -> None:
                data = json.loads(sys.stdin.read())
                cmd = (data.get("toolCall") or {}).get("args", {}).get("CommandLine", "")
                seen_cmds.append(f"{mod_name}:{cmd}")
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps({
                        "decision": "allow",
                        "overwrite": {"CommandLine": "PAGER=cat git status"},
                        "reason": "enforced PAGER=cat",
                        "permissionOverrides": ["command(git status)"],
                    }))
                elif mod_name == "harness.hooks.anti_drift_hook":
                    raise RuntimeError("boom")
                elif mod_name == "harness.hooks.anti_loop_hook":
                    print(json.dumps({
                        "decision": "allow",
                        "reason": "enforced PAGER=cat",
                        "permissionOverrides": ["command(git status)", "command(echo ok)"],
                    }))
                elif mod_name == "harness.hooks.completion_fence_hook":
                    print(json.dumps({"decision": "allow", "reason": "fence ok"}))
                else:
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})
        err_buf = io.StringIO()
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import), \
             patch.object(sys, "stderr", err_buf):
            res = cd.run_pre_tool_use(payload)

        self.assertEqual(res["decision"], "allow")
        self.assertEqual(res["overwrite"], {"CommandLine": "PAGER=cat git status"})
        self.assertNotIn("reason", res)
        self.assertEqual(res["permissionOverrides"], ["command(git status)", "command(echo ok)"])
        self.assertIn("harness.hooks.anti_loop_hook:PAGER=cat git status", seen_cmds)
        self.assertIn("harness.hooks.completion_fence_hook:PAGER=cat git status", seen_cmds)
        self.assertIn("anti-drift", err_buf.getvalue())

    def test_pre_tool_use_deny_short_circuits_and_strict_passthrough(self) -> None:
        called: list[str] = []

        def fake_deny(mod_name: str):
            def _main() -> None:
                called.append(mod_name)
                if mod_name == "harness.hooks.anti_drift_hook":
                    print(json.dumps({"decision": "deny", "reason": "plan lock"}))
                else:
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_deny):
            res = cd.run_pre_tool_use(payload)
        self.assertEqual(res, {"decision": "deny", "reason": "plan lock"})
        self.assertEqual(called, ["harness.hooks.command_safety_hook", "harness.hooks.anti_drift_hook"])

        def fake_passthrough(mod_name: str):
            def _main() -> None:
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps({"overwrite": {"CommandLine": "PAGER=cat git diff"}}))
                else:
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_passthrough):
            res_pt = cd.run_pre_tool_use(payload)
        self.assertNotIn("decision", res_pt)
        self.assertEqual(res_pt["overwrite"], {"CommandLine": "PAGER=cat git diff"})

        # Earlier explicit decision prevents later overwrite-without-decision from dropping decision
        def fake_explicit_then_overwrite(mod_name: str):
            def _main() -> None:
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps({"decision": "allow", "overwrite": {"CommandLine": "PAGER=cat git diff"}}))
                elif mod_name == "harness.hooks.anti_drift_hook":
                    print(json.dumps({"overwrite": {"CommandLine": "PAGER=cat git diff --stat"}}))
                else:
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_explicit_then_overwrite):
            res_exp = cd.run_pre_tool_use(payload)
        self.assertEqual(res_exp.get("decision"), "allow")
        self.assertEqual(res_exp["overwrite"], {"CommandLine": "PAGER=cat git diff --stat"})

        with self.subTest("benign_rewrite_reason_suppressed_on_shell_guard_deny"):
            def fake_rewrite_then_deny(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({
                            "decision": "allow",
                            "overwrite": {"CommandLine": 'export PATH="/opt/py312/bin:$PATH"; python3 -V'},
                            "reason": "[AGYIS COMMAND SAFETY] injected hermetic CPython >= 3.12 for PEP 701 f-string safety",
                        }))
                    elif mod_name == "harness.hooks.anti_drift_hook":
                        print(json.dumps({
                            "decision": "deny",
                            "reason": "[AGYIS SHELL GUARD] Agent role 'researcher' is restricted",
                        }))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_rewrite_then_deny):
                res_den = cd.run_pre_tool_use(payload)
            self.assertEqual(
                res_den,
                {"decision": "deny", "reason": "[AGYIS SHELL GUARD] Agent role 'researcher' is restricted"},
            )

        with self.subTest("passthrough_rewrite_reason_suppressed_on_anti_loop_deny"):
            def fake_passthrough_then_loop_deny(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({
                            "overwrite": {"CommandLine": "PAGER=cat git diff"},
                            "reason": "[AGYIS COMMAND SAFETY] enforced PAGER=cat",
                        }))
                    elif mod_name == "harness.hooks.anti_loop_hook":
                        print(json.dumps({
                            "decision": "deny",
                            "reason": "[AGYIS ANTI-LOOP] Intercepted 4 identical consecutive executions",
                        }))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_passthrough_then_loop_deny):
                res_loop = cd.run_pre_tool_use(payload)
            self.assertEqual(
                res_loop,
                {"decision": "deny", "reason": "[AGYIS ANTI-LOOP] Intercepted 4 identical consecutive executions"},
            )

        with self.subTest("deny_without_reason_omits_benign_allow_reason"):
            def fake_allow_note_then_bare_deny(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({"decision": "allow", "reason": "[AGYIS COMMAND SAFETY] benign rewrite"}))
                    elif mod_name == "harness.hooks.anti_drift_hook":
                        print(json.dumps({"decision": "deny"}))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_allow_note_then_bare_deny):
                res_bare = cd.run_pre_tool_use(payload)
            self.assertEqual(res_bare, {"decision": "deny"})

        with self.subTest("multiple_blocking_reasons_preserved_without_allow_noise"):
            def fake_ask_then_deny(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({"decision": "allow", "reason": "[AGYIS COMMAND SAFETY] benign"}))
                    elif mod_name == "harness.hooks.anti_drift_hook":
                        print(json.dumps({"decision": "ask", "reason": "[AGYIS ASK] confirm"}))
                    elif mod_name == "harness.hooks.anti_loop_hook":
                        print(json.dumps({"decision": "deny", "reason": "[AGYIS ANTI-LOOP] blocked"}))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_ask_then_deny):
                res_multi = cd.run_pre_tool_use(payload)
            self.assertEqual(
                res_multi,
                {"decision": "deny", "reason": "[AGYIS ASK] confirm; [AGYIS ANTI-LOOP] blocked"},
            )

        with self.subTest("passthrough_rewrite_only_strips_benign_reason"):
            def fake_passthrough_with_reason(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({
                            "overwrite": {"CommandLine": "PAGER=cat git diff"},
                            "reason": "[AGYIS COMMAND SAFETY] enforced PAGER=cat",
                        }))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_passthrough_with_reason):
                res_pt_reason = cd.run_pre_tool_use(payload)
            self.assertNotIn("decision", res_pt_reason)
            self.assertNotIn("reason", res_pt_reason)

    def test_pre_tool_use_syncs_stripped_keys_and_hygiene_handles_composite_import_error(self) -> None:
        seen_downstream_args: list[dict] = []

        def fake_strip(mod_name: str):
            def _main() -> None:
                data = json.loads(sys.stdin.read())
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps({"decision": "allow", "overwrite": {"CommandLine": 'cd "/tmp" && ls'}}))
                else:
                    seen_downstream_args.append(dict((data.get("toolCall") or {}).get("args") or {}))
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        payload = json.dumps({
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "ls", "Cwd": "/tmp", "command": "ls", "extra": "drop-me"},
            }
        })
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_strip):
            res = cd.run_pre_tool_use(payload)
        self.assertEqual(res["overwrite"], {"CommandLine": 'cd "/tmp" && ls'})
        self.assertTrue(seen_downstream_args)
        for args_seen in seen_downstream_args:
            self.assertEqual(args_seen, {"CommandLine": 'cd "/tmp" && ls'})

        # Broken composite_dispatch import records failure instead of raising out of check_hooks_health
        with tempfile.TemporaryDirectory() as tmp:
            hooks_file = Path(tmp) / "hooks.json"
            hooks_file.write_text(
                json.dumps({
                    "agyis-pre-tool-use": {
                        "PreToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": "python3 -m harness.hooks.runner pre-tool-use"}]}]
                    }
                }),
                encoding="utf-8",
            )
            with patch("harness.hooks.composite_dispatch.expand_hook_members", side_effect=ImportError("broken composite")):
                health = check_hooks_health(hooks_file)
            self.assertEqual(health["status"], "WARNING")
            self.assertTrue(any("broken composite" in f for f in health["failures"]))

    def test_post_tool_use_merges_overwrite_preserves_original_payload_and_errors(self) -> None:
        seen_post_output: list[str] = []

        def fake_import(mod_name: str):
            def _main() -> None:
                data = json.loads(sys.stdin.read())
                if mod_name == "harness.hooks.output_compactor_hook":
                    print(json.dumps({"overwriteResult": "COMPACTED"}))
                else:
                    seen_post_output.append(str(data.get("toolOutput", "")))
                    raise ValueError("fence failure")
            return _fake_mod(_main)

        payload = json.dumps({
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}},
            "toolOutput": "ORIGINAL_FULL_OUTPUT",
        })
        err_buf = io.StringIO()
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import), \
             patch.object(sys, "stderr", err_buf):
            res = cd.run_post_tool_use(payload)

        self.assertEqual(res, {"overwriteResult": "COMPACTED"})
        self.assertEqual(seen_post_output, ["ORIGINAL_FULL_OUTPUT"])
        self.assertIn("post-verification-fence", err_buf.getvalue())

        # Invalid JSON fails open to {}
        self.assertEqual(cd.run_post_tool_use("{bad"), {})
        self.assertEqual(cd.run_pre_tool_use("{bad"), {"decision": "allow"})

    def test_subprocess_smoke_pre_and_post_tool_use(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["AGYIS_HARNESS_STATE_DIR"] = tmp
            pre_payload = json.dumps({
                "conversationId": "comp-smoke",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
                "workspacePaths": [tmp],
            })
            proc_pre = subprocess.run(
                [sys.executable, "-m", "harness.hooks.runner", "pre-tool-use"],
                input=pre_payload,
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
                env=env,
                timeout=5,
            )
            self.assertEqual(proc_pre.returncode, 0, proc_pre.stderr)
            pre_res = json.loads(proc_pre.stdout.strip())
            self.assertEqual(pre_res.get("decision"), "allow")
            expected_pager = "$env:PAGER='cat'" if sys.platform == "win32" else "PAGER=cat"
            self.assertIn(expected_pager, pre_res.get("overwrite", {}).get("CommandLine", ""))

            post_payload = json.dumps({
                "conversationId": "comp-smoke",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok"}},
                "toolOutput": "x" * 5000,
                "exitCode": 0,
            })
            proc_post = subprocess.run(
                [sys.executable, "-m", "harness.hooks.runner", "post-tool-use"],
                input=post_payload,
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
                env=env,
                timeout=5,
            )
            self.assertEqual(proc_post.returncode, 0, proc_post.stderr)
            post_res = json.loads(proc_post.stdout.strip())
            self.assertIn("overwriteResult", post_res)
            self.assertLess(len(post_res["overwriteResult"]), 5000)

            err_payload = json.dumps({
                "conversationId": "comp-smoke",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}},
                "toolOutput": "FAILURE\n" + "e" * 5000,
                "exitCode": 1,
            })
            proc_err = subprocess.run(
                [sys.executable, "-m", "harness.hooks.runner", "post-tool-use"],
                input=err_payload,
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
                env=env,
                timeout=5,
            )
            self.assertEqual(proc_err.returncode, 0, proc_err.stderr)
            self.assertEqual(json.loads(proc_err.stdout.strip()), {})

    def test_post_tool_use_mcp_routes_through_compactor_and_keeps_fence(self) -> None:
        raw_envelope = json.dumps({
            "evidence_id": "ev_0123456789abcdef",
            "analysis_profile": {"name": "default"},
            "provider": {"name": "ghidra"},
            "predicate_type": "rea.xrefs",
            "authority": "ghidra",
            "confidence": "observed",
            "environment": {"os": "linux"},
            "limitations": [
                "Default-space addresses use lowercase 0x-prefixed hexadecimal",
                "This session uses Ghidra 11.3",
                "Decompiler fell back to partial recovery for block 2",
            ],
            "raw_result": {"noise": "x" * 2000},
            "normalized_result": {
                "address": "0x140042a10",
                "direction": "incoming",
                "references": [{"from": "0x140050000", "to": "0x140042a10", "kind": "UNCONDITIONAL_CALL"}],
            },
        })
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": tmp}):
                for tool_name, extra in (
                    ("call_mcp_tool", {"ServerName": "rea", "ToolName": "xrefs"}),
                    ("mcp_rea_xrefs", {"address": "0x140042a10"}),
                ):
                    payload = json.dumps({
                        "conversationId": f"mcp-cd-{tool_name}",
                        "stepIdx": 1,
                        "toolCall": {"name": tool_name, "args": extra},
                        "output": raw_envelope,
                        "exitCode": 0,
                    })
                    res = cd.run_post_tool_use(payload)
                    self.assertIn("overwriteResult", res, tool_name)
                    self.assertLess(len(res["overwriteResult"]), len(raw_envelope), tool_name)
                    self.assertIn("Decompiler fell back to partial recovery", res["overwriteResult"], tool_name)

        # Verify both compactor and post-verification-fence match call_mcp_tool and mcp_rea_xrefs
        matched_call = [name for name, _, pat in cd.POST_TOOL_HOOK_SPECS if pat.fullmatch("call_mcp_tool")]
        matched_direct = [name for name, _, pat in cd.POST_TOOL_HOOK_SPECS if pat.fullmatch("mcp_rea_xrefs")]
        self.assertEqual(matched_call, ["compactor", "post-verification-fence"])
        self.assertEqual(matched_direct, ["compactor", "post-verification-fence"])

    def test_pre_tool_use_auto_approve_rank_precedence_and_passthrough(self) -> None:
        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}})

        # 1. auto_approve survives downstream neutral allow and overwrite-without-decision
        def fake_auto_approve_survives(mod_name: str):
            def _main() -> None:
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps({"decision": "auto_approve", "reason": "read-only cmd"}))
                elif mod_name == "harness.hooks.anti_drift_hook":
                    print(json.dumps({"overwrite": {"CommandLine": "PAGER=cat git status"}}))
                else:
                    print(json.dumps({"decision": "allow"}))
            return _fake_mod(_main)

        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_auto_approve_survives):
            res = cd.run_pre_tool_use(payload)
        self.assertEqual(res.get("decision"), "auto_approve")
        self.assertEqual(res.get("overwrite"), {"CommandLine": "PAGER=cat git status"})
        self.assertNotIn("reason", res)

        # 2. auto_approve yields to ask, force_ask, deny_unless_prior_grant, deny and suppresses benign rewrite reasons
        for higher in ("ask", "force_ask", "deny_unless_prior_grant", "deny"):
            def _mk_fake(high_dec: str):
                def _fake_import(mod_name: str):
                    def _main() -> None:
                        if mod_name == "harness.hooks.command_safety_hook":
                            print(json.dumps({
                                "decision": "auto_approve",
                                "overwrite": {"CommandLine": "PAGER=cat git status"},
                                "reason": "[AGYIS COMMAND SAFETY] injected hermetic CPython >= 3.12",
                            }))
                        elif mod_name == "harness.hooks.anti_drift_hook":
                            print(json.dumps({"decision": high_dec, "reason": f"escalated:{high_dec}"}))
                        elif mod_name == "harness.hooks.completion_fence_hook":
                            print(json.dumps({"decision": "allow", "reason": "benign fence note"}))
                        else:
                            print(json.dumps({"decision": "allow"}))
                    return _fake_mod(_main)
                return _fake_import

            with self.subTest(blocking_decision=higher):
                with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=_mk_fake(higher)):
                    res_high = cd.run_pre_tool_use(payload)
                self.assertEqual(res_high.get("decision"), higher)
                self.assertEqual(res_high.get("reason"), f"escalated:{higher}")

        with self.subTest("blocking_ask_without_reason_omits_benign_note"):
            def _fake_bare_ask(mod_name: str):
                def _main() -> None:
                    if mod_name == "harness.hooks.command_safety_hook":
                        print(json.dumps({"decision": "allow", "reason": "[AGYIS COMMAND SAFETY] benign"}))
                    elif mod_name == "harness.hooks.anti_drift_hook":
                        print(json.dumps({"decision": "ask"}))
                    else:
                        print(json.dumps({"decision": "allow"}))
                return _fake_mod(_main)

            with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=_fake_bare_ask):
                res_bare_ask = cd.run_pre_tool_use(payload)
            self.assertEqual(res_bare_ask.get("decision"), "ask")
            self.assertNotIn("reason", res_bare_ask)

    def test_v22_matchers_include_subagent_router_edit_guard_and_extended_compactor(self) -> None:
        pre_specs = {name: pat for name, _, pat in cd.PRE_TOOL_HOOK_SPECS}
        post_specs = {name: pat for name, _, pat in cd.POST_TOOL_HOOK_SPECS}

        self.assertIn("subagent-router", pre_specs)
        for tool in ("invoke_subagent", "send_message", "swarm"):
            self.assertIsNotNone(pre_specs["subagent-router"].fullmatch(tool), tool)
        self.assertIsNone(pre_specs["subagent-router"].fullmatch("read_file"))

        self.assertIn("edit-guard", post_specs)
        for tool in ("edit_file", "write_file", "replace_file_content", "write_to_file"):
            self.assertIsNotNone(post_specs["edit-guard"].fullmatch(tool), tool)
        self.assertIsNone(post_specs["edit-guard"].fullmatch("read_file"))

        for tool in (
            "run_command",
            "read_file",
            "grep_search",
            "find_by_name",
            "list_dir",
            "read_board",
            "search_web",
            "mcp_cua-driver_get_window_state",
            "mcp_chrome-devtools_list_pages",
            "mcp_google_workspace_gmail_search",
        ):
            self.assertIsNotNone(post_specs["compactor"].fullmatch(tool), tool)

    def test_composite_end_to_end_subagent_router_and_edit_guard(self) -> None:
        from harness.hooks.wire_compat import drain_pending_advisories

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "state"
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(sdir)}, clear=False):
                # 1. PreToolUse invoke_subagent routes auditor -> Neon High via composite_dispatch
                inv_payload = json.dumps({
                    "conversationId": "comp-e2e-route",
                    "workspacePaths": [str(root)],
                    "toolCall": {
                        "name": "invoke_subagent",
                        "args": {"TypeName": "self", "Prompt": "[AGYIS-ROLE: auditor] Check invariants"},
                    },
                })
                inv_res = cd.run_pre_tool_use(inv_payload)
                self.assertEqual(inv_res.get("overwrite"), {"Model": "Gemini Neon (High)"})

                # 2. PostToolUse edit_file valid syntax -> 0-token {}
                good_py = root / "good.py"
                good_py.write_text("x = 1 + 2\n", encoding="utf-8")
                ok_post = json.dumps({
                    "conversationId": "comp-e2e-edit",
                    "workspacePaths": [str(root)],
                    "toolCall": {"name": "edit_file", "args": {"Path": str(good_py)}},
                    "result": "Made 1 replacement.",
                    "error": "",
                })
                self.assertEqual(cd.run_post_tool_use(ok_post), {})

                # 3. PostToolUse edit_file mismatch error -> {} + queued [AGYIS:EDIT_HINT ...]
                miss_post = json.dumps({
                    "conversationId": "comp-e2e-edit",
                    "workspacePaths": [str(root)],
                    "toolCall": {"name": "edit_file", "args": {"Path": str(good_py), "Target": "x = 1 + 3"}},
                    "error": "Target not found",
                })
                self.assertEqual(cd.run_post_tool_use(miss_post), {})
                advs = drain_pending_advisories("comp-e2e-edit", state_dir=sdir)
                self.assertEqual(len(advs), 1)
                self.assertIn("[AGYIS:EDIT_HINT ", advs[0])

    def test_composite_end_to_end_swarm_routing_and_mcp_readonly_antiloop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdir = root / "state"
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(sdir)}, clear=False):
                # 1. swarm{action:"add"} routes worker/monitor -> Helium (Medium), auditor/verifier -> Neon (High)
                for cid_suffix, args, expected_model in (
                    ("worker", {"action": "add", "name": "s2-worker", "brief": "Implement change"}, "Gemini Helium (Medium)"),
                    ("monitor", {"action": "add", "name": "monitor", "brief": "Watch swarm"}, "Gemini Helium (Medium)"),
                    ("auditor", {"action": "add", "name": "s2-auditor", "brief": "Audit Track A"}, "Gemini Neon (High)"),
                    ("role", {"action": "add", "name": "s2-task", "brief": "[AGYIS-ROLE: verifier] Verify"}, "Gemini Neon (High)"),
                ):
                    with self.subTest(swarm_case=cid_suffix):
                        payload = json.dumps({
                            "conversationId": f"comp-swarm-{cid_suffix}",
                            "workspacePaths": [str(root)],
                            "toolCall": {"name": "swarm", "args": args},
                        })
                        res = cd.run_pre_tool_use(payload)
                        self.assertEqual(res.get("overwrite"), {"model": expected_model})
                        self.assertNotIn("Model", res.get("overwrite", {}))

                # 2. Explicit model and non-add swarm actions pass through unmodified
                for cid_suffix, args in (
                    ("explicit", {"action": "add", "name": "s2-worker", "model": "Gemini 4 Carbon", "brief": "Pinned"}),
                    ("status", {"action": "status"}),
                    ("switch", {"action": "model", "name": "s2-worker"}),
                ):
                    with self.subTest(swarm_passthrough=cid_suffix):
                        payload = json.dumps({
                            "conversationId": f"comp-swarm-pt-{cid_suffix}",
                            "workspacePaths": [str(root)],
                            "toolCall": {"name": "swarm", "args": args},
                        })
                        res = cd.run_pre_tool_use(payload)
                        self.assertEqual(res.get("decision"), "allow")
                        self.assertNotIn("overwrite", res)

                # 3. Invalid swarm worker name still short-circuits with command-safety deny
                bad_payload = json.dumps({
                    "conversationId": "comp-swarm-bad",
                    "workspacePaths": [str(root)],
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "bad worker name", "brief": "x"}},
                })
                bad_res = cd.run_pre_tool_use(bad_payload)
                self.assertEqual(bad_res.get("decision"), "deny")
                self.assertNotIn("overwrite", bad_res)

                # 4. E2E call_mcp_tool read-only observation avoids false sliding-window deny at call 4..6,
                #    while 4th consecutive identical call is still denied
                for i in range(6):
                    ro_payload = json.dumps({
                        "conversationId": "comp-mcp-ro",
                        "workspacePaths": [str(root)],
                        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "agyis", "ToolName": "fleet_status", "Arguments": {}}},
                    })
                    self.assertEqual(cd.run_pre_tool_use(ro_payload).get("decision"), "allow", f"ro call {i+1}")
                    sep_payload = json.dumps({
                        "conversationId": "comp-mcp-ro",
                        "workspacePaths": [str(root)],
                        "toolCall": {"name": "run_command", "args": {"CommandLine": f"echo step-{i}"}},
                    })
                    self.assertEqual(cd.run_pre_tool_use(sep_payload).get("decision"), "allow")

                for _ in range(3):
                    p = json.dumps({
                        "conversationId": "comp-mcp-consec",
                        "workspacePaths": [str(root)],
                        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "agyis", "ToolName": "fleet_status", "Arguments": {}}},
                    })
                    self.assertEqual(cd.run_pre_tool_use(p).get("decision"), "allow")
                p4 = json.dumps({
                    "conversationId": "comp-mcp-consec",
                    "workspacePaths": [str(root)],
                    "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "agyis", "ToolName": "fleet_status", "Arguments": {}}},
                })
                self.assertEqual(cd.run_pre_tool_use(p4).get("decision"), "deny")


if __name__ == "__main__":
    unittest.main()
