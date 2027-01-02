# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and CLI tests for WS1 `/summarize` (checkpoint_summarizer + cmd_summarize)."""

from __future__ import annotations

import argparse
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from harness import cli as harness_cli
from harness.commands.summarize import cmd_summarize
from harness.trajectory import sqlite_step_parser
from harness.trajectory.checkpoint_summarizer import (
    parse_checkpoint_selector,
    parse_step_range,
    summarize_conversation,
)

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_ld(field_num: int, data: bytes) -> bytes:
    return _pb_varint((field_num << 3) | 2) + _pb_varint(len(data)) + data


def _build_sqlite_fixture(root: Path, cid: str) -> tuple[Path, Path]:
    """Creates hermetic `conversation_summaries.db` and `conversations/<cid>.db` fixtures."""
    conv_dir = root / "conversations"
    conv_dir.mkdir(parents=True, exist_ok=True)

    sum_db = root / "conversation_summaries.db"
    with closing(sqlite3.connect(sum_db)) as conn, conn:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                title TEXT,
                preview TEXT,
                step_count INTEGER,
                last_modified_time TEXT,
                workspace_uris TEXT,
                status TEXT,
                project_id TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cid,
                "Auth Refactor Session",
                "Refactored auth middleware and verified unit tests",
                6,
                "2026-12-01T12:00:00Z",
                '["file:///tmp/ws"]',
                "RUN_STATE_IDLE",
                "proj-auth",
            ),
        )

    db_path = conv_dir / f"{cid}.db"
    cp_blob = _pb_ld(30, _pb_ld(5, b"<summary>Epoch 0 completed auth parser & unit tests.</summary>"))
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data TEXT)")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (0, ?)",
            (json.dumps({"model": "gemini-2.5-pro", "maxContextTokens": 512000, "estimatedTokensUsed": 42000}),),
        )
        conn.execute(
            "CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT, step_payload BLOB, metadata TEXT, created_at TEXT)"
        )
        rows = [
            (0, 14, json.dumps({"prompt": "Refactor token validator in /home/alice/repo/auth.py"}), b"", "{}", "2026-12-01T10:00:00Z"),
            (1, 5, json.dumps({"tool_name": "run_command", "arguments": "pytest tests/test_auth.py"}), b"", json.dumps({"num_tokens": 12000}), "2026-12-01T10:02:00Z"),
            (2, 23, json.dumps({}), cp_blob, "{}", "2026-12-01T10:05:00Z"),
            (3, 14, json.dumps({"prompt": "Now add rate limiter using token=ghp_1234567890abcdefghijklmnop"}), b"", "{}", "2026-12-01T10:06:00Z"),
            (4, 5, json.dumps({"tool_name": "edit_file", "arguments": "/home/alice/repo/rate.py", "error": "ImportError in .dirtyroom/leak.py"}), b"", json.dumps({"num_tokens": 24000}), "2026-12-01T10:08:00Z"),
        ]
        conn.executemany("INSERT INTO steps VALUES (?, ?, ?, ?, ?, ?)", rows)
    return sum_db, db_path


def _build_transcript_fixture(root: Path, cid: str, workspace_path: Path) -> tuple[Path, Path]:
    """Creates `transcript.jsonl` + `transcript_full.jsonl` with selective `truncated_fields`."""
    logs_dir = root / "brain" / cid / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    compact_path = logs_dir / "transcript.jsonl"
    full_path = logs_dir / "transcript_full.jsonl"

    compact_steps = [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-01T11:00:00Z", "content": f"Inspect {workspace_path}/app.py and Bearer secret_bearer_token_abc12345"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-01T11:01:00Z", "content": "[truncated]", "truncated_fields": ["content"]},
        {"step_index": 2, "type": "RUN_COMMAND", "created_at": "2026-12-01T11:02:00Z", "tool_calls": [{"name": "run_command", "args": {"cmd": "pytest -q"}}]},
        {"step_index": 3, "type": "CHECKPOINT", "created_at": "2026-12-01T11:03:00Z", "summary": "Epoch 0 finished inspecting app.py."},
        {"step_index": 4, "type": "USER_INPUT", "created_at": "2026-12-01T11:04:00Z", "content": "Fix .env leak and deploy"},
        {"step_index": 5, "type": "PLANNER_RESPONSE", "created_at": "2026-12-01T11:05:00Z", "content": "[truncated]", "truncated_fields": ["content"]},
    ]
    full_steps = [
        {"step_index": 0, "type": "USER_INPUT", "content": "FULL_0_SHOULD_NOT_BE_READ"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "HYDRATED_STEP_1_DETAILS: verified auth handler in /home/bob/ws/auth.py"},
        {"step_index": 2, "type": "RUN_COMMAND", "content": "FULL_2_NOT_TRUNCATED"},
        {"step_index": 5, "type": "PLANNER_RESPONSE", "content": "HYDRATED_STEP_5_DETAILS: updated deploy script"},
    ]
    compact_path.write_text("\n".join(json.dumps(s) for s in compact_steps) + "\n", encoding="utf-8")
    full_path.write_text("\n".join(json.dumps(s) for s in full_steps) + "\n", encoding="utf-8")
    return compact_path, full_path


class TestSummarize(unittest.TestCase):
    """Hermetic verification suite for `/summarize`."""

    def test_sqlite_step_parser_public_promotions_and_aliases(self) -> None:
        self.assertIs(sqlite_step_parser._extract_step_fields, sqlite_step_parser.extract_step_fields)
        self.assertIs(sqlite_step_parser._extract_prompt_from_step, sqlite_step_parser.extract_prompt_from_step)
        self.assertIs(sqlite_step_parser._extract_tool_from_step, sqlite_step_parser.extract_tool_from_step)
        self.assertIs(sqlite_step_parser._read_gen_metadata, sqlite_step_parser.read_gen_metadata)
        self.assertIs(sqlite_step_parser._is_sdk_injection_text, sqlite_step_parser.is_sdk_injection_text)
        self.assertTrue(sqlite_step_parser.is_sdk_injection_text("<SYSTEM_MESSAGE>hello"))
        self.assertFalse(sqlite_step_parser.is_sdk_injection_text("Refactor auth module"))

    def test_range_and_checkpoint_parsers(self) -> None:
        self.assertEqual(parse_step_range("5..20"), (5, 20))
        self.assertEqual(parse_step_range("5-10"), (5, 10))
        self.assertEqual(parse_step_range("10:"), (10, None))
        self.assertEqual(parse_step_range("7"), (7, 7))
        self.assertEqual(parse_checkpoint_selector(None), "all")
        self.assertEqual(parse_checkpoint_selector("latest"), "latest")
        self.assertEqual(parse_checkpoint_selector("2"), 2)
        with self.assertRaises(ValueError):
            parse_step_range("20..5")
        with self.assertRaises(ValueError):
            parse_step_range("-5")
        with self.assertRaises(ValueError):
            parse_step_range("-5..10")
        with self.assertRaises(ValueError):
            parse_checkpoint_selector("-5")

    def test_sqlite_ranged_checkpoints_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            cid = "sess-sqlite-001"
            _build_sqlite_fixture(root, cid)

            res_all = summarize_conversation(cid, app_data_roots=[root])
            self.assertTrue(res_all["success"])
            self.assertEqual(res_all["source_kind"], "sqlite")
            self.assertEqual(res_all["title"], "Auth Refactor Session")
            self.assertEqual(len(res_all["checkpoints"]), 2)
            self.assertIn("Epoch 0 completed auth parser", res_all["checkpoints"][0]["compaction_summary"])

            res_cp1 = summarize_conversation(cid, checkpoint=1, app_data_roots=[root], redact=True)
            self.assertTrue(res_cp1["success"])
            self.assertEqual(len(res_cp1["checkpoints"]), 1)
            self.assertEqual(res_cp1["checkpoints"][0]["checkpoint_index"], 1)
            self.assertNotIn("ghp_1234567890abcdefghijklmnop", res_cp1["summary_text"])
            self.assertNotIn("/home/alice", res_cp1["summary_text"])
            self.assertNotIn(".dirtyroom", res_cp1["summary_text"])
            self.assertGreater(res_cp1["redaction"]["secrets_redacted"], 0)
            self.assertGreater(res_cp1["redaction"]["paths_anonymized"], 0)

            res_latest = summarize_conversation(cid, checkpoint="latest", app_data_roots=[root])
            self.assertEqual(res_latest["checkpoints"][0]["checkpoint_index"], 1)

            res_oob = summarize_conversation(cid, checkpoint=9, app_data_roots=[root])
            self.assertFalse(res_oob["success"])
            self.assertEqual(res_oob["status"], "invalid_range")

    def test_transcript_selective_hydration_and_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "antigravity"
            ws = tmp_path / "my-workspace"
            ws.mkdir()
            cid = "sess-tr-002"
            _build_transcript_fixture(root, cid, ws)

            res_range = summarize_conversation(
                cid,
                step_range="0..3",
                fmt="timeline",
                app_data_roots=[root],
                workspace_root=ws,
                redact=True,
            )
            self.assertTrue(res_range["success"])
            self.assertEqual(res_range["source_kind"], "transcript")
            self.assertEqual(res_range["hydrated_step_indices"], [1])
            self.assertTrue(res_range["used_full_fallback"])
            self.assertIn("HYDRATED_STEP_1_DETAILS", res_range["summary_text"])
            self.assertNotIn("HYDRATED_STEP_5_DETAILS", res_range["summary_text"])
            self.assertNotIn("secret_bearer_token_abc12345", res_range["summary_text"])
            self.assertIn("[WORKSPACE_ROOT]", res_range["summary_text"])
            self.assertIn("[USER_HOME]", res_range["summary_text"])

            res_brief = summarize_conversation(cid, fmt="brief", max_chars=140, app_data_roots=[root])
            self.assertTrue(res_brief["success"])
            self.assertLessEqual(len(res_brief["summary_text"]), 140)
            self.assertTrue(res_brief["truncated"])

    def test_transcript_over_400_steps_preserves_exact_totals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            cid = "sess-tr-long-450"
            logs_dir = root / "brain" / cid / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            compact_path = logs_dir / "transcript.jsonl"
            rows = []
            for idx in range(450):
                if idx == 0:
                    rows.append({"step_index": idx, "type": "USER_INPUT", "content": "Early prompt at step 0"})
                elif idx % 2 == 0:
                    rows.append({"step_index": idx, "type": "RUN_COMMAND", "tool_calls": [{"name": "read_file", "args": {"path": f"f{idx}.py"}}]})
                else:
                    rows.append({"step_index": idx, "type": "PLANNER_RESPONSE", "content": f"step {idx}"})
            compact_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            res_all = summarize_conversation(cid, app_data_roots=[root])
            self.assertTrue(res_all["success"])
            self.assertEqual(res_all["total_steps"], 450)
            seg = res_all["checkpoints"][0]
            self.assertEqual(seg["step_count"], 450)
            self.assertEqual(seg["matched_step_count"], 450)
            self.assertEqual(seg["start_step"], 0)
            self.assertEqual(seg["end_step"], 449)
            self.assertEqual(seg["tools"]["read_file"], 224)
            self.assertIn("Early prompt at step 0", seg["prompts"])

            res_rng = summarize_conversation(cid, step_range="10..420", app_data_roots=[root])
            self.assertTrue(res_rng["success"])
            seg_r = res_rng["checkpoints"][0]
            self.assertEqual(seg_r["step_count"], 450)
            self.assertEqual(seg_r["matched_step_count"], 411)
            self.assertEqual(seg_r["start_step"], 0)
            self.assertEqual(seg_r["end_step"], 449)

    def test_pb_fallback_reader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "antigravity"
            conv_dir = root / "conversations"
            conv_dir.mkdir(parents=True)
            cid = "sess-pb-003"
            pb_path = conv_dir / f"{cid}.pb"
            pb_path.write_bytes(_pb_ld(30, _pb_ld(5, b"<summary>Protobuf checkpoint summary preserved.</summary>")))

            res = summarize_conversation(cid, app_data_roots=[root])
            self.assertTrue(res["success"])
            self.assertEqual(res["source_kind"], "protobuf")
            self.assertIn("Protobuf checkpoint summary preserved", res["summary_text"])

    def test_cmd_summarize_desktop_widget_cli_fallback_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "antigravity"
            art_dir = tmp_path / "artifacts"
            cid = "sess-ux-004"
            _build_sqlite_fixture(root, cid)

            # 1. Desktop widget mode
            ns_desk = argparse.Namespace(
                cid=cid,
                range=None,
                checkpoint="all",
                format="summary",
                max_chars=3000,
                surface="desktop",
                widget=True,
                artifact_dir=str(art_dir),
                redact=True,
                json=False,
                app_data_roots=[root],
            )
            out_desk = io.StringIO()
            with redirect_stdout(out_desk):
                rc = cmd_summarize(ns_desk)
            self.assertEqual(rc, 0)
            desk_txt = out_desk.getvalue()
            self.assertIn("<agent-embed src=", desk_txt)
            self.assertIn(f"conversation://{cid}", desk_txt)
            self.assertTrue((art_dir / "crosstalk_constellation.html").is_file())

            # 2. CLI fallback mode (no <agent-embed>, crisp Unicode + agy --conversation)
            ns_cli = argparse.Namespace(
                cid=cid,
                range=None,
                checkpoint="latest",
                format="summary",
                max_chars=3000,
                surface="cli",
                widget=True,
                artifact_dir=None,
                redact=False,
                json=False,
                app_data_roots=[root],
            )
            out_cli = io.StringIO()
            with redirect_stdout(out_cli):
                rc = cmd_summarize(ns_cli)
            self.assertEqual(rc, 0)
            cli_txt = out_cli.getvalue()
            self.assertNotIn("<agent-embed", cli_txt)
            self.assertIn(f"agy --conversation {cid}", cli_txt)

            # 3. JSON output mode
            ns_json = argparse.Namespace(
                cid=cid,
                range="0..2",
                checkpoint=None,
                format="brief",
                max_chars=2000,
                surface="cli",
                widget=False,
                artifact_dir=None,
                redact=True,
                json=True,
                app_data_roots=[root],
            )
            out_json = io.StringIO()
            with redirect_stdout(out_json):
                rc = cmd_summarize(ns_json)
            self.assertEqual(rc, 0)
            parsed = json.loads(out_json.getvalue())
            self.assertTrue(parsed["success"])
            self.assertEqual(parsed["conversation_id"], cid)
            self.assertEqual(parsed["detected_surface"], "cli")

            # 4. Missing target returns non-zero exit code
            ns_err = argparse.Namespace(
                cid="nonexistent-cid-999",
                range=None,
                checkpoint=None,
                format="summary",
                max_chars=2000,
                surface="cli",
                widget=False,
                artifact_dir=None,
                redact=False,
                json=False,
                app_data_roots=[root],
            )
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_err = cmd_summarize(ns_err)
            self.assertEqual(rc_err, 1)
            self.assertIn("Error:", err_buf.getvalue())

    def test_skill_manifest_and_relative_symlink(self) -> None:
        skill_md = REPO_ROOT / "harness" / "skills" / "summarize" / "SKILL.md"
        link_path = REPO_ROOT / ".agents" / "skills" / "summarize"
        self.assertTrue(skill_md.is_file())
        self.assertLess(skill_md.stat().st_size, 24576)
        self.assertTrue(link_path.is_symlink())
        self.assertEqual(link_path.readlink().as_posix(), "../../harness/skills/summarize")

    def test_cli_parser_and_dispatch_wiring(self) -> None:
        parser = harness_cli.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "antigravity"
            art_dir = tmp_path / "artifacts"
            cid = "sess-cli-wire-005"
            _build_sqlite_fixture(root, cid)

            parsed_ns = parser.parse_args(
                [
                    "summarize",
                    "--cid",
                    cid,
                    "--range",
                    "0..3",
                    "--checkpoint",
                    "all",
                    "--format",
                    "timeline",
                    "--max-chars",
                    "1800",
                    "--surface",
                    "desktop",
                    "--widget",
                    "--artifact-dir",
                    str(art_dir),
                    "--redact",
                    "--json",
                ]
            )
            self.assertEqual(parsed_ns.subcommand, "summarize")
            self.assertEqual(parsed_ns.cid, cid)
            self.assertEqual(parsed_ns.range, "0..3")
            self.assertEqual(parsed_ns.checkpoint, "all")
            self.assertEqual(parsed_ns.format, "timeline")
            self.assertEqual(parsed_ns.max_chars, 1800)
            self.assertEqual(parsed_ns.surface, "desktop")
            self.assertTrue(parsed_ns.widget)
            self.assertEqual(parsed_ns.artifact_dir, art_dir)
            self.assertTrue(parsed_ns.redact)
            self.assertTrue(parsed_ns.json)

            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = harness_cli.main(
                    [
                        "summarize",
                        "--cid",
                        cid,
                        "--db-dir",
                        str(root / "conversations"),
                        "--config-dir",
                        str(root),
                        "--brain-dir",
                        str(root / "brain"),
                        "--surface",
                        "cli",
                        "--format",
                        "brief",
                        "--redact",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out_buf.getvalue())
            self.assertTrue(payload["success"])
            self.assertEqual(payload["conversation_id"], cid)
            self.assertEqual(parsed_ns.subcommand, "summarize")
            self.assertEqual(payload["detected_surface"], "cli")

    def test_summarize_tokens_flag_cli_json_and_widget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "antigravity"
            art_dir = tmp_path / "artifacts"
            cid = "sess-tokens-006"
            _build_sqlite_fixture(root, cid)

            out_json = io.StringIO()
            with redirect_stdout(out_json):
                rc = harness_cli.main(
                    [
                        "summarize",
                        "--cid",
                        cid,
                        "--db-dir",
                        str(root / "conversations"),
                        "--config-dir",
                        str(root),
                        "--brain-dir",
                        str(root / "brain"),
                        "--surface",
                        "cli",
                        "--tokens",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.getvalue())
            self.assertTrue(payload["success"])
            self.assertIn("fleet_tokens", payload)
            self.assertTrue(payload["fleet_tokens"]["success"])

            out_cli = io.StringIO()
            with redirect_stdout(out_cli):
                rc_cli = harness_cli.main(
                    [
                        "summarize",
                        "--cid",
                        cid,
                        "--db-dir",
                        str(root / "conversations"),
                        "--config-dir",
                        str(root),
                        "--brain-dir",
                        str(root / "brain"),
                        "--surface",
                        "cli",
                        "--tokens",
                    ]
                )
            self.assertEqual(rc_cli, 0)
            self.assertIn("Fleet Token-ROI Audit", out_cli.getvalue())

            out_widget = io.StringIO()
            with redirect_stdout(out_widget):
                rc_w = harness_cli.main(
                    [
                        "summarize",
                        "--cid",
                        cid,
                        "--db-dir",
                        str(root / "conversations"),
                        "--config-dir",
                        str(root),
                        "--brain-dir",
                        str(root / "brain"),
                        "--surface",
                        "desktop",
                        "--widget",
                        "--artifact-dir",
                        str(art_dir),
                        "--tokens",
                    ]
                )
            self.assertEqual(rc_w, 0)
            html_files = list(art_dir.glob("*.html"))
            self.assertTrue(html_files)
            html_text = html_files[0].read_text(encoding="utf-8")
            self.assertIn("fleet_tokens", html_text)
            self.assertIn("Thread Token-ROI", html_text)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import os
from unittest.mock import patch
import urllib.error

class TestSharedConversationApiAndSummariesDb(unittest.TestCase):
    """Shared ConversationService transport and summaries DB row normalization."""

    def test_shared_conversation_api_and_summarizer_enrichment(self) -> None:
        from harness.crosstalk import crosstalk_db
        from harness.trajectory.checkpoint_summarizer import summarize_conversation
        from harness.utils import conversation_api

        self.assertIs(crosstalk_db.call_conversation_service, conversation_api.call_conversation_service)
        self.assertIs(crosstalk_db.get_live_conversation_metadata, conversation_api.get_live_conversation_metadata)

        # Offline / missing credentials fails open
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(conversation_api.get_live_conversation_metadata("cid-1"))

        # Sandbox refusal fails open
        with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, clear=False):
            with patch("urllib.request.OpenerDirector.open", side_effect=urllib.error.URLError(PermissionError("sandbox"))):
                self.assertIsNone(conversation_api.get_live_conversation_metadata("cid-1"))

        # Summarizer enrichment via mocked live metadata
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            logs = root / "brain" / "cid-live" / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            (logs / "transcript.jsonl").write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "user_input": "hello"}) + "\n",
                encoding="utf-8",
            )
            live_payload = {"title": "Live RPC Title", "run_state": "RUNNING", "tags": ["v2.40"], "parent_conversation_id": "root-0"}
            with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}, clear=False):
                with patch("harness.utils.conversation_api.get_live_conversation_metadata", return_value=live_payload):
                    res = summarize_conversation("cid-live", brain_dir=root / "brain", app_data_roots=[root], use_rpc=True)
                    self.assertTrue(res["success"])
                    self.assertIn("Live RPC", res["title"])
                    self.assertNotEqual(res["run_state"], "UNKNOWN")
                    self.assertEqual(res["tags"], ["v2.40"])
                    self.assertIn("root-", res["parent_conversation_id"])
                    self.assertTrue(res["live_rpc_enriched"])


    def test_query_single_summaries_db_returns_normalized_rows(self) -> None:
        import sqlite3
        from harness.crosstalk.crosstalk_db import _query_single_summaries_db

        with tempfile.TemporaryDirectory() as td:
            app_root = Path(td)
            db_path = app_root / "conversation_summaries.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER, "
                "last_modified_time TEXT, workspace_uris TEXT, parent_conversation_id TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES "
                "('cid-sum-1', 'Summary Title', 'Preview body', 4, '2026-12-15T12:00:00Z', 'file:///repo', '')"
            )
            conn.commit()
            conn.close()

            rows = _query_single_summaries_db(
                db_path,
                app_root,
                "desktop",
                query=None,
                project_id=None,
                norm_ws_uri=None,
                parent_conversation_id=None,
                include_children=True,
                limit=10,
                timeout=0.5,
            )
            self.assertIsInstance(rows, list)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["conversation_id"], "cid-sum-1")
            self.assertEqual(rows[0]["title"], "Summary Title")


if __name__ == "__main__":
    unittest.main()
