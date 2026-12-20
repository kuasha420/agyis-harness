# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Antigravity v2.42 / agy 1.6.1 drift fixes (Wave 0.2)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

from harness.hooks import composite_dispatch as cd
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.role_pinning import classify_agent_role_details, has_parent_conversation
from harness.release.plugin_validate import run_agy_plugin_validate
from harness.release.release_bump import check_release_parity, format_release_check_report
from harness.runtime.doctor import DEFAULT_MATRIX, check_plugin_validation as _real_check_plugin_validation, run_doctor
from harness.runtime.doctor_report import print_cli_report
from harness.trajectory.health import MODEL_ID_PATTERN, infer_model_context_window
from harness.utils.context import is_child_from_root_conversation_id


def _fake_mod(fn) -> types.SimpleNamespace:
    return types.SimpleNamespace(main=fn)


def _fast_doctor_env():
    fake_ok_tool = {
        "name": "m",
        "binary": "m",
        "status": "OK",
        "path": "/bin/m",
        "version": "99.0.0",
        "min_version": "1.0.0",
        "is_shim": False,
        "shim_details": None,
        "is_collision": False,
        "collision_details": None,
        "spec": {},
    }
    return patch.multiple(
        "harness.runtime.doctor",
        check_architectural_fitness=MagicMock(return_value=None),
        check_cli_binary=MagicMock(return_value={"status": "OK", "collision": False}),
        check_database_port_conflicts=MagicMock(return_value={"status": "PASS"}),
        check_duplicate_agents=MagicMock(return_value={"status": "OK"}),
        check_duplicate_skills=MagicMock(return_value={"status": "OK"}),
        check_feature_flags=MagicMock(return_value={"status": "OK"}),
        check_hooks_health=MagicMock(return_value={"status": "OK"}),
        check_node_script_hygiene=MagicMock(return_value={"status": "OK"}),
        check_package_engines=MagicMock(return_value={"status": "SKIPPED"}),
        check_rea_tooling=MagicMock(return_value={"status": "optional_missing", "fast_path": True}),
        check_stale_psl_shims=MagicMock(return_value={"status": "OK"}),
        check_telemetry_daemon=MagicMock(return_value={"status": "OK"}),
        check_tool=MagicMock(return_value=fake_ok_tool),
    )


class TestGeminiHeliumContextRules(unittest.TestCase):
    def test_helium_model_id_pattern_and_window_inference(self) -> None:
        for model in ("gemini-helium", "gemini-helium-high", "gemini-4-helium", "gemini-4-helium-medium"):
            match = MODEL_ID_PATTERN.search(f"model={model}")
            self.assertIsNotNone(match, f"MODEL_ID_PATTERN missed {model}")
            self.assertEqual(infer_model_context_window(model), 512_000, model)

        for display_name in ("Gemini Helium (Medium)", "Gemini Helium (High)", "Gemini 4 Helium"):
            self.assertEqual(infer_model_context_window(display_name), 512_000, display_name)

        self.assertEqual(infer_model_context_window("gemini-helium-1m"), 1_000_000)


class TestCompositeDecisionRanking(unittest.TestCase):
    def _run_pair(self, first_resp: dict, second_resp: dict) -> tuple[dict, list[str]]:
        called: list[str] = []

        def fake_import(mod_name: str):
            def _main() -> None:
                called.append(mod_name)
                if mod_name == "harness.hooks.command_safety_hook":
                    print(json.dumps(first_resp))
                elif mod_name == "harness.hooks.anti_drift_hook":
                    print(json.dumps(second_resp))
                else:
                    print(json.dumps({"decision": "allow"}))

            return _fake_mod(_main)

        payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
        with patch("harness.hooks.composite_dispatch.importlib.import_module", side_effect=fake_import):
            res = cd.run_pre_tool_use(payload)
        return res, called

    def test_six_level_decision_rank_precedence(self) -> None:
        self.assertEqual(
            cd._DECISION_RANK,
            {
                "allow": 0,
                "auto_approve": 1,
                "ask": 2,
                "force_ask": 3,
                "deny_unless_prior_grant": 4,
                "deny": 5,
            },
        )
        res, _ = self._run_pair({"decision": "auto_approve"}, {"decision": "allow"})
        self.assertEqual(res["decision"], "auto_approve")

        res, _ = self._run_pair({"decision": "auto_approve"}, {"decision": "ask"})
        self.assertEqual(res["decision"], "ask")

        res, _ = self._run_pair({"decision": "force_ask"}, {"decision": "deny_unless_prior_grant"})
        self.assertEqual(res["decision"], "deny_unless_prior_grant")

        res, called = self._run_pair({"decision": "deny_unless_prior_grant"}, {"decision": "deny"})
        self.assertEqual(res["decision"], "deny")
        self.assertEqual(called, ["harness.hooks.command_safety_hook", "harness.hooks.anti_drift_hook"])

    def test_auto_approve_emitted_with_overwrite_passthrough(self) -> None:
        res, _ = self._run_pair(
            {"overwrite": {"CommandLine": "PAGER=cat git status"}},
            {"decision": "auto_approve"},
        )
        self.assertEqual(res["decision"], "auto_approve")
        self.assertEqual(res["overwrite"], {"CommandLine": "PAGER=cat git status"})


class TestRootConversationIdShortCircuit(unittest.TestCase):
    def test_helper_distinguishes_child_root_and_absent(self) -> None:
        self.assertTrue(
            is_child_from_root_conversation_id(
                {"conversationId": "child-1", "rootConversationId": "root-1"},
                env={},
            )
        )
        self.assertFalse(
            is_child_from_root_conversation_id(
                {"conversationId": "root-1", "rootConversationId": "root-1"},
                env={},
            )
        )
        self.assertIsNone(
            is_child_from_root_conversation_id({"conversationId": "cid-1"}, env={})
        )
        self.assertTrue(
            is_child_from_root_conversation_id(
                {"metadata": {"rootConversationId": "root-9"}},
                conv_id="child-9",
                env={},
            )
        )
        env_meta = json.dumps({"conversationId": "child-e", "rootConversationId": "root-e"})
        self.assertTrue(
            is_child_from_root_conversation_id({}, conv_id="child-e", env={"ANTIGRAVITY_SOURCE_METADATA": env_meta})
        )

    def test_has_parent_conversation_skips_sqlite_when_root_cid_present(self) -> None:
        with patch("harness.hooks.role_pinning.read_conversation_lineage") as mock_lineage:
            self.assertTrue(
                has_parent_conversation(
                    {"conversationId": "child-a", "rootConversationId": "root-a"},
                    "child-a",
                )
            )
            self.assertFalse(
                has_parent_conversation(
                    {"conversationId": "root-a", "rootConversationId": "root-a"},
                    "root-a",
                )
            )
            # Also short-circuits True when conv_id arg is empty but payload has both IDs
            self.assertTrue(
                has_parent_conversation(
                    {"conversationId": "child-b", "rootConversationId": "root-b"},
                    "",
                )
            )
            mock_lineage.assert_not_called()

    def test_parent_conversation_id_still_detected(self) -> None:
        with patch("harness.hooks.role_pinning.read_conversation_lineage") as mock_lineage:
            res = has_parent_conversation(
                {
                    "conversationId": "child-c",
                    "rootConversationId": "child-c",
                    "parentConversationId": "parent-c",
                },
                "child-c",
            )
            self.assertTrue(res)
            self.assertEqual(mock_lineage.call_count, 0)

    def test_absent_root_conversation_id_falls_back_to_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain_dir = root / "brain"
            db_dir = root / "db"
            db_dir.mkdir(parents=True)
            parent_cid = "11111111-1111-4111-8111-111111111111"
            child_cid = "22222222-2222-4222-8222-222222222222"
            parent_logs = brain_dir / parent_cid / ".system_generated" / "logs"
            parent_logs.mkdir(parents=True)
            (parent_logs / "transcript.jsonl").write_text(
                json.dumps({
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{
                        "name": "invoke_subagent",
                        "args": {"TypeName": "self", "Role": "Builder"},
                        "result": {"conversationId": child_cid},
                    }],
                }) + "\n",
                encoding="utf-8",
            )
            self.assertTrue(
                has_parent_conversation(
                    {"conversationId": child_cid},
                    child_cid,
                    brain_dir=brain_dir,
                    db_dir=db_dir,
                )
            )
            self.assertFalse(
                has_parent_conversation(
                    {"prompt": "hello"},
                    "",
                    brain_dir=brain_dir,
                    db_dir=db_dir,
                )
            )

    def test_classify_agent_role_details_and_pre_invocation_short_circuit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            env_iso = {
                "AGYIS_HARNESS_STATE_DIR": str(ws / "state"),
                "ANTIGRAVITY_BRAIN_DIR": str(ws / "brain"),
            }
            with patch.dict(os.environ, env_iso, clear=False), \
                 patch("harness.hooks.role_pinning.read_conversation_lineage") as mock_lineage:
                _, meta_child = classify_agent_role_details(
                    {"conversationId": "child-x", "rootConversationId": "root-x"},
                    conversation_id="child-x",
                    workspace_dir=ws,
                )
                self.assertTrue(meta_child["is_child"])
                self.assertEqual(meta_child["parent_conversation_id"], "root-x")

                _, meta_root = classify_agent_role_details(
                    {"conversationId": "root-x", "rootConversationId": "root-x"},
                    conversation_id="root-x",
                    workspace_dir=ws,
                )
                self.assertFalse(meta_root["is_child"])

                # Nested metadata.rootConversationId must short-circuit consistently
                self.assertFalse(
                    has_parent_conversation(
                        {"metadata": {"rootConversationId": "nested-root-1"}},
                        "nested-root-1",
                    )
                )
                _, meta_nested_child = classify_agent_role_details(
                    {"metadata": {"rootConversationId": "nested-root-2"}},
                    conversation_id="nested-child-2",
                    workspace_dir=ws,
                )
                self.assertTrue(meta_nested_child["is_child"])
                self.assertEqual(meta_nested_child["parent_conversation_id"], "nested-root-2")
                mock_lineage.assert_not_called()
                mock_lineage.assert_not_called()

                payload = json.dumps({
                    "conversationId": "root-y",
                    "rootConversationId": "root-y",
                    "workspacePaths": [str(ws)],
                    "stepIdx": 0,
                })
                with patch("harness.hooks.pre_invocation_hook.has_parent_conversation") as mock_hp:
                    res = evaluate_pre_invocation(payload)
                    self.assertIn("injectSteps", res)
                    mock_hp.assert_not_called()


class TestAgyPluginValidateGate(unittest.TestCase):
    def test_skipped_when_manifest_or_agy_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res_no_manifest = run_agy_plugin_validate(root)
            self.assertEqual(res_no_manifest["status"], "SKIPPED")
            self.assertEqual(res_no_manifest["reason"], "no_plugin_manifest")

            (root / "plugin.json").write_text(json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8")
            with patch("harness.release.plugin_validate.shutil.which", return_value=None):
                res_no_agy = run_agy_plugin_validate(root)
            self.assertEqual(res_no_agy["status"], "SKIPPED")
            self.assertEqual(res_no_agy["reason"], "agy_not_installed")

    def test_pass_fail_and_note_severity_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugin.json").write_text(json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8")

            cases = [
                ("clean_pass", 0, [], "PASS", 0),
                (
                    "note_only_pass",
                    0,
                    [{"severity": "note", "file": "plugin.json", "message": "no logo"}],
                    "PASS",
                    0,
                ),
                (
                    "warning_fail",
                    0,
                    [{"severity": "warning", "file": "plugin.json", "message": "bad name"}],
                    "FAIL",
                    1,
                ),
                (
                    "error_fail",
                    1,
                    [{"severity": "error", "file": "plugin.json", "message": "broken"}],
                    "FAIL",
                    1,
                ),
                (
                    "missing_severity_fail",
                    0,
                    [{"file": "plugin.json", "message": "unknown severity"}],
                    "FAIL",
                    1,
                ),
                (
                    "nonzero_rc_empty_findings_fail",
                    1,
                    [],
                    "FAIL",
                    0,
                ),
            ]
            for label, rc, findings, expected_status, expected_blocking in cases:
                with self.subTest(label=label):
                    proc = subprocess.CompletedProcess(
                        args=["agy", "plugin", "validate"],
                        returncode=rc,
                        stdout=json.dumps({"components": {"hooks": 4}, "findings": findings}),
                        stderr="",
                    )
                    with patch("harness.release.plugin_validate.shutil.which", return_value="/usr/bin/agy"), \
                         patch("harness.release.plugin_validate.subprocess.run", return_value=proc):
                        res = run_agy_plugin_validate(root, strict=True)
                    self.assertEqual(res["status"], expected_status)
                    self.assertEqual(len(res["findings"]), len(findings))
                    self.assertEqual(len(res["blocking_findings"]), expected_blocking)

    def test_release_parity_and_report_propagate_plugin_validate_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugin.json").write_text(json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8")
            proc = subprocess.CompletedProcess(
                args=["agy", "plugin", "validate"],
                returncode=1,
                stdout=json.dumps(
                    {
                        "components": {"hooks": 0},
                        "findings": [{"severity": "warning", "file": "plugin.json", "message": "bad plugin"}],
                    }
                ),
                stderr="validation failed in strict mode",
            )
            with patch("harness.release.plugin_validate.shutil.which", return_value="/usr/bin/agy"), \
                 patch("harness.release.plugin_validate.subprocess.run", return_value=proc):
                parity = check_release_parity(root, version="1.0.0", include_site=False)
            self.assertEqual(parity["status"], "FAIL")
            self.assertTrue(any("agy plugin validate --strict failed" in m for m in parity["mismatches"]))
            self.assertEqual(len(parity["plugin_validation"]["blocking_findings"]), 1)
            report_text = format_release_check_report(parity)
            self.assertIn("PluginValid: FAIL", report_text)

    def test_doctor_runs_plugin_validate_only_with_manifest_and_renders_when_not_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws_no_plugin = Path(tmp) / "no_plugin"
            ws_no_plugin.mkdir()
            ws_plugin = Path(tmp) / "with_plugin"
            ws_plugin.mkdir()
            (ws_plugin / "plugin.json").write_text(json.dumps({"name": "demo", "version": "1.0.0"}), encoding="utf-8")

            proc_fail = subprocess.CompletedProcess(
                args=["agy", "plugin", "validate"],
                returncode=1,
                stdout=json.dumps(
                    {"components": {}, "findings": [{"severity": "error", "message": "oops"}]}
                ),
                stderr="",
            )
            with _fast_doctor_env(), \
                 patch("harness.runtime.doctor.check_plugin_validation", wraps=_real_check_plugin_validation) as spy_pv, \
                 patch("harness.release.plugin_validate.shutil.which", return_value="/usr/bin/agy"), \
                 patch("harness.release.plugin_validate.subprocess.run", return_value=proc_fail):
                audit_no = run_doctor(DEFAULT_MATRIX, workspace_root=ws_no_plugin)
                self.assertIsNone(audit_no["plugin_validation"])
                spy_pv.assert_not_called()

                audit_yes = run_doctor(DEFAULT_MATRIX, workspace_root=ws_plugin)
                self.assertGreaterEqual(audit_yes["summary"]["warning"], 1)
                self.assertEqual(audit_yes["plugin_validation"]["exit_code"], 1)
                spy_pv.assert_called_once()

            buf = __import__("io").StringIO()
            with patch.object(sys, "stdout", buf):
                print_cli_report(audit_yes)
            rendered = buf.getvalue()
            self.assertIn("Plugin Validate:", rendered)
            self.assertIn("1 blocking finding(s)", rendered)


if __name__ == "__main__":
    unittest.main()
