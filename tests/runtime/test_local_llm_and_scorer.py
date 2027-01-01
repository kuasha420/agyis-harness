# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic loopback tests for harness.llm, harness.re.summarize, and pipeline.local_scorer."""

from __future__ import annotations

import argparse
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from harness.llm.client import LocalLlmClient, LocalLlmConfig, resolve_llm_config
from harness.llm.scorer import (
    MAX_DIGEST_BYTES,
    RUBRIC_DIMENSIONS,
    build_trajectory_digest,
    execute_cmd_audit_score,
    score_transcript,
)
from harness.re.knowledge import ensure_schema_v2
from harness.re.scaffold import init_dirtyroom_db
from harness.re.summarize import (
    discover_large_decompile_targets,
    execute_cmd_re_summarize,
    summarize_re_function,
)
from harness.telemetry.schema import SCHEMA_SQL as TELEMETRY_SCHEMA_SQL
from pipeline.local_scorer import LiteRTScorerAdapter, score_telemetry_batch

import pytest

pytestmark = pytest.mark.unit


def _find_closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _StubOpenAIState:
    def __init__(self) -> None:
        self.chat_calls = 0
        self.last_auth = ""
        self.last_body: dict = {}
        self.mode = "rubric"
        self.oversize = False


def _start_stub_server(state: _StubOpenAIState) -> tuple[http.server.ThreadingHTTPServer, str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/v1/models":
                state.last_auth = self.headers.get("Authorization", "")
                body = json.dumps({"data": [{"id": "stub-gemma4:26b"}]}).encode("utf-8")
                self._send_json(200, body)
                return
            self._send_json(404, b'{"error": "not found"}')

        def do_POST(self) -> None:
            if self.path.rstrip("/") != "/v1/chat/completions":
                self._send_json(404, b'{"error": "not found"}')
                return
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            state.chat_calls += 1
            state.last_auth = self.headers.get("Authorization", "")
            state.last_body = json.loads(raw.decode("utf-8"))
            if state.oversize:
                self._send_json(200, b"x" * (2 * 1024 * 1024 + 64))
                return
            if state.mode == "re":
                reply = {
                    "suggested_name": "parse_packet_header",
                    "summary": "Validates magic bytes and dispatches packet payload length.",
                    "inputs": ["uint8_t *buf", "size_t len"],
                    "side_effects": ["writes header struct"],
                    "confidence": 0.85,
                }
            else:
                reply = {
                    "dimensions": {
                        "verification_rigor": 18,
                        "context_hygiene": 17,
                        "scope_discipline": 19,
                        "epistemic_honesty": 18,
                        "failure_recovery": 16,
                    },
                    "rationale": "Strong verification and tight scope.",
                }
            resp = {
                "model": "stub-gemma4:26b",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(reply)}}],
            }
            self._send_json(200, json.dumps(resp).encode("utf-8"))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/v1"


class _FakeLiteRTConfig:
    def __init__(self, model_path: str = "") -> None:
        self.model_path = model_path

    def score(self, digest: dict) -> dict:
        return {
            "dimensions": {k: 15 for k in RUBRIC_DIMENSIONS},
            "rationale": f"LiteRT scored {digest.get('session_id', 'session')}.",
        }


class TestLocalLlmAndScorer(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _StubOpenAIState()
        self.server, self.base_url = _start_stub_server(self.state)
        self.closed_url = f"http://127.0.0.1:{_find_closed_port()}/v1"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_client_online_proxy_bypass_and_offline_fallback(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "http://127.0.0.1:1",
                "HTTPS_PROXY": "http://127.0.0.1:1",
                "AGYIS_LOCAL_LLM_API_KEY": "secret-token",
            },
            clear=False,
        ):
            cfg = resolve_llm_config(base_url=self.base_url, model="stub-gemma4:26b", timeout=3.0)
            client = LocalLlmClient(cfg)
            health = client.health_check()
            self.assertTrue(health.ok)
            self.assertFalse(health.offline)
            self.assertIn("stub-gemma4:26b", health.content)
            self.assertEqual(self.state.last_auth, "Bearer secret-token")

            chat = client.chat_completion([{"role": "user", "content": "hi"}], json_mode=True)
            self.assertTrue(chat.ok)
            self.assertEqual(self.state.last_body["response_format"], {"type": "json_object"})
            self.assertIsInstance(chat.parse_json(), dict)

        # Oversize response rejected safely.
        self.state.oversize = True
        try:
            over = LocalLlmClient(LocalLlmConfig(base_url=self.base_url, timeout_seconds=3.0)).chat_completion(
                [{"role": "user", "content": "big"}]
            )
            self.assertFalse(over.ok)
            self.assertFalse(over.offline)
            self.assertIn("limit", over.error.lower())
        finally:
            self.state.oversize = False

        # Closed port returns offline=True gracefully.
        off = LocalLlmClient(LocalLlmConfig(base_url=self.closed_url, timeout_seconds=1.0)).health_check()
        self.assertFalse(off.ok)
        self.assertTrue(off.offline)

    def test_resolve_llm_config_precedence(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "AGYIS_LOCAL_LLM_URL": "http://127.0.0.1:9999/v1",
                "AGYIS_LOCAL_LLM_MODEL": "env-model",
                "AGYIS_LOCAL_LLM_TIMEOUT": "12.5",
            },
            clear=False,
        ):
            env_cfg = resolve_llm_config()
            self.assertEqual(env_cfg.base_url, "http://127.0.0.1:9999/v1")
            self.assertEqual(env_cfg.model, "env-model")
            self.assertEqual(env_cfg.timeout_seconds, 12.5)

            cli_cfg = resolve_llm_config(base_url=self.base_url, model="cli-model", timeout=4.0)
            self.assertEqual(cli_cfg.base_url, self.base_url)
            self.assertEqual(cli_cfg.model, "cli-model")
            self.assertEqual(cli_cfg.timeout_seconds, 4.0)

    def test_audit_score_online_offline_and_require_llm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tr = Path(td) / "transcript.jsonl"
            steps = [
                {"type": "USER_INPUT", "content": "Fix parser bug"},
                {
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "tool_calls": [
                        {"name": "edit_file", "args": {"Path": "src/parser.py"}, "status": "SUCCESS"},
                        {"name": "run_command", "args": {"CommandLine": "python3 -m unittest"}, "status": "SUCCESS"},
                    ],
                },
            ]
            tr.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")

            digest = build_trajectory_digest(steps)
            self.assertLessEqual(len(json.dumps(digest).encode("utf-8")), MAX_DIGEST_BYTES)
            self.assertEqual(digest["test_commands"], 1)

            online = score_transcript(str(tr), client=LocalLlmClient(LocalLlmConfig(base_url=self.base_url)))
            self.assertTrue(online["ok"])
            self.assertEqual(online["source"], "local_llm")
            self.assertFalse(online["offline_fallback"])
            self.assertEqual(online["total_score"], 88)
            self.assertEqual(online["grade"], "A")

            offline = score_transcript(
                str(tr),
                client=LocalLlmClient(LocalLlmConfig(base_url=self.closed_url, timeout_seconds=1.0)),
            )
            self.assertTrue(offline["ok"])
            self.assertEqual(offline["source"], "offline_heuristic")
            self.assertTrue(offline["offline_fallback"])
            self.assertTrue(all(0 <= offline["dimensions"][k] <= 20 for k in RUBRIC_DIMENSIONS))

            heur = score_transcript(str(tr), heuristic_only=True)
            self.assertEqual(heur["source"], "offline_heuristic")

            buf = io.StringIO()
            args_off = argparse.Namespace(
                target=str(tr), cid=None, url=self.closed_url, model="m", heuristic_only=False, require_llm=True, json=True
            )
            with contextlib.redirect_stdout(buf):
                self.assertEqual(execute_cmd_audit_score(args_off), 1)

            buf.seek(0)
            buf.truncate(0)
            args_on = argparse.Namespace(
                target=str(tr), cid=None, url=self.base_url, model="m", heuristic_only=False, require_llm=True, json=True
            )
            with contextlib.redirect_stdout(buf):
                self.assertEqual(execute_cmd_audit_score(args_on), 0)
            self.assertEqual(json.loads(buf.getvalue())["source"], "local_llm")

    def test_re_summarize_annotations_cache_force_offline_and_all_large(self) -> None:
        self.state.mode = "re"
        with tempfile.TemporaryDirectory() as td:
            dr = Path(td) / ".dirtyroom"
            db_path = dr / "symbols" / "dirtyroom.db"
            init_dirtyroom_db(db_path)
            conn = sqlite3.connect(db_path)
            ensure_schema_v2(conn)
            conn.execute(
                "INSERT INTO binaries (name, sha256, file_size, architecture, format, created_at) "
                "VALUES ('target.elf', 'abc', 1024, 'x86_64', 'ELF', '2026-01-01T00:00:00Z')"
            )
            bid = conn.execute("SELECT id FROM binaries WHERE name='target.elf'").fetchone()[0]
            conn.execute(
                "INSERT INTO functions (binary_id, name, address, size, signature, is_exported, created_at) "
                "VALUES (?, 'sub_401000', ?, 64, 'int sub_401000(void)', 0, '2026-01-01T00:00:00Z')",
                (bid, 0x401000),
            )
            conn.execute(
                "INSERT INTO strings (binary_id, value, address, length, encoding) "
                "VALUES (?, 'MAGIC_HDR', ?, 9, 'utf-8')",
                (bid, 0x402000),
            )
            conn.execute(
                "INSERT INTO xrefs (binary_id, from_addr, to_addr, xref_type) VALUES (?, ?, ?, 'DATA')",
                (bid, 0x401010, 0x402000),
            )
            conn.commit()
            conn.close()

            dec_dir = dr / "cache" / "decompile"
            dec_dir.mkdir(parents=True, exist_ok=True)
            (dec_dir / "target.elf_deadbeef_sub_401000.c").write_text(
                "int sub_401000(char *buf, int len) { return len > 4 ? buf[0] : -1; }\n",
                encoding="utf-8",
            )
            (dec_dir / "target.elf_deadbeef_big_fn.c").write_text("int big() {}\n" * 1000, encoding="utf-8")

            large = discover_large_decompile_targets(dr, binary_name="target.elf")
            self.assertEqual(large, ["big_fn"])

            client = LocalLlmClient(LocalLlmConfig(base_url=self.base_url, model="stub-gemma4:26b"))
            first = summarize_re_function("0x401000", binary="target.elf", client=client, dirtyroom_root=dr)
            self.assertTrue(first["ok"])
            self.assertFalse(first["cached"])
            self.assertTrue(first["wrote_db"])
            self.assertEqual(first["symbol_name"], "parse_packet_header")
            self.assertEqual(first["evidence_ref"], "local-llm:stub-gemma4:26b")
            self.assertEqual(self.state.chat_calls, 1)

            # Second call hits Wave 3 overlay annotations cache without calling LLM.
            second = summarize_re_function("0x401000", binary="target.elf", client=client, dirtyroom_root=dr)
            self.assertTrue(second["ok"])
            self.assertTrue(second["cached"])
            self.assertEqual(self.state.chat_calls, 1)

            # Force bypasses cache.
            forced = summarize_re_function("0x401000", binary="target.elf", client=client, force=True, dirtyroom_root=dr)
            self.assertTrue(forced["ok"])
            self.assertFalse(forced["cached"])
            self.assertEqual(self.state.chat_calls, 2)

            # Verify DB row schema matches Wave 3 overlay columns.
            vconn = sqlite3.connect(db_path)
            row = vconn.execute(
                "SELECT binary_name, va, symbol_name, summary, confidence, evidence_ref "
                "FROM annotations WHERE binary_name='target.elf' AND va=?",
                (0x401000,),
            ).fetchone()
            vconn.close()
            self.assertIsNotNone(row)
            self.assertEqual(row[2], "parse_packet_header")
            self.assertEqual(row[4], "inferred")
            self.assertEqual(row[5], "local-llm:stub-gemma4:26b")

            # Offline closed port fails cleanly without overwriting cache when forced.
            off_client = LocalLlmClient(LocalLlmConfig(base_url=self.closed_url, timeout_seconds=1.0))
            off_res = summarize_re_function("0x401000", binary="target.elf", client=off_client, force=True, dirtyroom_root=dr)
            self.assertFalse(off_res["ok"])
            self.assertTrue(off_res["offline"])

            # CLI wrapper test.
            buf = io.StringIO()
            args = argparse.Namespace(
                targets=["0x401000"], binary="target.elf", url=self.base_url, model="stub-gemma4:26b",
                no_write_db=False, force=False, all_large=False, json=True,
            )
            with mock.patch.dict(os.environ, {"AGYIS_DIRTYROOM": str(dr)}, clear=False):
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(execute_cmd_re_summarize(args), 0)
            self.assertTrue(json.loads(buf.getvalue())["cached"])

    def test_pipeline_local_scorer_openai_and_litert(self) -> None:
        adapter_missing = LiteRTScorerAdapter()
        with mock.patch("importlib.util.find_spec", return_value=None):
            built = adapter_missing.build_config()
            self.assertFalse(built["available"])
            self.assertIn("not installed", built["reason"])

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "telemetry.db"
            conn = sqlite3.connect(db)
            conn.executescript(TELEMETRY_SCHEMA_SQL)
            conn.execute(
                "INSERT INTO sessions (session_id, total_steps, model, intervention_count) "
                "VALUES ('s1', 20, 'gemini', 1)"
            )
            conn.execute(
                "INSERT INTO tool_calls (session_id, step_index, tool_name, command_line, status, exit_code) "
                "VALUES ('s1', 1, 'run_command', 'pytest tests/', 'SUCCESS', 0)"
            )
            conn.commit()
            conn.close()

            online = score_telemetry_batch(db, limit=5, backend="openai", base_url=self.base_url, model="stub-gemma4:26b")
            self.assertTrue(online["ok"])
            self.assertEqual(online["count"], 1)
            self.assertEqual(online["llm_scored"], 1)
            self.assertEqual(online["heuristic_fallback"], 0)

            offline = score_telemetry_batch(db, limit=5, backend="openai", base_url=self.closed_url)
            self.assertTrue(offline["ok"])
            self.assertEqual(offline["heuristic_fallback"], 1)

            litert = score_telemetry_batch(
                db,
                limit=5,
                backend="litert",
                litert_adapter=LiteRTScorerAdapter(model_path="gemma.litert", config_factory=_FakeLiteRTConfig),
            )
            self.assertTrue(litert["ok"])
            self.assertTrue(litert["litert_available"])
            self.assertEqual(litert["llm_scored"], 1)
            self.assertEqual(litert["results"][0]["source"], "litert")
            self.assertEqual(litert["results"][0]["total_score"], 75)


if __name__ == "__main__":
    unittest.main()
