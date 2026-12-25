# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for opt-in $0 Local Gemma LiteRT summarizers (`harness/llm/litert.py`)."""

from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest

from harness.llm.client import LocalLlmClient, LocalLlmConfig
from harness.llm.litert import (
    summarize_diff_opt_in,
    summarize_spill_opt_in,
    synthesize_checkpoint_opt_in,
)


def _find_closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _StubServeState:
    def __init__(self) -> None:
        self.calls = 0
        self.malformed = False


def _start_stub_litert_serve(state: _StubServeState) -> tuple[http.server.ThreadingHTTPServer, str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send(self, code: int, payload: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/v1/models":
                self._send(200, json.dumps({"data": [{"id": "gemma4-26b-litert"}]}).encode("utf-8"))
                return
            self._send(404, b"{}")

        def do_POST(self) -> None:
            if self.path.rstrip("/") != "/v1/chat/completions":
                self._send(404, b"{}")
                return
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(length)
            state.calls += 1
            if state.malformed:
                resp = {"model": "gemma4-26b-litert", "choices": [{"message": {"content": "not-json"}}]}
                self._send(200, json.dumps(resp).encode("utf-8"))
                return
            reply = {
                "summary": "Local Gemma $0 digest completed cleanly.",
                "bullets": ["Signal A preserved", "Signal B condensed"],
                "next_actions": ["Run targeted tests"],
            }
            resp = {"model": "gemma4-26b-litert", "choices": [{"message": {"content": json.dumps(reply)}}]}
            self._send(200, json.dumps(resp).encode("utf-8"))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/v1"


class TestLiteRtOptInSummarizers(unittest.TestCase):
    """Verifies strict `[local_llm].enabled` gating, warm HTTP/LiteRT routing, and fail-open fallback."""

    def setUp(self) -> None:
        self._cfg_td = tempfile.TemporaryDirectory()
        self._old_env = {k: os.environ.get(k) for k in ("AGYIS_CONFIG_DIR", "XDG_CONFIG_HOME", "AGYIS_POLICY_PATH")}
        os.environ["AGYIS_CONFIG_DIR"] = self._cfg_td.name
        os.environ["XDG_CONFIG_HOME"] = self._cfg_td.name
        os.environ.pop("AGYIS_POLICY_PATH", None)
        self.state = _StubServeState()
        self.server, self.base_url = _start_stub_litert_serve(self.state)
        self.closed_url = f"http://127.0.0.1:{_find_closed_port()}/v1"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._cfg_td.cleanup()

    def test_disabled_by_default_never_calls_litert_or_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # Default policy (no .agyis/policy.toml -> local_llm.enabled == False)
            poison_calls = 0

            def poison_runner(_payload: object, _model: str) -> dict:
                nonlocal poison_calls
                poison_calls += 1
                raise AssertionError("LiteRT runner must NOT be called when disabled")

            client = LocalLlmClient(LocalLlmConfig(base_url=self.base_url, timeout_seconds=2.0))

            spill_res = summarize_spill_opt_in(
                "line 1 ok\nERROR: database locked\nTraceback: line 42\n",
                source="run_command",
                workspace_root=ws,
                llm_client=client,
                litert_runner=poison_runner,
                probe_http=False,
            )
            self.assertTrue(spill_res["ok"])
            self.assertFalse(spill_res["opt_in_enabled"])
            self.assertFalse(spill_res["used_local_llm"])
            self.assertEqual(spill_res["backend"], "heuristic")
            self.assertEqual(spill_res["cost_usd"], 0.0)
            self.assertEqual(spill_res["fallback_reason"], "local_llm_disabled")
            self.assertIn("database locked", spill_res["summary"])

            diff_res = summarize_diff_opt_in(
                "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,3 @@\n-old\n+new\n+added\n",
                workspace_root=ws,
                llm_client=client,
                litert_runner=poison_runner,
                probe_http=False,
            )
            self.assertTrue(diff_res["ok"])
            self.assertFalse(diff_res["used_local_llm"])
            self.assertEqual(diff_res["files_changed"], ["app.py"])
            self.assertEqual(diff_res["insertions"], 2)
            self.assertEqual(diff_res["deletions"], 1)

            cp_res = synthesize_checkpoint_opt_in(
                [
                    {"type": "USER_INPUT", "content": "Ship feature"},
                    {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": "src/main.py"}}]},
                ],
                objective="Ship v2.2",
                workspace_root=ws,
                llm_client=client,
                litert_runner=poison_runner,
                probe_http=False,
            )
            self.assertTrue(cp_res["ok"])
            self.assertFalse(cp_res["used_local_llm"])
            self.assertEqual(cp_res["step_count"], 2)
            self.assertIn("src/main.py", cp_res["touched_files"])
            self.assertEqual(poison_calls, 0)
            self.assertEqual(self.state.calls, 0)

    def test_opt_in_policy_enabled_routes_through_warm_http_and_litert_runner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / ".agyis").mkdir()
            (ws / ".agyis" / "policy.toml").write_text(
                f'schema_version = 2\n[local_llm]\nenabled = true\nbase_url = "{self.base_url}"\ntimeout_seconds = 3.0\n',
                encoding="utf-8",
            )
            client = LocalLlmClient(LocalLlmConfig(base_url=self.base_url, model="gemma4-26b-litert", timeout_seconds=3.0))

            spill_res = summarize_spill_opt_in("lots of log output\nERROR: boom\n", source="pytest", workspace_root=ws, llm_client=client, probe_http=False)
            self.assertTrue(spill_res["ok"])
            self.assertTrue(spill_res["opt_in_enabled"])
            self.assertTrue(spill_res["used_local_llm"])
            self.assertEqual(spill_res["backend"], "local_openai")
            self.assertEqual(spill_res["cost_usd"], 0.0)
            self.assertEqual(spill_res["summary"], "Local Gemma $0 digest completed cleanly.")

            diff_res = summarize_diff_opt_in("+++ b/foo.py\n@@ -1 +1 @@\n-a\n+b\n", workspace_root=ws, llm_client=client, probe_http=False)
            self.assertTrue(diff_res["used_local_llm"])
            self.assertEqual(diff_res["files_changed"], ["foo.py"])

            cp_res = synthesize_checkpoint_opt_in("Step 1: edited foo.py", objective="Compact", workspace_root=ws, llm_client=client, probe_http=False)
            self.assertTrue(cp_res["used_local_llm"])
            self.assertEqual(cp_res["next_actions"], ["Run targeted tests"])
            self.assertEqual(self.state.calls, 3)

            # Injected LiteRT runner path
            litert_res = summarize_spill_opt_in(
                "raw spill content",
                workspace_root=ws,
                prefer_backend="litert",
                litert_runner=lambda _p, _m: {"summary": "On-device LiteRT summary.", "bullets": ["Item 1"]},
                probe_http=False,
            )
            self.assertTrue(litert_res["used_local_llm"])
            self.assertEqual(litert_res["backend"], "litert")
            self.assertEqual(litert_res["summary"], "On-device LiteRT summary.")

    def test_opt_in_enabled_fails_open_to_heuristic_when_offline_or_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / ".agyis").mkdir()
            (ws / ".agyis" / "policy.toml").write_text(
                f'schema_version = 2\n[local_llm]\nenabled = true\nbase_url = "{self.closed_url}"\ntimeout_seconds = 1.0\n',
                encoding="utf-8",
            )
            off_client = LocalLlmClient(LocalLlmConfig(base_url=self.closed_url, timeout_seconds=0.5))
            off_res = summarize_diff_opt_in(
                "+++ b/mod.py\n@@ -1 +1 @@\n-old\n+new\n",
                workspace_root=ws,
                llm_client=off_client,
                probe_http=False,
            )
            self.assertTrue(off_res["ok"])
            self.assertTrue(off_res["opt_in_enabled"])
            self.assertFalse(off_res["used_local_llm"])
            self.assertTrue(off_res["fallback"])
            self.assertEqual(off_res["backend"], "heuristic")
            self.assertIn("mod.py", off_res["summary"])

            self.state.malformed = True
            bad_client = LocalLlmClient(LocalLlmConfig(base_url=self.base_url, timeout_seconds=2.0))
            bad_res = synthesize_checkpoint_opt_in(
                [{"type": "ERROR_MESSAGE", "content": "syntax fail"}],
                objective="Recover",
                workspace_root=ws,
                llm_client=bad_client,
                probe_http=False,
            )
            self.assertTrue(bad_res["ok"])
            self.assertTrue(bad_res["fallback"])
            self.assertFalse(bad_res["used_local_llm"])
            self.assertEqual(bad_res["backend"], "heuristic")
            self.assertIn("Recover", bad_res["summary"])


if __name__ == "__main__":
    unittest.main()
