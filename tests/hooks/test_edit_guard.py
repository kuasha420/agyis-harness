# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for harness/hooks/edit_guard.py (v2.2 Wave 1 & #57 Probe 1)."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from harness.hooks import edit_guard as eg
from harness.hooks.wire_compat import drain_pending_advisories
from harness.policy.models import AgyisPolicy, EditGuardPolicy
from tests._ci_timing import ci_budget


class TestEditGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _post_payload(
        self,
        path: Path,
        *,
        tool_name: str = "edit_file",
        extra_args: dict | None = None,
        error: str = "",
        result: str = "Made 1 replacement.",
        conv_id: str = "cid-edit-guard",
    ) -> dict:
        args = {"Path": str(path)}
        if extra_args:
            args.update(extra_args)
        return {
            "hookEventName": "PostToolUse",
            "conversationId": conv_id,
            "workspacePaths": [str(self.root)],
            "toolCall": {"name": tool_name, "args": args},
            "result": result,
            "error": error,
        }

    def test_zero_tokens_on_valid_syntax_across_extensions(self) -> None:
        self.assertEqual(eg.SUBPROCESS_TIMEOUT_S, 1.5 if sys.platform == "win32" else 0.15)
        samples = {
            "ok.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
            "ok.json": '{"enabled": true, "count": 3}\n',
            "ok.toml": 'schema_version = 2\n[edit_guard]\nenabled = true\n',
            "ok.xml": '<root><item id="1">hello</item></root>\n',
            "ok.svg": '<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>\n',
            "ok.sh": "#!/usr/bin/env bash\necho ok\n",
            "notes.md": "# Unchecked markdown\n{{{ broken looking text\n",
        }
        policy = AgyisPolicy()
        for fname, content in samples.items():
            target = self.root / fname
            target.write_text(content, encoding="utf-8")
            with self.subTest(file=fname):
                res = eg.evaluate_edit_guard(
                    self._post_payload(target, tool_name="write_file"),
                    policy=policy,
                    state_dir=self.state_dir,
                )
                self.assertEqual(res, {})

    def test_syntax_errors_detected_on_py_json_toml_xml_and_sh(self) -> None:
        broken_samples = {
            "bad.py": "def broken(x:\n    return x\n",
            "bad.json": '{\n  "a": 1,\n}\n',
            "bad.toml": '[edit_guard\nenabled = true\n',
            "bad.xml": "<root>\n  <unclosed>\n</root>\n",
            "bad.svg": "<svg><g></svg>\n",
        }
        if shutil.which("bash"):
            broken_samples["bad.sh"] = "#!/usr/bin/env bash\nif [ 1 -eq 1 ]; then\n  echo hi\n"

        policy = AgyisPolicy()
        for fname, content in broken_samples.items():
            target = self.root / fname
            target.write_text(content, encoding="utf-8")
            with self.subTest(file=fname):
                res = eg.evaluate_edit_guard(
                    self._post_payload(target, result="Updated file."),
                    policy=policy,
                    state_dir=self.state_dir,
                )
                self.assertIn("overwriteResult", res)
                body = res["overwriteResult"]
                self.assertTrue(body.startswith("Updated file."))
                self.assertIn("[AGYIS:SYNTAX_ERR ", body)
                self.assertIn(f"path={target}", body)
                self.assertIn("line=", body)
                err_section = body.split("\n\n", 1)[1]
                err_lines = err_section.splitlines()
                self.assertGreaterEqual(len(err_lines), 3)
                self.assertLessEqual(len(err_lines), 6)

    def test_opportunistic_ruff_and_node_timeout_fail_open(self) -> None:
        py_file = self.root / "undef.py"
        py_file.write_text("x = unknown_name\n", encoding="utf-8")
        fake_proc = subprocess.CompletedProcess(
            args=["ruff"],
            returncode=1,
            stdout=f"{py_file}:1:5: F821 Undefined name `unknown_name`\n",
            stderr="",
        )
        with patch("harness.hooks.edit_guard.shutil.which", return_value="/usr/bin/ruff"), \
             patch("harness.hooks.edit_guard.subprocess.run", return_value=fake_proc):
            res = eg.evaluate_edit_guard(self._post_payload(py_file), policy=AgyisPolicy())
        self.assertIn("overwriteResult", res)
        self.assertIn("F821", res["overwriteResult"])

        js_file = self.root / "bad.mjs"
        js_file.write_text("function f( {\n", encoding="utf-8")
        with patch("harness.hooks.edit_guard.shutil.which", return_value="/usr/bin/node"), \
             patch("harness.hooks.edit_guard.subprocess.run", side_effect=subprocess.TimeoutExpired("node", 0.15)):
            res_to = eg.evaluate_edit_guard(self._post_payload(js_file), policy=AgyisPolicy())
        self.assertEqual(res_to, {})

    def test_policy_toggles_disable_syntax_check_and_fuzzy_recovery(self) -> None:
        bad_py = self.root / "broken.py"
        bad_py.write_text("def x(:\n", encoding="utf-8")
        disabled = AgyisPolicy(edit_guard=EditGuardPolicy(enabled=False))
        self.assertEqual(eg.evaluate_edit_guard(self._post_payload(bad_py), policy=disabled), {})

        no_syntax = AgyisPolicy(edit_guard=EditGuardPolicy(enabled=True, syntax_check_on_pass=False))
        self.assertEqual(eg.evaluate_edit_guard(self._post_payload(bad_py), policy=no_syntax), {})

        # Policy loaded directly from .agyis/policy.toml
        (self.root / ".agyis").mkdir()
        (self.root / ".agyis" / "policy.toml").write_text(
            "schema_version = 2\n[edit_guard]\nenabled = true\nsyntax_check_on_pass = false\n",
            encoding="utf-8",
        )
        self.assertEqual(eg.evaluate_edit_guard(self._post_payload(bad_py)), {})

    def test_mismatch_failure_enqueues_fuzzy_disk_snippet_and_returns_empty_dict(self) -> None:
        src = self.root / "calculator.py"
        lines = [f"# header line {i}" for i in range(1, 20)] + [
            "def compute_invoice_total(items, tax_rate=0.1):",
            "    subtotal = sum(item.unit_price * item.qty for item in items)",
            "    return round(subtotal * (1.0 + tax_rate), 2)",
        ] + [f"# footer line {i}" for i in range(1, 20)]
        src.write_text("\n".join(lines) + "\n", encoding="utf-8")

        stale_target = (
            "def compute_invoice_total(items, tax_rate=0.1):\n"
            "    subtotal = sum(item.price * item.quantity for item in items)\n"
            "    return round(subtotal * (1.0 + tax_rate), 2)"
        )
        cid = "cid-mismatch"
        t0 = time.perf_counter()
        res = eg.evaluate_edit_guard(
            self._post_payload(
                src,
                tool_name="edit_file",
                extra_args={"Target": stale_target, "Replacement": "pass"},
                error="Target not found in file",
                result="",
                conv_id=cid,
            ),
            policy=AgyisPolicy(),
            state_dir=self.state_dir,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        budget_ms = ci_budget(50.0, ci_multiplier=5.0)
        self.assertLess(elapsed_ms, budget_ms)
        # Probe 1 (#57): NEVER return overwriteResult on error != ""
        self.assertEqual(res, {})

        advisories = drain_pending_advisories(cid, state_dir=self.state_dir)
        self.assertEqual(len(advisories), 1)
        hint = advisories[0]
        self.assertLessEqual(len(hint), eg.MAX_EDIT_HINT_CHARS)
        self.assertIn("[AGYIS:EDIT_HINT ", hint)
        self.assertIn("lines=L17-L25]", hint)
        self.assertIn("21:     subtotal = sum(item.unit_price * item.qty for item in items)", hint)

    def test_mismatch_supports_target_content_4b_snake_case_and_caps_size(self) -> None:
        src = self.root / "wide.py"
        src.write_text(
            "\n".join(f"LINE_{i:03d} = '" + ("v" * 180) + "'" for i in range(1, 25)) + "\n",
            encoding="utf-8",
        )
        # Surface 4B snake_case post_tool_execution payload with replace_file_content + TargetContent
        payload_4b = {
            "hook_event": "post_tool_execution",
            "environment_id": "env_4b_edit",
            "tool_name": "replace_file_content",
            "tool_input": {
                "TargetFile": str(src),
                "TargetContent": "LINE_010 = '" + ("v" * 170) + "X'",
            },
            "error": "TargetContent mismatch",
        }
        res = eg.evaluate_edit_guard(payload_4b, policy=AgyisPolicy(), state_dir=self.state_dir)
        self.assertEqual(res, {})
        advs = drain_pending_advisories("env_4b_edit", state_dir=self.state_dir)
        self.assertEqual(len(advs), 1)
        self.assertLessEqual(len(advs[0]), eg.MAX_EDIT_HINT_CHARS)
        self.assertIn("LINE_010", advs[0])

        # Oversized file (>512KB) skips fuzzy search cleanly
        huge = self.root / "huge.py"
        huge.write_text("x = 1\n" * 100_000, encoding="utf-8")
        self.assertGreater(huge.stat().st_size, eg.MAX_FUZZY_FILE_BYTES)
        res_huge = eg.evaluate_edit_guard(
            self._post_payload(huge, extra_args={"Target": "y = 2"}, error="Target not found", conv_id="cid-huge"),
            policy=AgyisPolicy(),
            state_dir=self.state_dir,
        )
        self.assertEqual(res_huge, {})
        self.assertEqual(drain_pending_advisories("cid-huge", state_dir=self.state_dir), [])

    def test_large_file_anchor_prefilter_and_multi_edits_mismatch(self) -> None:
        src = self.root / "large_mod.py"
        body_lines = [f"def helper_{i}(x):\n    return x + {i}" for i in range(250)]
        body_lines[210] = "def calculate_settlement_fee(principal, bps):\n    return round(principal * bps / 10000.0, 4)"
        src.write_text("\n".join(body_lines) + "\n", encoding="utf-8")

        cid = "cid-large-fuzzy"
        t0 = time.perf_counter()
        res = eg.evaluate_edit_guard(
            self._post_payload(
                src,
                tool_name="edit_file",
                extra_args={
                    "Edits": [
                        {
                            "Target": "def calculate_settlement_fee(principal, bps):\n    return round(principal * bps / 1000.0, 4)",
                            "Replacement": "pass",
                        }
                    ]
                },
                error="Edit 1 target not found",
                conv_id=cid,
            ),
            policy=AgyisPolicy(),
            state_dir=self.state_dir,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(res, {})
        budget_ms = ci_budget(50.0, ci_multiplier=5.0)
        self.assertLess(elapsed_ms, budget_ms)
        advs = drain_pending_advisories(cid, state_dir=self.state_dir)
        self.assertEqual(len(advs), 1)
        self.assertIn("calculate_settlement_fee", advs[0])
        self.assertIn("10000.0", advs[0])
        self.assertIn("AST-folded", advs[0])
        self.assertIn("StartLine=", advs[0])
        self.assertLessEqual(len(advs[0]), eg.MAX_EDIT_HINT_CHARS)

    def test_main_fail_open_on_invalid_stdin(self) -> None:
        for bad in ("", "{not json", "[]"):
            with patch("sys.stdin", io.StringIO(bad)), patch("sys.stdout", new_callable=io.StringIO) as out:
                eg.main()
            self.assertEqual(json.loads(out.getvalue().strip()), {})


if __name__ == "__main__":
    unittest.main()
