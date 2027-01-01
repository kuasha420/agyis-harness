# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Wave 6C zero-token Regent status & MCP pruning milestone strips."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.pre_invocation_hook import (
    MCP_MILESTONE_BUCKET_BYTES,
    _build_mcp_savings_milestone_strip,
    evaluate_pre_invocation,
)
from harness.hooks.session_start_hook import (
    _build_regent_session_strip,
    evaluate_session_start,
)
from harness.hooks.wire_compat import (
    build_user_only_strip_step,
    format_regent_status_strip,
    read_mcp_pruner_totals,
)


def _create_dirtyroom_v2(ws: Path, *, named: int = 2, open_unk: int = 1, resolved_unk: int = 1) -> Path:
    db_path = ws / ".dirtyroom" / "dirtyroom.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE annotations (id INTEGER PRIMARY KEY, binary_name TEXT, va INTEGER, symbol_name TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE unknowns (id TEXT PRIMARY KEY, binary_name TEXT, va INTEGER, question TEXT, status TEXT, updated_at TEXT)"
        )
        for i in range(named):
            conn.execute(
                "INSERT INTO annotations (binary_name, va, symbol_name, updated_at) VALUES (?, ?, ?, ?)",
                ("app.bin", 0x1000 + i, f"fn_{i}", "2026-01-01T00:00:00Z"),
            )
        # Blank symbol_name should NOT be counted as named.
        conn.execute(
            "INSERT INTO annotations (binary_name, va, symbol_name, updated_at) VALUES (?, ?, ?, ?)",
            ("app.bin", 0x2000, "   ", "2026-01-01T00:00:00Z"),
        )
        for i in range(open_unk):
            conn.execute(
                "INSERT INTO unknowns (id, binary_name, va, question, status, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (f"u-open-{i}", "app.bin", 0x3000 + i, "why?", "open", "2026-01-01T00:00:00Z"),
            )
        for i in range(resolved_unk):
            conn.execute(
                "INSERT INTO unknowns (id, binary_name, va, question, status, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (f"u-res-{i}", "app.bin", 0x4000 + i, "done?", "resolved", "2026-01-01T00:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _append_metric(state_dir: Path, *, saved: int, orig: int, spill_avoided: bool = False) -> Path:
    path = state_dir / "mcp_pruner_metrics.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "cid": "root-1",
        "saved_chars": saved,
        "orig_chars": orig,
        "spill_avoided": spill_avoided,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return path


class TestZeroTokenRegentUX(unittest.TestCase):
    def test_build_user_only_strip_step_zero_token_invariant(self) -> None:
        self.assertIsNone(build_user_only_strip_step(""))
        self.assertIsNone(build_user_only_strip_step("   \n  "))
        step = build_user_only_strip_step("  > **Agyis Regent** · ok  ", metadata={"kind": "strip"})
        self.assertIsNotNone(step)
        assert step is not None
        inner = step["systemMessage"]
        self.assertEqual(inner["systemMessage"], "")
        self.assertEqual(inner["metadata"]["user_markdown"], "> **Agyis Regent** · ok")
        self.assertEqual(inner["metadata"]["kind"], "strip")

    def test_format_regent_status_strip_desktop_vs_cli(self) -> None:
        self.assertEqual(format_regent_status_strip(), "")
        desktop = format_regent_status_strip(
            mcp_saved_bytes=10_240,
            mcp_saved_pct=50.0,
            spills_prevented=2,
            re_named_count=3,
            re_open_unknowns=1,
            automation_id="nightly-audit_01",
            surface="desktop",
        )
        self.assertIn("[Regent Cockpit](customization://agyis-harness)", desktop)
        self.assertIn('<automation-card sidecar-id="nightly-audit_01"></automation-card>', desktop)
        self.assertIn("10.0 KiB", desktop)
        self.assertIn("`2` spill(s) prevented", desktop)
        self.assertIn("RE Overlay: `3` named · `1` open unknown(s)", desktop)

        cli = format_regent_status_strip(
            mcp_saved_bytes=5_120,
            mcp_saved_pct=25.0,
            automation_id="nightly-audit_01",
            surface="cli",
        )
        self.assertNotIn("customization://", cli)
        self.assertNotIn("<automation-card", cli)
        self.assertIn("Regent Cockpit", cli)

    def test_format_regent_status_strip_sanitizes_automation_id(self) -> None:
        desktop = format_regent_status_strip(
            re_named_count=1,
            automation_id='bad"id<script>ok-1',
            surface="desktop",
        )
        self.assertIn('<automation-card sidecar-id="badidscriptok-1"></automation-card>', desktop)

    def test_session_start_one_shot_and_child_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            state = root / "state"
            ws.mkdir()
            state.mkdir()
            _create_dirtyroom_v2(ws, named=2, open_unk=1, resolved_unk=1)
            _append_metric(state, saved=4096, orig=8192, spill_avoided=True)

            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state), "AGYIS_UX_SURFACE": "desktop"}):
                # Child subagent suppressed
                self.assertIsNone(_build_regent_session_strip("child-1", ws, state, is_child=True))
                # Root emits once with zero systemMessage
                first = _build_regent_session_strip("root-1", ws, state, is_child=False)
                self.assertIsNotNone(first)
                assert first is not None
                self.assertEqual(first["systemMessage"]["systemMessage"], "")
                md = first["systemMessage"]["metadata"]["user_markdown"]
                self.assertIn("RE Overlay: `2` named · `1` open unknown(s)", md)
                self.assertIn("4.0 KiB", md)
                self.assertTrue((state / ".regent_strip_root-1.json").is_file())
                # Second call is deduped
                self.assertIsNone(_build_regent_session_strip("root-1", ws, state, is_child=False))

                # End-to-end SessionStart integration
                res = evaluate_session_start(
                    {"hookEventName": "SessionStart", "conversationId": "root-2", "workspace": str(ws)},
                    workspace_dir=ws,
                )
                regent_steps = [
                    s for s in res["injectSteps"]
                    if s["systemMessage"]["systemMessage"] == ""
                    and "Agyis Regent" in s["systemMessage"]["metadata"].get("user_markdown", "")
                ]
                self.assertEqual(len(regent_steps), 1)

    def test_pre_invocation_mcp_milestone_buckets_and_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir()

            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state), "AGYIS_UX_SURFACE": "desktop"}):
                # Below 50 KiB bucket -> no strip
                _append_metric(state, saved=20_000, orig=40_000)
                self.assertIsNone(_build_mcp_savings_milestone_strip("cid-m", state, is_subagent=False))

                # Cross 50 KiB bucket -> emits once
                _append_metric(state, saved=MCP_MILESTONE_BUCKET_BYTES, orig=100_000, spill_avoided=True)
                # Child subagent suppressed
                self.assertIsNone(_build_mcp_savings_milestone_strip("cid-m", state, is_subagent=True))
                step1 = _build_mcp_savings_milestone_strip("cid-m", state, is_subagent=False)
                self.assertIsNotNone(step1)
                assert step1 is not None
                self.assertEqual(step1["systemMessage"]["systemMessage"], "")
                self.assertTrue((state / ".regent_mcp_milestone_cid-m.json").is_file())
                # Same bucket -> deduped
                self.assertIsNone(_build_mcp_savings_milestone_strip("cid-m", state, is_subagent=False))

                # Cross 100 KiB bucket -> emits again
                _append_metric(state, saved=MCP_MILESTONE_BUCKET_BYTES, orig=100_000)
                step2 = _build_mcp_savings_milestone_strip("cid-m", state, is_subagent=False)
                self.assertIsNotNone(step2)
                assert step2 is not None
                self.assertEqual(step2["systemMessage"]["systemMessage"], "")

                # End-to-end PreInvocation integration for a fresh CID
                res = evaluate_pre_invocation(
                    {"hookEventName": "PreInvocation", "conversationId": "cid-e2e", "prompt": "hi"},
                )
                milestones = [
                    s for s in res["injectSteps"]
                    if s["systemMessage"]["systemMessage"] == ""
                    and "MCP pruned" in s["systemMessage"]["metadata"].get("user_markdown", "")
                ]
                self.assertEqual(len(milestones), 1)

    def test_fail_open_missing_and_corrupt_db_or_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            state = root / "state"
            ws.mkdir()
            state.mkdir()

            # Missing DB & JSONL
            self.assertEqual(read_mcp_pruner_totals(state_dir=state), (0, 0, 0))
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state)}):
                self.assertIsNone(_build_regent_session_strip("cid-f", ws, state))
                self.assertIsNone(_build_mcp_savings_milestone_strip("cid-f", state))

            # Corrupt DB & mixed corrupt/valid JSONL
            db_path = ws / ".dirtyroom" / "dirtyroom.db"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.write_bytes(b"not a sqlite database")
            metrics = state / "mcp_pruner_metrics.jsonl"
            metrics.write_text(
                "{bad json\n"
                '["not", "a", "dict"]\n'
                '{"saved_chars": "nope", "orig_chars": 100}\n'
                '{"saved_chars": 2048, "orig_chars": 4096, "spill_avoided": true}\n',
                encoding="utf-8",
            )
            self.assertEqual(read_mcp_pruner_totals(state_dir=state), (2048, 4096, 1))
            with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state), "AGYIS_UX_SURFACE": "cli"}):
                step = _build_regent_session_strip("cid-corrupt", ws, state)
                self.assertIsNotNone(step)
                assert step is not None
                self.assertEqual(step["systemMessage"]["systemMessage"], "")
                self.assertIn("2.0 KiB", step["systemMessage"]["metadata"]["user_markdown"])


if __name__ == "__main__":
    unittest.main()
