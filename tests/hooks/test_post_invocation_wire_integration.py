# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""End-to-end wire integration tests for PostInvocation, CLI wiring, and Wave 5 parity."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from harness import cli
from harness.hooks import runner
from harness.hooks.wire_compat import POST_INVOCATION_WIRE_KEYS
from harness.re.knowledge import ensure_schema_v2
from harness.re.scaffold import init_dirtyroom_db
from harness.runtime.hygiene_checks import _get_hook_module_resolver

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestPostInvocationWireIntegration(unittest.TestCase):
    def test_hooks_json_registers_post_invocation_block(self) -> None:
        hooks_path = REPO_ROOT / "harness" / "hooks" / "hooks.json"
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("agyis-post-invocation", data)
        post_list = data["agyis-post-invocation"]["PostInvocation"]
        self.assertIsInstance(post_list, list)
        self.assertEqual(len(post_list), 1)
        self.assertEqual(post_list[0]["type"], "command")
        self.assertIn("post-invocation", post_list[0]["command"])
        self.assertEqual(POST_INVOCATION_WIRE_KEYS, frozenset({"injectSteps", "terminationBehavior"}))

    def test_runner_context_precedence_and_fail_open_output(self) -> None:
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
            with mock.patch.dict(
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
        with mock.patch("harness.hooks.runner.importlib.import_module", side_effect=RuntimeError("boom")):
            with contextlib.redirect_stdout(err_out), contextlib.redirect_stderr(err_stderr):
                rc = runner.run_hook("post-invocation", "{}")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(err_out.getvalue().strip()), {"injectSteps": [], "terminationBehavior": ""})

    def test_hygiene_resolver_knows_post_invocation(self) -> None:
        resolver = _get_hook_module_resolver()
        self.assertEqual(resolver("post-invocation"), "harness.hooks.post_invocation_hook")

    def test_cli_dispatch_automation_workflow_audit_score_and_re_summarize(self) -> None:
        # agyis automation list --json
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["automation", "list", "--json"])
        self.assertEqual(rc, 0)
        auto_data = json.loads(buf.getvalue())
        self.assertTrue(auto_data["success"])
        self.assertEqual(auto_data["count"], 3)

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
            with mock.patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(dr)}, clear=False):
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(["re", "summarize", "0x401000", "--binary", "app.elf", "--json"])
            self.assertEqual(rc, 0)
            sum_data = json.loads(buf.getvalue())
            self.assertTrue(sum_data["cached"])
            self.assertEqual(sum_data["symbol_name"], "fn_cached")


if __name__ == "__main__":
    unittest.main()
