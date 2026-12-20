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


if __name__ == "__main__":
    unittest.main()
