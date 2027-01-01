# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for reverse-chronological, checkpoint-bounded pagination in `app_load_trajectory`."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict
import unittest

import pytest

from harness.gui.mcp_app import MCPAppServer

pytestmark = pytest.mark.unit


def _write_checkpointed_brain(root: Path, convo_id: str = "convo-cp-1") -> Path:
    """Writes a 9-step transcript partitioned into 3 checkpoints: [0..2], [3..5], [6..8]."""
    brain_dir = root / "brain"
    logs_dir = brain_dir / convo_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for idx in range(9):
        is_cp = idx in (3, 6)
        rows.append(json.dumps({
            "step_index": idx,
            "type": "CHECKPOINT" if is_cp else "ASSISTANT",
            "text": f"cp-{idx}" if is_cp else f"step-{idx}",
            "content": f"Summary at {idx}" if is_cp else f"step-{idx}",
            "input_tokens": 100,
            "output_tokens": 20,
        }))
    (logs_dir / "transcript.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return brain_dir


class _IsolatedStateEnv:
    def __init__(self, state_dir: Path) -> None:
        self._state_dir = state_dir
        self._saved: Dict[str, str | None] = {}

    def __enter__(self) -> _IsolatedStateEnv:
        for key in ("AGYIS_HARNESS_STATE_DIR", "AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP", "AGYIS_RELEASE_CHANNEL"):
            self._saved[key] = os.environ.get(key)
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self._state_dir)
        os.environ["AGYIS_FEATURE_INTERACTIVE_COCKPIT_MCP"] = "1"
        os.environ["AGYIS_RELEASE_CHANNEL"] = "stable"
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for key, val in self._saved.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val


class TestMCPAppReverseCheckpointPagination(unittest.TestCase):
    """Contract tests for `order`, `checkpoint_index`, and `latest_checkpoint_only`."""

    def _call_load(self, server: MCPAppServer, args: Dict[str, Any]) -> Dict[str, Any]:
        resp = server.handle_message({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "app_load_trajectory", "arguments": args},
        })
        assert resp is not None
        return resp["result"]

    def test_schema_and_default_backwards_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir = root / "ws"
            ws_dir.mkdir()
            brain_dir = _write_checkpointed_brain(root)
            with _IsolatedStateEnv(root / "state"):
                srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=root / "state")
                tools_resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                assert tools_resp is not None
                tool_map = {t["name"]: t for t in tools_resp["result"]["tools"]}
                props = tool_map["app_load_trajectory"]["inputSchema"]["properties"]
                self.assertEqual(props["order"]["enum"], ["asc", "desc"])
                self.assertEqual(props["order"]["default"], "asc")
                self.assertEqual(props["checkpoint_index"]["type"], "integer")
                self.assertIs(props["latest_checkpoint_only"]["default"], False)

                res = self._call_load(srv, {"cid": "convo-cp-1"})
                self.assertNotIn("isError", res)
                sc = res["structuredContent"]
                self.assertEqual([s["step_index"] for s in sc["steps"]], list(range(9)))
                self.assertEqual(sc["order"], "asc")
                self.assertEqual((sc["window_start_index"], sc["window_end_index"]), (0, 8))
                self.assertEqual(sc["window_total_steps"], 9)
                self.assertIsNone(sc["loaded_checkpoint_index"])
                self.assertFalse(sc["has_earlier_checkpoint"])
                self.assertIsNone(sc["prev_checkpoint_index"])

    def test_latest_checkpoint_only_desc_and_explicit_paging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir = root / "ws"
            ws_dir.mkdir()
            brain_dir = _write_checkpointed_brain(root)
            with _IsolatedStateEnv(root / "state"):
                srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=root / "state")

                # Latest checkpoint (index 2: steps 6..8) in desc order, page 1 (2 steps)
                res_p1 = self._call_load(srv, {
                    "cid": "convo-cp-1",
                    "order": "desc",
                    "latest_checkpoint_only": True,
                    "step_offset": 0,
                    "step_limit": 2,
                })
                sc1 = res_p1["structuredContent"]
                self.assertEqual([s["step_index"] for s in sc1["steps"]], [8, 7])
                self.assertEqual(sc1["order"], "desc")
                self.assertEqual((sc1["window_start_index"], sc1["window_end_index"]), (6, 8))
                self.assertEqual(sc1["window_total_steps"], 3)
                self.assertEqual(sc1["total_steps"], 9)
                self.assertEqual(sc1["loaded_checkpoint_index"], 2)
                self.assertTrue(sc1["has_earlier_checkpoint"])
                self.assertEqual(sc1["prev_checkpoint_index"], 1)
                self.assertTrue(sc1["has_more"])
                self.assertEqual(sc1["next_offset"], 2)

                # Page 2 of latest checkpoint
                res_p2 = self._call_load(srv, {
                    "cid": "convo-cp-1",
                    "order": "desc",
                    "latest_checkpoint_only": True,
                    "step_offset": 2,
                    "step_limit": 2,
                })
                sc2 = res_p2["structuredContent"]
                self.assertEqual([s["step_index"] for s in sc2["steps"]], [6])
                self.assertFalse(sc2["has_more"])
                self.assertEqual(sc2["next_offset"], 3)

                # Explicit older checkpoint_index=0 (steps 0..2) in desc order
                res_cp0 = self._call_load(srv, {
                    "cid": "convo-cp-1",
                    "order": "desc",
                    "checkpoint_index": 0,
                    "latest_checkpoint_only": True,
                })
                sc0 = res_cp0["structuredContent"]
                self.assertEqual([s["step_index"] for s in sc0["steps"]], [2, 1, 0])
                self.assertEqual(sc0["loaded_checkpoint_index"], 0)
                self.assertFalse(sc0["has_earlier_checkpoint"])
                self.assertIsNone(sc0["prev_checkpoint_index"])

    def test_validation_errors_and_empty_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws_dir = root / "ws"
            ws_dir.mkdir()
            brain_dir = _write_checkpointed_brain(root)
            empty_logs = brain_dir / "convo-empty" / ".system_generated" / "logs"
            empty_logs.mkdir(parents=True, exist_ok=True)
            (empty_logs / "transcript.jsonl").write_text("", encoding="utf-8")
            with _IsolatedStateEnv(root / "state"):
                srv = MCPAppServer(brain_dir=brain_dir, workspace_root=ws_dir, state_dir=root / "state")

                for bad_args in (
                    {"cid": "convo-cp-1", "order": "sideways"},
                    {"cid": "convo-cp-1", "latest_checkpoint_only": "yes"},
                    {"cid": "convo-cp-1", "checkpoint_index": -1},
                    {"cid": "convo-cp-1", "checkpoint_index": True},
                    {"cid": "convo-cp-1", "checkpoint_index": 99},
                    {"cid": "convo-empty", "checkpoint_index": 0},
                ):
                    err = self._call_load(srv, bad_args)
                    self.assertTrue(err.get("isError"), f"Expected error for {bad_args}")

                empty_ok = self._call_load(srv, {"cid": "convo-empty", "order": "desc", "latest_checkpoint_only": True})
                self.assertNotIn("isError", empty_ok)
                esc = empty_ok["structuredContent"]
                self.assertEqual(esc["steps"], [])
                self.assertEqual((esc["window_start_index"], esc["window_end_index"]), (0, 0))
                self.assertEqual(esc["window_total_steps"], 0)
                self.assertFalse(esc["has_more"])
                self.assertIsNone(esc["loaded_checkpoint_index"])
                self.assertFalse(esc["has_earlier_checkpoint"])


if __name__ == "__main__":
    unittest.main()
