#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit and integration contract tests for harness/hooks/anti_drift_hook.py (ADR-024).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.anti_drift_hook import (
    check_auditor_write_block,
    check_flight_director_write_guard,
    reset_flight_director_edits,
    check_drift,
    check_ledger_cluster_tables,
    check_plan_mode_lock,
    find_active_plan,
    has_cluster_status_table,
    has_telemetry_proof,
    is_exempt_file,
    is_plan_completed,
    parse_plan_files,
    record_telemetry_proof,
)


class TestAntiDriftHook(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parse_plan_files_markdown_links(self):
        """Extracts files from markdown links with file:// and relative paths."""
        content = """
# Plan
[anti_drift_hook.py](file:///workspace/harness/hooks/anti_drift_hook.py#L1-L50)
[cli.py](harness/cli.py)
[External Docs](https://example.com/docs)
[Mail](mailto:dev@example.com)
"""
        files = parse_plan_files(content)
        self.assertIn("anti_drift_hook.py", files)
        self.assertIn("harness/hooks/anti_drift_hook.py", files)
        self.assertIn("cli.py", files)
        self.assertIn("harness/cli.py", files)
        self.assertNotIn("https://example.com/docs", files)
        self.assertNotIn("External Docs", files)

    def test_parse_plan_files_action_headers(self):
        """Extracts files declared in action headers ([MODIFY], [NEW], [DELETE])."""
        content = """
### Proposed Changes
#### [MODIFY] [harness/hooks/hooks.json](file:///workspace/harness/hooks/hooks.json)
#### [NEW] tests/test_anti_drift.py
#### [DELETE] legacy/obsolete_module.py
#### [CREATE] `src/pipeline.rs`
"""
        files = parse_plan_files(content)
        self.assertIn("hooks.json", files)
        self.assertIn("harness/hooks/hooks.json", files)
        self.assertIn("test_anti_drift.py", files)
        self.assertIn("tests/test_anti_drift.py", files)
        self.assertIn("obsolete_module.py", files)
        self.assertIn("legacy/obsolete_module.py", files)
        self.assertIn("pipeline.rs", files)
        self.assertIn("src/pipeline.rs", files)

    def test_parse_plan_files_backticks_and_exclusions(self):
        """Extracts backticked file paths while excluding tool names, commands, and numbers."""
        content = """
- Edit `harness/cli.py` to add `anti-drift`
- Update `package.json` and `pyproject.toml`
- Tool `write_to_file` and `run_command` should not be extracted
- Flags like `--strict` or version numbers like `3.12` or `1.0s` must be ignored
- Concepts like `ADR-024` or `API` or `None` must be ignored
- Single script `psl` should be captured
"""
        files = parse_plan_files(content)
        self.assertIn("harness/cli.py", files)
        self.assertIn("cli.py", files)
        self.assertIn("package.json", files)
        self.assertIn("pyproject.toml", files)
        self.assertIn("psl", files)

        self.assertNotIn("write_to_file", files)
        self.assertNotIn("run_command", files)
        self.assertNotIn("--strict", files)
        self.assertNotIn("3.12", files)
        self.assertNotIn("1.0s", files)
        self.assertNotIn("ADR-024", files)
        self.assertNotIn("API", files)
        self.assertNotIn("None", files)

    def test_parse_plan_empty_or_no_files(self):
        """Returns empty set for empty content or content with no file references."""
        self.assertEqual(parse_plan_files(""), set())
        self.assertEqual(parse_plan_files("Just a general note without code paths."), set())

    def test_is_exempt_file(self):
        """Exempts markdown, documentation, scratch, artifacts, and brain files."""
        self.assertTrue(is_exempt_file(""))
        self.assertTrue(is_exempt_file("README.md"))
        self.assertTrue(is_exempt_file("docs/official-specs/lifecycle-hooks.md"))
        self.assertTrue(is_exempt_file("notes.txt"))
        self.assertTrue(is_exempt_file("docs/index.rst"))
        self.assertTrue(is_exempt_file(".agents/artifacts/plan.md"))
        self.assertTrue(is_exempt_file(".agents/artifacts/metadata.json"))
        self.assertTrue(is_exempt_file("scratch/scratch_test.py"))
        self.assertTrue(is_exempt_file("/tmp/tempfile.py"))
        self.assertTrue(is_exempt_file("tmp/experiment.sh"))
        self.assertTrue(is_exempt_file("/home/user/.gemini/antigravity/brain/session123/artifact.json"))

        # Non-exempt code files
        self.assertFalse(is_exempt_file("harness/cli.py"))
        self.assertFalse(is_exempt_file("tests/test_anti_drift.py"))
        self.assertFalse(is_exempt_file("src/main.ts"))
        self.assertFalse(is_exempt_file("lib.rs"))

    def test_check_drift_matching(self):
        """Permits modifications when target matches declared plan files."""
        plan_files = {
            "harness/hooks/anti_drift_hook.py",
            "anti_drift_hook.py",
            "tests/test_anti_drift.py",
            "test_anti_drift.py",
        }

        # Exact match
        res1 = check_drift("harness/hooks/anti_drift_hook.py", plan_files)
        self.assertEqual(res1["decision"], "allow")

        # Absolute path suffix match
        res2 = check_drift("/workspace/operator/harness/hooks/anti_drift_hook.py", plan_files)
        self.assertEqual(res2["decision"], "allow")

        # Basename match
        res3 = check_drift("other/path/to/test_anti_drift.py", plan_files)
        self.assertEqual(res3["decision"], "allow")

    def test_check_drift_exempt_always_allowed(self):
        """Permits modifications to exempt files regardless of plan files."""
        plan_files = {"harness/hooks/anti_drift_hook.py"}

        res = check_drift("docs/official-specs/lifecycle-hooks.md", plan_files, strict=True)
        self.assertEqual(res["decision"], "allow")

        res_scratch = check_drift("scratch/test.py", plan_files, strict=True)
        self.assertEqual(res_scratch["decision"], "allow")

    def test_check_drift_empty_plan_allowed(self):
        """Permits modifications when plan has no declared files (unconstrained)."""
        res = check_drift("harness/cli.py", set(), strict=True)
        self.assertEqual(res["decision"], "allow")

    def test_check_drift_non_strict_mode(self):
        """Emits allow with notice when undeclared file is edited in non-strict mode."""
        plan_files = {"harness/hooks/anti_drift_hook.py"}
        target = "harness/cli.py"

        res = check_drift(target, plan_files, strict=False)
        self.assertEqual(res["decision"], "allow")
        self.assertIn("[AGYIS ANTI-DRIFT] Notice", res["reason"])
        self.assertIn(target, res["reason"])
        self.assertIn("permitted under non-strict mode", res["reason"])

    def test_check_drift_strict_mode(self):
        """Emits ask gate when undeclared file is edited in strict mode."""
        plan_files = {"harness/hooks/anti_drift_hook.py"}
        target = "harness/cli.py"

        # Via strict argument
        res_arg = check_drift(target, plan_files, strict=True)
        self.assertEqual(res_arg["decision"], "ask")
        self.assertIn("[AGYIS ANTI-DRIFT] Gate", res_arg["reason"])
        self.assertIn(target, res_arg["reason"])
        self.assertIn("Please confirm intentional edit", res_arg["reason"])

        # Via AGYIS_STRICT_ANTI_DRIFT environment variable
        os.environ["AGYIS_STRICT_ANTI_DRIFT"] = "1"
        try:
            res_env = check_drift(target, plan_files, strict=False)
            self.assertEqual(res_env["decision"], "ask")
            self.assertIn("[AGYIS ANTI-DRIFT] Gate", res_env["reason"])
        finally:
            del os.environ["AGYIS_STRICT_ANTI_DRIFT"]

    def test_find_active_plan(self):
        """Discovers implementation plans from env override, workspace root, or cwd."""
        # 1. Env override
        override_file = self.workspace / "custom_plan.md"
        override_file.write_text("# Custom Plan", encoding="utf-8")
        os.environ["AGYIS_PLAN_PATH"] = str(override_file)
        try:
            found = find_active_plan()
            self.assertEqual(found, override_file)
        finally:
            del os.environ["AGYIS_PLAN_PATH"]

        # 2. Workspace root (.agents/artifacts/implementation_plan.md)
        artifacts_dir = self.workspace / ".agents" / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        ws_plan = artifacts_dir / "implementation_plan.md"
        ws_plan.write_text("# Workspace Plan", encoding="utf-8")

        found = find_active_plan(workspace_root=self.workspace)
        self.assertEqual(found, ws_plan)

        # 3. None when missing
        empty_dir = self.workspace / "empty"
        empty_dir.mkdir()
        found = find_active_plan(workspace_root=empty_dir)
        self.assertIsNone(found)

    def test_is_plan_completed(self):
        """Verifies plan completion detection via checkbox parsing."""
        # 1. 100% completed plan with various markers
        completed_content = (
            "# Plan\n"
            "- [x] Task 1\n"
            "* [X] Task 2\n"
            "+ [x] Task 3\n"
        )
        self.assertTrue(is_plan_completed(completed_content))

        # 2. In-flight plan with pending tasks
        inflight_content = (
            "# Plan\n"
            "- [x] Task 1\n"
            "- [ ] Task 2\n"
        )
        self.assertFalse(is_plan_completed(inflight_content))

        # 3. No checkboxes (flat text)
        no_checkboxes = "# Plan\nSome narrative without any task items."
        self.assertFalse(is_plan_completed(no_checkboxes))

        # 4. Empty or invalid content
        self.assertFalse(is_plan_completed(""))
        self.assertFalse(is_plan_completed(None))

    def test_find_active_plan_mtime_and_completion_priority(self):
        """Verifies mtime sorting, completed plan skipping, fallback, and brain directory priority."""
        import time

        artifacts_dir = self.workspace / ".agents" / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)

        plan_old_completed = artifacts_dir / "plan_old_completed.md"
        plan_old_completed.write_text("# Old Plan\n- [x] Task 1\n", encoding="utf-8")
        os.utime(plan_old_completed, (time.time() - 100, time.time() - 100))

        plan_newer_completed = artifacts_dir / "plan_newer_completed.md"
        plan_newer_completed.write_text("# Newer Plan\n- [x] Task 1\n", encoding="utf-8")
        os.utime(plan_newer_completed, (time.time() - 50, time.time() - 50))

        # 1. Both completed -> fallback to newest completed
        found = find_active_plan(workspace_root=self.workspace)
        self.assertEqual(found, plan_newer_completed)

        # 2. Add an in-flight plan that is older than newer_completed
        plan_inflight = artifacts_dir / "plan_inflight.md"
        plan_inflight.write_text("# In-flight Plan\n- [ ] Task In Progress\n", encoding="utf-8")
        os.utime(plan_inflight, (time.time() - 80, time.time() - 80))

        # In-flight plan must be chosen over completed plans even if completed plans have newer mtime
        found = find_active_plan(workspace_root=self.workspace)
        self.assertEqual(found, plan_inflight)

        # 3. Brain directory takes priority over workspace
        mock_brain = self.workspace / "mock_brain"
        mock_brain.mkdir(parents=True, exist_ok=True)
        brain_plan = mock_brain / "implementation_plan_active_brain.md"
        brain_plan.write_text("# Brain Active Plan\n- [ ] Urgent Task\n", encoding="utf-8")

        found = find_active_plan(workspace_root=self.workspace, brain_dir=mock_brain)
        self.assertEqual(found, brain_plan)

        # 4. Antigravity metadata.json companion file must NOT be chosen as plan
        metadata_file = mock_brain / "implementation_plan_active_brain.md.metadata.json"
        metadata_file.write_text('{"Summary": "Metadata test"}', encoding="utf-8")
        os.utime(metadata_file, (time.time() + 10, time.time() + 10))

        found = find_active_plan(workspace_root=self.workspace, brain_dir=mock_brain)
        self.assertEqual(found, brain_plan)

    def test_cli_hook_contract_allow(self):
        """CLI hook consumes protojson and allows declared edits."""
        import io
        from unittest.mock import patch
        from harness.hooks import anti_drift_hook

        plan_file = self.workspace / "implementation_plan.md"
        plan_file.write_text("### Proposed Changes\n- `harness/hooks/anti_drift_hook.py`\n", encoding="utf-8")

        payload = {
            "conversationId": "drift-test-1",
            "workspacePaths": [str(self.workspace)],
            "toolCall": {
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(self.workspace / "harness/hooks/anti_drift_hook.py"),
                },
            },
        }

        buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_PLAN_PATH": str(plan_file)}), \
             patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", buf):
            anti_drift_hook.main()

        res = json.loads(buf.getvalue().strip())
        self.assertEqual(res["decision"], "allow")

    def test_cli_hook_contract_strict_ask(self):
        """CLI hook blocks undeclared edits in strict mode by asking operator."""
        import io
        from unittest.mock import patch
        from harness.hooks import anti_drift_hook

        plan_file = self.workspace / "implementation_plan.md"
        plan_file.write_text("### Proposed Changes\n- `harness/hooks/anti_drift_hook.py`\n", encoding="utf-8")

        payload = {
            "conversationId": "drift-test-2",
            "workspacePaths": [str(self.workspace)],
            "toolCall": {
                "name": "write_to_file",
                "args": {
                    "TargetFile": "/workspace/unapproved/secret.py",
                },
            },
        }

        buf = io.StringIO()
        with patch.dict(os.environ, {"AGYIS_PLAN_PATH": str(plan_file), "AGYIS_STRICT_ANTI_DRIFT": "1"}), \
             patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", buf):
            anti_drift_hook.main()

        res = json.loads(buf.getvalue().strip())
        self.assertEqual(res["decision"], "ask")
        self.assertIn("[AGYIS ANTI-DRIFT] Gate", res["reason"])

    def test_cli_hook_action_api(self):
        """CLI hook handles action=check_drift direct API payload."""
        import io
        from unittest.mock import patch
        from harness.hooks import anti_drift_hook

        payload = {
            "action": "check_drift",
            "target_file": "undeclared.py",
            "plan_files": ["main.py"],
            "strict": True,
        }
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", buf):
            anti_drift_hook.main()

        res = json.loads(buf.getvalue().strip())
        self.assertEqual(res["decision"], "ask")


    def test_find_active_plan_generic_glob(self):
        """Discovers generic *plan*.md in workspace root via glob fallback."""
        generic_plan = self.workspace / "phase_4_refactor_plan.md"
        generic_plan.write_text("# Generic Plan", encoding="utf-8")
        found = find_active_plan(workspace_root=self.workspace)
        self.assertEqual(found, generic_plan)

    def test_parse_plan_files_parentheses_stripping(self):
        """Strips enclosing or trailing parentheses from header file tokens."""
        content = """
### Tasks
#### [MODIFY] (harness/hooks/anti_drift_hook.py)
#### [NEW] src/feature.py)
"""
        files = parse_plan_files(content)
        self.assertIn("harness/hooks/anti_drift_hook.py", files)
        self.assertIn("src/feature.py", files)

    def test_cli_hook_plan_read_oserror(self):
        """CLI hook safely allows on OSError reading plan file."""
        import io
        from unittest.mock import patch, MagicMock
        from harness.hooks.anti_drift_hook import main

        payload = {
            "conversationId": "test-oserr",
            "workspacePaths": [str(self.workspace)],
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py"},
            },
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("harness.hooks.anti_drift_hook.find_active_plan") as mock_find:
            mock_path = MagicMock()
            mock_path.is_file.return_value = True
            mock_path.read_text.side_effect = OSError("Disk read error")
            mock_find.return_value = mock_path
            main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")

    def test_cli_hook_parse_plan_error_logs_stderr(self):
        """CLI hook logs unexpected parsing errors to stderr and allows."""
        import io
        from unittest.mock import patch, MagicMock
        from harness.hooks.anti_drift_hook import main

        payload = {
            "conversationId": "test-parse-err",
            "workspacePaths": [str(self.workspace)],
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py"},
            },
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err, \
             patch("harness.hooks.anti_drift_hook.find_active_plan") as mock_find, \
             patch("harness.hooks.anti_drift_hook.parse_plan_files") as mock_parse:
            mock_path = MagicMock()
            mock_path.is_file.return_value = True
            mock_path.read_text.return_value = "plan content"
            mock_find.return_value = mock_path
            mock_parse.side_effect = RuntimeError("Parser exploded")
            main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertIn("[AGYIS ANTI-DRIFT] Error parsing plan files", mock_err.getvalue())
            self.assertIn("Parser exploded", mock_err.getvalue())

    def test_cli_hook_malformed_json_returns_allow(self):
        """CLI hook safely allows on malformed JSON payload."""
        import io
        from unittest.mock import patch
        from harness.hooks.anti_drift_hook import main

        with patch("sys.stdin", io.StringIO("invalid-json{{{")), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_out, \
             patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "allow")
            self.assertIn("[AGYIS ANTI-DRIFT] Error parsing stdin", mock_err.getvalue())

    def test_auditor_write_block_direct(self):
        """Auditor write guard blocks file mutation tools directly."""
        for tool in ("write_to_file", "replace_file_content", "edit_file"):
            for role in ("auditor", "harness_auditor", "qa_verifier"):
                payload = {
                    "role": role,
                    "toolCall": {"name": tool, "args": {"TargetFile": "src/app.py"}},
                }
                res = check_auditor_write_block(payload)
                self.assertIsNotNone(res, f"Expected block for {role} using {tool}")
                self.assertEqual(res["decision"], "deny")
                self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res["reason"])

    def test_auditor_allowed_for_read_and_exec(self):
        """Auditor write guard allows read and execution tools."""
        for tool in ("run_command", "view_file", "list_dir", "grep_search"):
            payload = {
                "role": "harness_auditor",
                "toolCall": {"name": tool, "args": {"CommandLine": "./psl test"}},
            }
            res = check_auditor_write_block(payload)
            self.assertIsNone(res, f"Expected allow for auditor using {tool}")

    def test_non_auditor_not_blocked_by_auditor_guard(self):
        """Non-auditor agents (builder, implementer) are not blocked by auditor guard."""
        payload = {
            "role": "harness_builder",
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/app.py"}},
        }
        res = check_auditor_write_block(payload)
        self.assertIsNone(res)

    def test_auditor_write_block_via_env_var(self):
        """Auditor role via AGYIS_SUBAGENT_ROLE environment variable blocks file mutations."""
        with patch.dict(os.environ, {"AGYIS_SUBAGENT_ROLE": "auditor"}):
            payload = {
                "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/app.py"}},
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res)
            self.assertEqual(res["decision"], "deny")

    def test_flight_director_write_guard_threshold(self):
        """Flight director emits advisory warning after >3 direct product code files."""
        conv_id = "test_fd_conv_1"
        reset_flight_director_edits(conv_id)

        # 1. Non-flight director is not tracked
        builder_payload = {
            "role": "harness_builder",
            "conversation_id": conv_id,
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/app1.py"}},
        }
        self.assertIsNone(check_flight_director_write_guard(builder_payload))

        # 2. Flight director modifying exempt file returns None
        fd_exempt_payload = {
            "role": "cockpit_director",
            "conversation_id": conv_id,
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": ".agents/artifacts/plan.md"}},
        }
        self.assertIsNone(check_flight_director_write_guard(fd_exempt_payload))

        # 3. Direct edits 1, 2, 3 return None (allowed)
        for i in (1, 2, 3):
            payload = {
                "role": "flight_director",
                "conversation_id": conv_id,
                "toolCall": {"name": "replace_file_content", "args": {"TargetFile": f"src/mod_{i}.py"}},
            }
            res = check_flight_director_write_guard(payload)
            self.assertIsNone(res, f"Expected allow without warning for file {i}")

        # 4. Direct edit 4 emits stderr diagnostic + enqueues one-shot PreInvocation advisory (strict wire return)
        import contextlib
        import io
        from harness.hooks.wire_compat import drain_pending_advisories
        from harness.utils.state import get_state_dir

        drain_pending_advisories(conv_id, state_dir=get_state_dir())
        payload4 = {
            "role": "flight_director",
            "conversation_id": conv_id,
            "toolCall": {"name": "replace_file_content", "args": {"TargetFile": "src/mod_4.py"}},
        }
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            res4 = check_flight_director_write_guard(payload4)
        self.assertEqual(res4, {"decision": "allow"})
        self.assertIn("[AGYIS FLIGHT DIRECTOR] Advisory", err_buf.getvalue())
        queued = drain_pending_advisories(conv_id, state_dir=get_state_dir())
        self.assertTrue(any("[AGYIS FLIGHT DIRECTOR] Advisory" in item for item in queued))

        # 5. Clean up
        reset_flight_director_edits(conv_id)

    def test_flight_director_write_guard_strict_mode(self):
        """When AGYIS_STRICT_FLIGHT_DIRECTOR=1, guard blocks >3 product files with deny."""
        conv_id = "test_fd_conv_strict"
        reset_flight_director_edits(conv_id)

        with patch.dict(os.environ, {"AGYIS_STRICT_FLIGHT_DIRECTOR": "1"}):
            for i in (1, 2, 3, 4):
                payload = {
                    "role": "ROLE_FLIGHT_DIRECTOR",
                    "conversation_id": conv_id,
                    "toolCall": {"name": "write_to_file", "args": {"TargetFile": f"lib/comp_{i}.py"}},
                }
                res = check_flight_director_write_guard(payload)
                if i <= 3:
                    self.assertIsNone(res)
                else:
                    self.assertIsNotNone(res)
                    self.assertEqual(res["decision"], "deny")
                    self.assertIn("[AGYIS FLIGHT DIRECTOR] Advisory", res["reason"])

        reset_flight_director_edits(conv_id)

    def test_cli_hook_main_auditor_write_block(self):
        """main() intercepts auditor file mutation and outputs block response."""
        import io
        from unittest.mock import patch
        from harness.hooks.anti_drift_hook import main

        payload = {
            "role": "harness_auditor",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py", "CodeContent": "bad"},
            },
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            main()
            res = json.loads(mock_out.getvalue().strip())
            self.assertEqual(res["decision"], "deny")
            self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res["reason"])

    def test_anti_drift_auditor_block(self):
        """
        Asserts that harness_auditor write attempts (across write_to_file,
        replace_file_content, edit_file) are rejected programmatically with
        zero interactive operator prompts.
        """
        from harness.hooks.anti_drift_hook import main

        write_tools = [
            ("write_to_file", {"TargetFile": "src/module.py", "CodeContent": "evil"}),
            ("replace_file_content", {"TargetFile": "src/module.py", "TargetContent": "a", "ReplacementContent": "b"}),
            ("edit_file", {"FilePath": "src/module.py", "content": "mutated"}),
        ]

        for tool_name, args in write_tools:
            # 1. Direct function check
            payload = {
                "role": "harness_auditor",
                "toolCall": {"name": tool_name, "args": args},
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res)
            self.assertEqual(res["decision"], "deny")
            self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res["reason"])

            # 2. End-to-end hook main() execution (programmatic, zero prompt)
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                main()
                stdout_val = mock_out.getvalue().strip()
                res_main = json.loads(stdout_val)
                self.assertEqual(res_main["decision"], "deny")
                self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res_main["reason"])

            # 3. Environment variable fallback (AGYIS_SUBAGENT_ROLE)
            payload_env = {
                "toolCall": {"name": tool_name, "args": args},
            }
            with patch.dict(os.environ, {"AGYIS_SUBAGENT_ROLE": "harness_auditor"}):
                with patch("sys.stdin", io.StringIO(json.dumps(payload_env))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
                    main()
                    res_env = json.loads(mock_out.getvalue().strip())
                    self.assertEqual(res_env["decision"], "deny")
                    self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res_env["reason"])

    def test_planner_and_coordinator_write_block(self):
        """Planner and coordinator subagents are blocked from mutating files."""
        for role in ("planner", "coordinator", "orchestrator"):
            payload = {
                "role": role,
                "toolCall": {
                    "name": "replace_file_content",
                    "args": {"TargetFile": "src/app.py"},
                },
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res, f"Expected block for {role}")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("[AGYIS WRITE GUARD]", res["reason"])

    def test_planner_write_blocked_for_code_files(self):
        """Planner cannot mutate code files directly."""
        for role in ("planner", "agyis_planner"):
            payload = {
                "role": role,
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": "src/app.py", "CodeContent": "print(1)"},
                },
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res)
            self.assertEqual(res["decision"], "deny")
            self.assertIn("is artifact-only and cannot mutate code files directly", res["reason"])

    def test_planner_write_allowed_for_exempt_artifact_files(self):
        """Planner can write to exempt artifact files for synthesis."""
        exempt_paths = [
            ".agents/artifacts/plan.md",
            "/brain/test/plan.md",
            "scratch/notes.txt",
        ]
        for role in ("planner", "coordinator", "orchestrator"):
            for path in exempt_paths:
                payload = {
                    "role": role,
                    "toolCall": {
                        "name": "write_to_file",
                        "args": {"TargetFile": path, "CodeContent": "# Plan"},
                    },
                }
                res = check_auditor_write_block(payload)
                self.assertIsNone(res, f"Expected planner write to be allowed for exempt path: {path}")

    def test_explicit_write_false_block(self):
        """Any agent with write: false or permissions: {write: false} is blocked from mutating files."""
        payload1 = {
            "role": "custom_agent",
            "write": False,
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/app.py"}},
        }
        res1 = check_auditor_write_block(payload1)
        self.assertIsNotNone(res1)
        self.assertEqual(res1["decision"], "deny")

        payload2 = {
            "role": "custom_agent_2",
            "permissions": {"write": False},
            "toolCall": {"name": "replace_file_content", "args": {"TargetFile": "src/app.py"}},
        }
        res2 = check_auditor_write_block(payload2)
        self.assertIsNotNone(res2)
        self.assertEqual(res2["decision"], "deny")

    def test_custodian_write_block(self):
        """Custodian role is blocked from mutating files with custodian invariant reason."""
        for role in ("custodian", "harness_custodian", "git_custodian", "commit_gate", "subagent_x_custodian"):
            payload = {
                "role": role,
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": "src/app.py", "CodeContent": "bad"},
                },
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res, f"Expected block for {role}")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("[AGYIS WRITE GUARD] Custodian Invariant", res["reason"])

    def test_main_and_lead_not_blocked(self):
        """Main and lead agents are permitted to mutate files when explicit_write_false is not set."""
        for role in ("main", "lead", "PSL Lead Architect & Master Implementer", "agyis_architect"):
            payload = {
                "role": role,
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": "src/app.py"},
                },
            }
            res = check_auditor_write_block(payload)
            self.assertIsNone(res, f"Expected no block for {role}")

    def test_investigator_write_block_product_code(self):
        """Investigator role is blocked from mutating product code files."""
        for role in ("investigator", "agyis_investigator", "detective", "forensic"):
            for tool in ("write_to_file", "replace_file_content", "edit_file"):
                payload = {
                    "role": role,
                    "toolCall": {
                        "name": tool,
                        "args": {"TargetFile": "src/app.py", "CodeContent": "bad"},
                    },
                }
                res = check_auditor_write_block(payload)
                self.assertIsNotNone(res, f"Expected block for {role} using {tool}")
                self.assertEqual(res["decision"], "deny")
                self.assertIn("[AGYIS WRITE GUARD] Investigator Invariant", res["reason"])

    def test_investigator_write_allowed_for_exempt_files(self):
        """Investigator is allowed to write to scratch, artifacts, and brain exempt files."""
        exempt_paths = [
            "scratch/reproduce_issue.py",
            ".agents/artifacts/rca_report.md",
            "/brain/session_123/investigation_notes.txt",
        ]
        for role in ("investigator", "agyis_investigator", "detective", "forensic"):
            for path in exempt_paths:
                payload = {
                    "role": role,
                    "toolCall": {
                        "name": "write_to_file",
                        "args": {"TargetFile": path, "CodeContent": "# RCA notes"},
                    },
                }
                res = check_auditor_write_block(payload)
                self.assertIsNone(res, f"Expected allow for {role} writing to {path}")

    def test_architect_and_builder_not_blocked(self):
        """architect, agyis_architect, and agyis_builder are permitted to mutate code files without block."""
        for role in ("architect", "agyis_architect", "agyis_builder", "harness_builder", "builder", "main"):
            for tool in ("write_to_file", "replace_file_content", "edit_file"):
                payload = {
                    "role": role,
                    "toolCall": {
                        "name": tool,
                        "args": {"TargetFile": "src/app.py", "CodeContent": "code"},
                    },
                }
                res = check_auditor_write_block(payload)
                self.assertIsNone(res, f"Expected no block for {role} using {tool}")

    def test_subagent_role_keys_resolution(self):
        """Verifies subagent_role, subagentRole, agent_type, agentType keys resolve properly (DEF-BB-017)."""
        for key in ("subagent_role", "subagentRole", "agent_type", "agentType"):
            payload = {
                key: "auditor",
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": "src/app.py", "CodeContent": "bad"},
                },
            }
            res = check_auditor_write_block(payload)
            self.assertIsNotNone(res, f"Expected block when role specified via {key}")
            self.assertEqual(res["decision"], "deny")
            self.assertIn("[AGYIS WRITE GUARD] Auditor Invariant", res["reason"])

    def test_plan_mode_blocks_code_mutations(self):
        """When in plan mode, code file modifications are blocked (ADR-031)."""
        payload = {
            "mode": "plan",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "harness/core.py", "CodeContent": "x = 1"},
            },
        }
        res = check_plan_mode_lock(payload)
        self.assertIsNotNone(res)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("[AGYIS PLAN LOCK]", res["reason"])

    def test_plan_mode_allows_exempt_files(self):
        """When in plan mode, documentation and artifacts remain editable."""
        for exempt_path in (
            ".agents/artifacts/implementation_plan.md",
            "docs/official-specs/spec.md",
            "scratch/notes.py",
        ):
            payload = {
                "mode": "plan",
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": exempt_path, "CodeContent": "doc"},
                },
            }
            res = check_plan_mode_lock(payload)
            self.assertIsNone(res, f"Expected exempt edit for {exempt_path}")

    def test_plan_mode_inactive_allows_flow(self):
        """When mode is default or not plan, check_plan_mode_lock returns None."""
        payload = {
            "mode": "default",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py"},
            },
        }
        self.assertIsNone(check_plan_mode_lock(payload))

    def test_has_cluster_status_table_detection(self):
        """Verifies cluster table detection matches node/metric tables and ignores unrelated text."""
        cluster_table_content = """
## 🗺️ Active Tasks & Strand Allocation Matrix

| Node | Hardware Role | Assigned Task | Branch | Elapsed | Telemetry Cadence |
| :--- | :--- | :--- | :--- | :---: | :---: |
| `@desktop` | Anchor / Coordinator | Orchestrating Campaign | `main` | 4h 12m | 120s |
| `@laptop` | CUDA Inference | Task #3 | `feat/cuda` | 1h 45m | Quarantined |
"""
        self.assertTrue(has_cluster_status_table(cluster_table_content))

        quota_table_content = """
## 🔋 Fleet Token Quota Snapshot

| Node | Active Profile | 5-Hour Quota Remaining | Weekly Quota Remaining | Keyring State |
| :--- | :--- | :---: | :---: | :---: |
| `@desktop` | `primary` | 82% | 91% | Unlocked |
"""
        self.assertTrue(has_cluster_status_table(quota_table_content))

        unrelated_table = """
| Parameter | Type | Description |
| :--- | :--- | :--- |
| timeout | int | Seconds to wait |
"""
        self.assertFalse(has_cluster_status_table(unrelated_table))

        no_table_content = """
## 📈 Milestones & PR Lifecycle Tracker
- [x] Milestone 1 complete
- [ ] Milestone 2 in progress
"""
        self.assertFalse(has_cluster_status_table(no_table_content))

    def test_operator_ledger_unverified_cluster_table_denied(self):
        """Writing cluster tables to operator_ledger.md without live telemetry proof is denied."""
        cluster_content = """
| Node | Hardware Role | Status |
| :--- | :--- | :--- |
| @desktop | Anchor | ACTIVE |
"""
        res = check_ledger_cluster_tables(
            "operator_ledger.md",
            cluster_content,
            conv_id="test-ledger-deny",
            state_dir=self.workspace,
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("[AGYIS ANTI-DRIFT] Gate", res["reason"])
        self.assertIn("agyis checkpoint generate --json", res["reason"])
        self.assertIn("agyis status --json", res["reason"])

    def test_operator_ledger_with_telemetry_proof_allowed(self):
        """Writing cluster tables to operator_ledger.md with live telemetry proof is allowed."""
        conv_id = "test-ledger-allow"
        cluster_content = """
| Node | Hardware Role | Status |
| :--- | :--- | :--- |
| @desktop | Anchor | ACTIVE |
"""
        # Record proof
        ok = record_telemetry_proof("agyis status --json", conv_id=conv_id, state_dir=self.workspace)
        self.assertTrue(ok)
        self.assertTrue(has_telemetry_proof(conv_id=conv_id, state_dir=self.workspace))

        res = check_ledger_cluster_tables(
            "operator_ledger.md",
            cluster_content,
            conv_id=conv_id,
            state_dir=self.workspace,
        )
    def test_record_telemetry_proof_oserror_handling(self):
        """record_telemetry_proof returns False and logs to stderr on OSError (DEFECT-L3-02)."""
        conv_id = "test-oserror-handling"
        stderr_buf = io.StringIO()
        with patch("pathlib.Path.write_text", side_effect=OSError("Disk full")), patch("sys.stderr", stderr_buf):
            ok = record_telemetry_proof("agyis status --json", conv_id=conv_id, state_dir=self.workspace)
        self.assertFalse(ok)
        self.assertIn("[AGYIS ANTI-DRIFT] Failed to record telemetry proof: Disk full", stderr_buf.getvalue())

    def test_operator_ledger_without_cluster_tables_allowed(self):
        """Updating operator_ledger.md with notes/milestones (no cluster tables) is allowed without proof."""
        notes_content = """
# Operator Ledger
## Milestones
- [x] Step 1 finished
"""
        res = check_ledger_cluster_tables(
            "operator_ledger.md",
            notes_content,
            conv_id="test-ledger-notes",
            state_dir=self.workspace,
        )
        self.assertIsNone(res)

    def test_cli_hook_operator_ledger_contract(self):
        """Contract test: main() blocks unverified cluster table writes on operator_ledger.md."""
        import io
        from harness.hooks import anti_drift_hook

        cluster_content = """
| Node | Status | Quota |
| :--- | :--- | :--- |
| @laptop | ONLINE | 80% |
"""
        payload = {
            "conversationId": "cli-ledger-conv",
            "toolCall": {
                "name": "write_to_file",
                "args": {
                    "TargetFile": "/path/to/operator_ledger.md",
                    "CodeContent": cluster_content,
                },
            },
        }

        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.workspace)}):
            # 1. Unverified attempt is denied
            buf1 = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf1):
                anti_drift_hook.main()

            res1 = json.loads(buf1.getvalue().strip())
            self.assertEqual(res1["decision"], "deny")
            self.assertIn("[AGYIS ANTI-DRIFT] Gate", res1["reason"])

            # 2. Record proof via run_command toolCall
            proof_payload = {
                "conversationId": "cli-ledger-conv",
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "agyis checkpoint generate --json"},
                },
            }
            buf2 = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(proof_payload))), patch("sys.stdout", buf2):
                anti_drift_hook.main()

            # 3. Now write is allowed
            buf3 = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", buf3):
                anti_drift_hook.main()

            res3 = json.loads(buf3.getvalue().strip())
            self.assertEqual(res3["decision"], "allow")

    def test_subagent_invocation_marks_has_delegated_preserving_sticky_role_state(self):
        """invoke_subagent / swarm add / run_workflow record has_delegated=True without clobbering pinned role fields."""
        import io
        from harness.hooks import anti_drift_hook
        from harness.hooks.role_pinning import load_sticky_role_state, save_sticky_role_state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            state_root = root / "state"
            state_root.mkdir()

            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_root)}, clear=False):
                # 1. Pre-existing sticky role_state_<cid>.json retains pinned_role, role, source, etc.
                cid_existing = "11111111-1111-4111-8111-111111111111"
                cid_state_dir = state_root / "checkpoints" / cid_existing
                save_sticky_role_state(cid_state_dir, {
                    "conversation_id": cid_existing,
                    "checkpoint": 0,
                    "role": "flight_director",
                    "pinned_role": "flight_director",
                    "source": "explicit",
                    "sticky_origin": "explicit",
                    "agent_name": "coordinator",
                })

                for tool_call in (
                    {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Builder", "Prompt": "Do work"}},
                    {"name": "swarm", "args": {"action": "add", "name": "worker-1"}},
                    {"name": "run_workflow", "args": {"Description": "Fan out"}},
                ):
                    payload = {
                        "conversationId": cid_existing,
                        "workspacePaths": [str(ws)],
                        "toolCall": tool_call,
                    }
                    out_buf = io.StringIO()
                    with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", out_buf):
                        anti_drift_hook.main()
                    self.assertEqual(json.loads(out_buf.getvalue().strip())["decision"], "allow")

                    stored = load_sticky_role_state(cid_state_dir, cid_existing)
                    self.assertIsNotNone(stored)
                    self.assertTrue(stored.get("has_delegated"))
                    self.assertEqual(stored.get("role"), "flight_director")
                    self.assertEqual(stored.get("pinned_role"), "flight_director")
                    self.assertEqual(stored.get("source"), "explicit")
                    self.assertEqual(stored.get("sticky_origin"), "explicit")
                    self.assertEqual(stored.get("agent_name"), "coordinator")

                # 2. Fresh CID without pre-existing role_state creates minimal has_delegated record in workspace checkpoint dir
                cid_fresh = "22222222-2222-4222-8222-222222222222"
                payload_fresh = {
                    "conversationId": cid_fresh,
                    "workspacePaths": [str(ws)],
                    "toolCall": {"name": "swarm", "args": {"action": "add", "name": "worker-2"}},
                }
                out_fresh = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(payload_fresh))), patch("sys.stdout", out_fresh):
                    anti_drift_hook.main()
                fresh_dir = ws / ".agents" / "artifacts" / "checkpoints" / cid_fresh
                fresh_stored = load_sticky_role_state(fresh_dir, cid_fresh)
                self.assertEqual(
                    fresh_stored,
                    {
                        "conversation_id": cid_fresh,
                        "has_delegated": True,
                        "pinned_prompt_emitted": False,
                        "last_reanchor_step": None,
                    },
                )

                # 3. Non-spawning swarm status check must NOT set has_delegated
                cid_status = "33333333-3333-4333-8333-333333333333"
                payload_status = {
                    "conversationId": cid_status,
                    "workspacePaths": [str(ws)],
                    "toolCall": {"name": "swarm", "args": {"action": "status"}},
                }
                with patch("sys.stdin", io.StringIO(json.dumps(payload_status))), patch("sys.stdout", io.StringIO()):
                    anti_drift_hook.main()
                self.assertIsNone(load_sticky_role_state(ws / ".agents" / "artifacts" / "checkpoints" / cid_status, cid_status))
                self.assertIsNone(load_sticky_role_state(state_root / "checkpoints" / cid_status, cid_status))

    def test_read_stdin_payload_returns_none_on_empty_or_whitespace(self):
        """_read_stdin_payload returns strictly None (never False) for empty, whitespace, or non-dict stdin."""
        from harness.hooks import anti_drift_hook

        orig_stdin = sys.stdin
        try:
            for raw in ("", "   \n\t  ", '["list", "payload"]'):
                sys.stdin = io.StringIO(raw)
                self.assertIsNone(anti_drift_hook._read_stdin_payload())

            sys.stdin = io.StringIO('{"conversationId": "c1", "toolCall": {"name": "read_file"}}')
            parsed = anti_drift_hook._read_stdin_payload()
            self.assertIsInstance(parsed, dict)
            self.assertEqual(parsed["conversationId"], "c1")
        finally:
            sys.stdin = orig_stdin

    def test_dispatch_ipc_action_preserves_nonempty_block_result(self):
        """_dispatch_ipc_action returns stripped block dict rather than replacing truthy result with allow."""
        from harness.hooks import anti_drift_hook
        from harness.hooks.wire_compat import PRE_TOOL_WIRE_KEYS

        deny_payload = {
            "action": "check_auditor_write_block",
            "role": "auditor",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py", "CodeContent": "x = 1"},
            },
        }
        deny_res = anti_drift_hook._dispatch_ipc_action("check_auditor_write_block", deny_payload)
        self.assertIsInstance(deny_res, dict)
        self.assertEqual(deny_res["decision"], "deny")
        self.assertIn("Auditor Invariant", deny_res.get("reason", ""))
        self.assertTrue(set(deny_res.keys()).issubset(PRE_TOOL_WIRE_KEYS))

        allow_payload = {
            "action": "check_auditor_write_block",
            "role": "builder",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "src/app.py", "CodeContent": "x = 1"},
            },
        }
        allow_res = anti_drift_hook._dispatch_ipc_action("check_auditor_write_block", allow_payload)
        self.assertEqual(allow_res, {"decision": "allow"})

        reset_res = anti_drift_hook._dispatch_ipc_action(
            "reset_flight_director_edits",
            {"conversationId": "ipc-reset-conv"},
        )
        self.assertEqual(reset_res, {"status": "ok", "reset": True})
        self.assertIs(reset_res["reset"], True)

        self.assertIsNone(anti_drift_hook._dispatch_ipc_action("unknown_action", {}))

    def test_run_pre_tool_guards_blocks_plan_mode_and_returns_tuple(self):
        """_run_pre_tool_guards returns (deny_dict, None) when plan mode lock triggers."""
        from harness.hooks import anti_drift_hook

        payload = {
            "mode": "plan",
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "harness/core.py", "CodeContent": "x = 1"},
            },
        }
        early_block, fd_guard = anti_drift_hook._run_pre_tool_guards(payload, str(self.workspace))
        self.assertIsNotNone(early_block)
        self.assertEqual(early_block["decision"], "deny")
        self.assertIn("[AGYIS PLAN LOCK]", early_block["reason"])
        self.assertIsNone(fd_guard)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import io
from unittest import mock
from harness.hooks import anti_drift_hook, drift_guards
from harness.hooks.anti_drift_hook import (
    _extract_target_file,
    _is_mutating_shell_command,
    check_auditor_write_block,
    check_drift,
    check_flight_director_write_guard,
    check_ledger_cluster_tables,
    check_plan_mode_lock,
    reset_flight_director_edits,
)
from harness.hooks.fence_dispatch import _classify_dispatched_subagents
from harness.subagents.tool_registry import (
    BUILTIN_SUBAGENT_TYPES,
    CANONICAL_PLATFORM_TOOLS,
    LAZY_MCP_TOOLS,
    MAX_AGENT_TOOLS,
)

def _xt_isolated_env(state_dir: Path, **extra: str) -> dict[str, str]:
    home = str(state_dir.parent)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": home,
        "USERPROFILE": home,
        "AGYIS_HARNESS_STATE_DIR": str(state_dir),
    }
    env.update(extra)
    return env


class TestAntiDriftBrandingUnifiedAgyis(unittest.TestCase):
    """Unified [AGYIS ANTI-DRIFT] and guard prefix contracts."""

    def test_anti_drift_and_guard_prefixes(self) -> None:
        self.assertTrue(check_drift("b.py", {"a.py"}, strict=True)["reason"].startswith("[AGYIS ANTI-DRIFT] Gate:"))
        self.assertTrue(check_drift("b.py", {"a.py"}, strict=False)["reason"].startswith("[AGYIS ANTI-DRIFT] Notice:"))

        plan_deny = check_plan_mode_lock({"mode": "plan", "toolCall": {"name": "edit_file", "args": {"Path": "src/x.py"}}})
        self.assertIsNotNone(plan_deny)
        self.assertTrue(plan_deny["reason"].startswith("[AGYIS PLAN LOCK] (ADR-031):"))

        inv_deny = check_auditor_write_block({"role": "agyis_investigator", "toolCall": {"name": "edit_file", "args": {"Path": "src/x.py"}}})
        aud_deny = check_auditor_write_block({"role": "harness_auditor", "toolCall": {"name": "edit_file", "args": {"Path": "src/x.py"}}})
        cus_deny = check_auditor_write_block({"role": "agyis_custodian", "toolCall": {"name": "edit_file", "args": {"Path": "src/x.py"}}})
        pln_deny = check_auditor_write_block({"role": "agyis_planner", "toolCall": {"name": "edit_file", "args": {"Path": "src/x.py"}}})
        shl_deny = check_auditor_write_block({"role": "agyis_reviewer", "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf build"}}})
        self.assertTrue(inv_deny["reason"].startswith("[AGYIS WRITE GUARD] Investigator Invariant:"))
        self.assertTrue(aud_deny["reason"].startswith("[AGYIS WRITE GUARD] Auditor Invariant:"))
        self.assertTrue(cus_deny["reason"].startswith("[AGYIS WRITE GUARD] Custodian Invariant:"))
        self.assertTrue(pln_deny["reason"].startswith("[AGYIS WRITE GUARD] "))
        self.assertTrue(shl_deny["reason"].startswith("[AGYIS SHELL GUARD] "))

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": tmp, "AGYIS_STRICT_FLIGHT_DIRECTOR": "1"}):
                reset_flight_director_edits("fd-brand")
                for idx in range(4):
                    fd_res = check_flight_director_write_guard({
                        "role": "flight_director",
                        "conversation_id": "fd-brand",
                        "toolCall": {"name": "edit_file", "args": {"Path": f"src/m{idx}.py"}},
                    })
                self.assertIsNotNone(fd_res)
                self.assertTrue(fd_res["reason"].startswith("[AGYIS FLIGHT DIRECTOR] Advisory:"))
                reset_flight_director_edits("fd-brand")

            ledger_deny = check_ledger_cluster_tables(
                "operator_ledger.md",
                "| Node | Hardware Role | Status |\n| :--- | :--- | :--- |\n| @desktop | Anchor | ACTIVE |\n",
                conv_id="ledger-brand",
                state_dir=Path(tmp),
            )
            self.assertIsNotNone(ledger_deny)
            self.assertTrue(ledger_deny["reason"].startswith("[AGYIS ANTI-DRIFT] Gate:"))



class TestAntiDrift239PlanTasksAndIdeLock(unittest.TestCase):
    """2.39.0 plan.json tasks/threads, tool registry, and IDE plan mode lock."""

    def test_239_plan_tasks_threads_tool_registry_and_ide_plan_lock(self) -> None:
        # 1. plan.json tasks/threads detection in _classify_dispatched_subagents
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            brain = root / "brain"
            for key in ("tasks", "threads"):
                cid = f"33333333-3333-4333-8333-{key:0>12}"[:36]
                pdir = brain / cid / ".system_generated" / "swarm"
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "plan.json").write_text(json.dumps({key: [{"id": "item-1"}]}), encoding="utf-8")
                mode = _classify_dispatched_subagents(ws, {"conversationId": cid}, conv_id=cid, brain_dir=brain)
                self.assertEqual(mode, "native", f"Expected plan.json '{key}' to classify as native")

        # 2. tool_registry 2.39.0 constants
        self.assertLessEqual(len(CANONICAL_PLATFORM_TOOLS), MAX_AGENT_TOOLS)
        self.assertEqual(set(LAZY_MCP_TOOLS), {"call_mcp_tool", "list_resources", "read_resource"})
        self.assertIn("image-generator", BUILTIN_SUBAGENT_TYPES)

        # 3. check_plan_mode_lock skips IDE sessions so they do not prompt for exit_plan_mode
        ide_payload = {
            "mode": "plan",
            "client_surface": "ide",
            "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}},
        }
        self.assertIsNone(check_plan_mode_lock(ide_payload))

        with patch.dict(os.environ, {"ANTIGRAVITY_CLIENT_SURFACE": "ide"}):
            self.assertIsNone(
                check_plan_mode_lock({"mode": "plan", "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}}})
            )

        cli_payload = {
            "mode": "plan",
            "client_surface": "cli",
            "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}},
        }
        cli_block = check_plan_mode_lock(cli_payload)
        self.assertIsNotNone(cli_block)
        assert cli_block is not None
        self.assertEqual(cli_block["decision"], "deny")



class TestAntiDriftUppercaseAndQ5ShellGuards(unittest.TestCase):
    """Uppercase Path args and Q5 read-only shell guard contracts."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_anti_drift_uppercase_path_and_plan_mode_lock(self) -> None:
        payload = {
            "mode": "plan",
            "toolCall": {
                "name": "write_file",
                "args": {"Path": "/workspace/src/main.py", "Content": "print('hello')"},
            },
        }
        self.assertEqual(_extract_target_file(payload), "/workspace/src/main.py")
        decision = check_plan_mode_lock(payload)
        self.assertIsNotNone(decision)
        self.assertEqual(decision["decision"], "deny")


    def test_q5_read_only_shell_guard_denials(self) -> None:
        mutating_commands = [
            "rm -rf build/",
            "mkdir -p dist",
            "touch foo.txt",
            "sed -i 's/a/b/g' file.txt",
            "git reset --hard HEAD~1",
            "cat foo > harness/bar.py",
            'echo evil > "harness/evil.py"',
            "echo evil > /tmp/../harness/evil.py",
            "echo 1 >> output.txt",
            "python3 -c \"import os; open('test.txt', 'w').write('x')\"",
            "node -e \"const fs = require('fs'); fs.writeFileSync('a.txt', 'b')\"",
        ]
        for cmd in mutating_commands:
            with self.subTest(cmd=cmd):
                self.assertTrue(_is_mutating_shell_command(cmd, allow_scratch=False))
                payload = {
                    "role": "agyis_reviewer",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                }
                block = check_auditor_write_block(payload)
                self.assertIsNotNone(block)
                self.assertEqual(block["decision"], "deny")


    def test_q5_read_only_shell_guard_safe_commands_allowed(self) -> None:
        safe_commands = [
            'rg "mkdir" harness/',
            'git log --grep="rm"',
            "git diff main",
            'echo "1 > 0"',
            "python3 -m harness.cli test",
            "pytest tests/ 2>&1 >/dev/null",
            "cat /dev/null > /tmp/test.log",
            'echo hi > "/tmp/safe.log"',
            "echo test > .agents/artifacts/report.md",
        ]
        for cmd in safe_commands:
            with self.subTest(cmd=cmd):
                self.assertFalse(_is_mutating_shell_command(cmd, allow_scratch=False))
                payload = {
                    "role": "agyis_reviewer",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                }
                self.assertIsNone(check_auditor_write_block(payload))


    def test_q5_investigator_scratch_allowance(self) -> None:
        scratch_cmd = "python3 scratch/repro.py > scratch/out.txt"
        self.assertFalse(_is_mutating_shell_command(scratch_cmd, allow_scratch=True))
        self.assertTrue(_is_mutating_shell_command(scratch_cmd, allow_scratch=False))

        payload = {
            "role": "agyis_investigator",
            "toolCall": {"name": "run_command", "args": {"CommandLine": scratch_cmd}},
        }
        self.assertIsNone(check_auditor_write_block(payload))


    def test_q5_custodian_commit_gate_exception(self) -> None:
        payload_git = {
            "role": "agyis_custodian",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git add -A && git commit -m 'test'"}},
        }
        self.assertIsNone(check_auditor_write_block(payload_git))

        payload_write = {
            "role": "agyis_custodian",
            "toolCall": {"name": "write_file", "args": {"Path": "/src/app.py", "Content": "code"}},
        }
        block = check_auditor_write_block(payload_write)
        self.assertIsNotNone(block)
        self.assertEqual(block["decision"], "deny")



class TestDriftGuardsCrosstalkAdvisoryOnly(unittest.TestCase):
    """D6 advisory-only crosstalk role guard and subagents=False checks."""

    def test_drift_guards_subagents_false_and_auditor_crosstalk_are_advisory_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir()
            with mock.patch.dict(os.environ, _xt_isolated_env(state_dir), clear=True):
                auditor_xt = {
                    "conversationId": "cid-drift-1",
                    "role": "agyis_auditor",
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": "curl -s http://127.0.0.1:42/exa.language_server_pb.ConversationService/CreateConversation -d '{}'"},
                    },
                }
                err_buf = io.StringIO()
                out_buf = io.StringIO()
                with mock.patch("sys.stdin", io.StringIO(json.dumps(auditor_xt))), mock.patch("sys.stdout", out_buf), mock.patch("sys.stderr", err_buf):
                    anti_drift_hook.main()
                resp = json.loads(out_buf.getvalue())
                self.assertEqual(resp["decision"], "allow")
                self.assertIn("AGYIS CROSSTALK ROLE ADVISORY", resp.get("reason", ""))
                self.assertIn("AGYIS CROSSTALK ROLE ADVISORY", err_buf.getvalue())

                subagents_false_payload = {
                    "conversationId": "cid-drift-2",
                    "subagents": False,
                    "role": "custom_worker",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis crosstalk handoff --to cid-2"}},
                }
                res_sf = drift_guards.check_auditor_write_block(subagents_false_payload)
                self.assertIsNotNone(res_sf)
                self.assertEqual(res_sf["decision"], "allow")

                coord_xt = {
                    "conversationId": "cid-coord-1",
                    "role": "agyis_coordinator",
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "agyis crosstalk handoff --to cid-2"}},
                }
                self.assertIsNone(drift_guards.check_crosstalk_role_guard(coord_xt))

                auditor_write = {
                    "conversationId": "cid-drift-3",
                    "role": "agyis_auditor",
                    "toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/app.py"}},
                }
                self.assertEqual(drift_guards.check_auditor_write_block(auditor_write)["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
