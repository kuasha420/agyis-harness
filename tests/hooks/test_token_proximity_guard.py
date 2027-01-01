# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for PreToolUse Token Proximity Guard Lifecycle Hook (ADR-014 / ADR-015).
Verifies:
1. Dynamic Urgency Gradient threshold calculations (<35k, 35k-45k, >=45k).
2. Orbital Aegis ANSI progress gauge rendering (NO_COLOR-safe, zero terminal BEL \\a).
3. Safe read-only SQLite inspection against mock databases and zero-crash fallbacks.
4. Fail-open PreToolUse contract: stdout always emits {"decision": "allow"}, exit code 0.
5. Integration with fail-safe hook runner (runner.py) and hooks.json registration.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any, Optional
import unittest
from unittest.mock import patch

import pytest

from harness.hooks import runner
pytestmark = pytest.mark.unit
from harness.hooks.token_proximity_guard import (
    AMBER_THRESHOLD,
    CHECKPOINT_STEP_TYPE,
    COMPACTION_THRESHOLD,
    CONTEXT_WINDOW_TOKENS,
    CRITICAL_BURN_RATE_PER_MIN,
    MAX_SAFE_BURN_RATE_PER_MIN,
    RED_THRESHOLD,
    check_token_proximity,
    extract_tokens_from_protobuf_metadata,
    format_terminal_gauge,
    get_active_conversation_token_velocity,
    get_active_conversation_tokens,
    get_urgency_tier,
    is_checkpoint_step,
    main as guard_main,
    render_terminal_gauge,
    run_token_proximity_guard,
)


class TestTokenProximityThresholds(unittest.TestCase):
    """Verifies threshold constants and tier classification."""

    def test_threshold_constants(self):
        """Asserts canonical threshold values match specification."""
        self.assertEqual(COMPACTION_THRESHOLD, 230000)
        self.assertEqual(AMBER_THRESHOLD, 180000)
        self.assertEqual(RED_THRESHOLD, 230000)
        self.assertEqual(CONTEXT_WINDOW_TOKENS, 256000)

    def test_get_urgency_tier(self):
        """Tests boundary transitions for Safe, Elevated, and Critical tiers."""
        self.assertEqual(get_urgency_tier(0), "SAFE")
        self.assertEqual(get_urgency_tier(15000), "SAFE")
        self.assertEqual(get_urgency_tier(179999), "SAFE")
        self.assertEqual(get_urgency_tier(180000), "ELEVATED")
        self.assertEqual(get_urgency_tier(200000), "ELEVATED")
        self.assertEqual(get_urgency_tier(229999), "ELEVATED")
        self.assertEqual(get_urgency_tier(230000), "CRITICAL")
        self.assertEqual(get_urgency_tier(250000), "CRITICAL")
        self.assertEqual(get_urgency_tier(260000), "CRITICAL")


class TestRenderTerminalGauge(unittest.TestCase):
    """Verifies Orbital Aegis ANSI formatting, NO_COLOR safety, and zero terminal bell."""

    def test_render_safe_gauge(self):
        """Safe tier outputs Orbital Aegis green styling under FORCE_COLOR and emits zero bell."""
        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "truecolor", "NO_COLOR": "", "TERM": "xterm-256color"}):
            gauge = render_terminal_gauge(20000)
        self.assertIn("SAFE", gauge)
        self.assertIn("20,000 / 256,000 (7.8%)", gauge)
        self.assertIn("\033[38;2;42;208;137m", gauge)
        self.assertNotIn("\a", gauge)

    def test_render_amber_gauge(self):
        """Elevated tier outputs Orbital Aegis amber styling under FORCE_COLOR and zero bell."""
        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "truecolor", "NO_COLOR": "", "TERM": "xterm-256color"}):
            gauge = render_terminal_gauge(195000)
        self.assertIn("ELEVATED", gauge)
        self.assertIn("195,000 / 256,000 (76.2%)", gauge)
        self.assertIn("\033[38;2;245;183;79m", gauge)
        self.assertNotIn("\a", gauge)

    def test_render_critical_gauge_no_bell(self):
        """Critical tier outputs Orbital Aegis coral styling and emits zero terminal bell (\\a)."""
        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "truecolor", "NO_COLOR": "", "TERM": "xterm-256color"}):
            gauge = render_terminal_gauge(240000)
        self.assertIn("CRITICAL", gauge)
        self.assertIn("240,000 / 256,000 (93.8%)", gauge)
        self.assertIn("\033[38;2;255;107;107m", gauge)
        self.assertNotIn("\a", gauge)

    def test_render_gauge_no_color_and_256_fallback(self):
        """NO_COLOR=1 emits zero ANSI escapes; 256-color fallback works without COLORTERM."""
        with patch.dict(os.environ, {"NO_COLOR": "1", "FORCE_COLOR": "1", "TERM": "xterm-256color"}):
            plain = render_terminal_gauge(240000)
        self.assertIn("[AGYIS TOKEN GAUGE]", plain)
        self.assertIn("CRITICAL", plain)
        self.assertNotIn("\033[", plain)
        self.assertNotIn("\a", plain)

        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "", "NO_COLOR": "", "TERM": "xterm-256color"}):
            c256 = render_terminal_gauge(240000)
        self.assertIn("\033[38;5;203m", c256)
        self.assertNotIn("\a", c256)

    def test_format_terminal_gauge_custom_threshold(self):
        """Supports customized threshold denominators."""
        gauge = format_terminal_gauge(10000, threshold=20000)
        self.assertIn("10,000 / 20,000 (50.0%)", gauge)
        self.assertNotIn("\a", gauge)


class TestSQLiteInspectionHermetic(unittest.TestCase):
    """Verifies safe read-only queries against hermetic mock databases."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_mock_db(self, conv_id: str, steps_data: list) -> Path:
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (step_index INTEGER PRIMARY KEY, step_data TEXT)")
        for idx, sdata in enumerate(steps_data):
            cur.execute("INSERT INTO steps VALUES (?, ?)", (idx + 1, json.dumps(sdata)))
        conn.commit()
        conn.close()
        return db_path

    def test_missing_database_returns_zero(self):
        """Non-existent database file returns 0 without raising exceptions."""
        tokens = get_active_conversation_tokens("nonexistent-conv", db_dir=self.db_dir)
        self.assertEqual(tokens, 0)

    def test_empty_or_default_conv_id_returns_zero(self):
        """Empty or 'default' conversation IDs return 0."""
        self.assertEqual(get_active_conversation_tokens("", db_dir=self.db_dir), 0)
        self.assertEqual(get_active_conversation_tokens("default", db_dir=self.db_dir), 0)

    def test_corrupt_database_returns_zero(self):
        """Unreadable or corrupted database returns 0 fail-open."""
        corrupt_path = self.db_dir / "corrupt-conv.db"
        corrupt_path.write_bytes(b"NOT A SQLITE FILE")
        tokens = get_active_conversation_tokens("corrupt-conv", db_dir=self.db_dir)
        self.assertEqual(tokens, 0)

    def test_read_tokens_from_generator_metadata(self):
        """Extracts token count from generator_metadata.metadata.value.message_prompts[0].num_tokens."""
        conv_id = "test-session-amber"
        mock_steps = [
            {
                "generator_metadata": {
                    "metadata": {
                        "value": {
                            "message_prompts": [{"num_tokens": 38200}]
                        }
                    }
                }
            }
        ]
        self._create_mock_db(conv_id, mock_steps)
        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 38200)

    def test_read_tokens_from_camel_case_num_tokens(self):
        """Extracts token count from message_prompts[0].numTokens."""
        conv_id = "test-session-critical"
        mock_steps = [
            {
                "generator_metadata": {
                    "metadata": {
                        "value": {
                            "message_prompts": [{"numTokens": 46500}]
                        }
                    }
                }
            }
        ]
        self._create_mock_db(conv_id, mock_steps)
        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 46500)

    def test_read_tokens_latest_step_precedence(self):
        """Ensures the latest step's token count is retrieved."""
        conv_id = "test-session-multiple"
        mock_steps = [
            {"generator_metadata": {"metadata": {"value": {"message_prompts": [{"num_tokens": 15000}]}}}},
            {"generator_metadata": {"metadata": {"value": {"message_prompts": [{"num_tokens": 28000}]}}}},
            {"generator_metadata": {"metadata": {"value": {"message_prompts": [{"num_tokens": 42000}]}}}},
        ]
        self._create_mock_db(conv_id, mock_steps)
        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 42000)

    def test_read_tokens_from_dedicated_column(self):
        """Extracts token count from dedicated token_count column in steps."""
        conv_id = "test-session-col"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (step_index INTEGER PRIMARY KEY, token_count INTEGER)")
        cur.execute("INSERT INTO steps VALUES (1, 36000)")
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 36000)

    def test_read_tokens_from_gen_metadata_table(self):
        """Extracts token count from gen_metadata table fallback."""
        conv_id = "test-session-gen-meta"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        cur.execute("INSERT INTO gen_metadata VALUES (1, ?)", (json.dumps({"num_tokens": 37500}),))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 37500)

    def test_read_tokens_from_json_metadata_column(self):
        """Extracts token count from steps.metadata JSON string."""
        conv_id = "test-session-meta-json"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata TEXT)")
        cur.execute("INSERT INTO steps VALUES (1, ?)", (json.dumps({"tokens": 48000}),))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 48000)

    def test_env_dir_resolution(self):
        """Asserts ANTIGRAVITY_CONVERSATIONS_DIR environment variable is respected."""
        conv_id = "env-resolved-session"
        self._create_mock_db(conv_id, [{"token_count": 39500}])
        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATIONS_DIR": str(self.db_dir)}):
            tokens = get_active_conversation_tokens(conv_id)
            self.assertEqual(tokens, 39500)


class TestCheckTokenProximityLogic(unittest.TestCase):
    """Verifies warning emission behavior and decisions."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_db_with_tokens(self, conv_id: str, tokens: int):
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (step_index INTEGER PRIMARY KEY, step_data TEXT)")
        payload = {"generator_metadata": {"metadata": {"value": {"message_prompts": [{"num_tokens": tokens}]}}}}
        cur.execute("INSERT INTO steps VALUES (1, ?)", (json.dumps(payload),))
        conn.commit()
        conn.close()

    def test_safe_zone_no_stderr(self):
        """Safe zone (<35k) does not emit warning to stderr."""
        conv_id = "safe-conv"
        self._create_db_with_tokens(conv_id, 25000)

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            res = check_token_proximity(conv_id, db_dir=self.db_dir)
            self.assertEqual(res["decision"], "allow")
            self.assertEqual(res["tier"], "SAFE")
            self.assertFalse(res["warned"])
            self.assertEqual(mock_err.getvalue(), "")

    def test_amber_zone_emits_stderr(self):
        """Amber zone (180k–230k) emits warning gauge to stderr without bell."""
        conv_id = "amber-conv"
        self._create_db_with_tokens(conv_id, 190000)

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            res = check_token_proximity(conv_id, db_dir=self.db_dir)
            self.assertEqual(res["decision"], "allow")
            self.assertEqual(res["tier"], "ELEVATED")
            self.assertTrue(res["warned"])
            err_out = mock_err.getvalue()
            self.assertIn("ELEVATED", err_out)
            self.assertNotIn("\a", err_out)

    def test_critical_zone_emits_red_pulse_without_bell(self):
        """Critical zone (>=230k) emits warning gauge without terminal bell (\\a)."""
        conv_id = "critical-conv"
        self._create_db_with_tokens(conv_id, 235000)

        with patch("sys.stderr", new_callable=io.StringIO) as mock_err:
            res = check_token_proximity(conv_id, db_dir=self.db_dir)
            self.assertEqual(res["decision"], "allow")
            self.assertEqual(res["tier"], "CRITICAL")
            self.assertTrue(res["warned"])
            err_out = mock_err.getvalue()
            self.assertIn("CRITICAL", err_out)
            self.assertNotIn("\a", err_out)

    def test_run_token_proximity_guard_functional(self):
        """Tests run_token_proximity_guard directly with custom stderr."""
        conv_id = "amber-direct"
        self._create_db_with_tokens(conv_id, 195000)
        custom_err = io.StringIO()

        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATIONS_DIR": str(self.db_dir)}):
            payload = {"conversationId": conv_id}
            res = run_token_proximity_guard(payload, stderr=custom_err)
            self.assertEqual(res["decision"], "allow")
            self.assertIn("ELEVATED", custom_err.getvalue())


class TestHookMainExecution(unittest.TestCase):
    """Verifies stdin/stdout protojson protocol contracts in main()."""

    def test_main_empty_stdin_allows(self):
        """Empty stdin emits {'decision': 'allow'}."""
        with patch("sys.stdin", io.StringIO("")), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data.get("decision"), "allow")

    def test_main_malformed_json_allows(self):
        """Malformed JSON on stdin emits {'decision': 'allow'} fail-open."""
        with patch("sys.stdin", io.StringIO("{bad json")), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data.get("decision"), "allow")

    def test_main_pre_tool_use_execution(self):
        """Valid PreToolUse payload emits allow decision."""
        payload = {
            "conversationId": "nonexistent-session",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}
        }
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data.get("decision"), "allow")

    def test_main_action_get_tokens(self):
        """Tests testing action 'get_tokens'."""
        payload = {"action": "get_tokens", "conversationId": "nonexistent"}
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data.get("status"), "ok")
            self.assertEqual(data.get("tokens"), 0)
            self.assertEqual(data.get("tier"), "SAFE")

    def test_main_action_render_gauge(self):
        """Tests testing action 'render_gauge'."""
        payload = {"action": "render_gauge", "tokens": 235000}
        with patch("sys.stdin", io.StringIO(json.dumps(payload))), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            data = json.loads(mock_out.getvalue().strip())
            self.assertEqual(data.get("status"), "ok")
            self.assertIn("CRITICAL", data.get("gauge"))


class TestHookRunnerIntegration(unittest.TestCase):
    """Verifies runner.py module resolution and hooks.json registration."""

    def test_runner_resolves_token_proximity(self):
        """Asserts runner resolves 'token-proximity' and aliases."""
        self.assertEqual(runner.resolve_hook_module("token-proximity"), "harness.hooks.token_proximity_guard")
        self.assertEqual(runner.resolve_hook_module("token"), "harness.hooks.token_proximity_guard")
        self.assertEqual(runner.resolve_hook_module("token_proximity_guard"), "harness.hooks.token_proximity_guard")
        self.assertEqual(runner.resolve_hook_module("token-proximity-guard"), "harness.hooks.token_proximity_guard")


def _encode_varint(val: int) -> bytes:
    """Encodes an integer into standard protobuf varint bytes."""
    res = bytearray()
    while val > 0x7F:
        res.append((val & 0x7F) | 0x80)
        val >>= 7
    res.append(val & 0x7F)
    return bytes(res)


def _encode_field(field_num: int, wire_type: int, val: Any) -> bytes:
    """Encodes a single protobuf tag, wire type, and payload."""
    tag = (field_num << 3) | wire_type
    res = bytearray(_encode_varint(tag))
    if wire_type == 0:
        res.extend(_encode_varint(int(val)))
    elif wire_type == 1:
        res.extend(val if isinstance(val, bytes) else b"\x00" * 8)
    elif wire_type == 2:
        if isinstance(val, str):
            val = val.encode("utf-8")
        res.extend(_encode_varint(len(val)))
        res.extend(val)
    elif wire_type == 5:
        res.extend(val if isinstance(val, bytes) else b"\x00" * 4)
    return bytes(res)


def build_usage_metadata_protobuf(
    prompt_tokens: Optional[int] = None,
    cached_tokens: Optional[int] = None,
    candidates_tokens: Optional[int] = None,
    total_tokens: Optional[int] = None,
    subfield_order: Optional[list[str]] = None,
    prefix_bytes: bytes = b"",
) -> bytes:
    """
    Constructs a complete protobuf metadata payload containing field 9 (UsageMetadata)
    with controllable subfields and byte ordering.
    """
    chunk = bytearray()
    order = subfield_order or ["candidates", "prompt", "total", "cached"]
    for item in order:
        if item == "candidates" and candidates_tokens is not None:
            chunk.extend(_encode_field(1, 0, candidates_tokens))
        elif item == "prompt" and prompt_tokens is not None:
            chunk.extend(_encode_field(2, 0, prompt_tokens))
        elif item == "total" and total_tokens is not None:
            chunk.extend(_encode_field(3, 0, total_tokens))
        elif item == "cached" and cached_tokens is not None:
            chunk.extend(_encode_field(5, 0, cached_tokens))

    field_9 = _encode_field(9, 2, bytes(chunk))
    return prefix_bytes + field_9


class TestSQLiteOrderingInversion(unittest.TestCase):
    """Verifies that step ordering is strictly chronological and never sorts by BLOB bytes (Defect 1)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_blob_ordering_lexicographical_inversion_resistance_idx(self):
        """
        Step 1 has high byte prefix (0xFF) with low tokens (10k).
        Step 2 has low byte prefix (0x01) with high tokens (46k).
        ORDER BY 1 DESC would select Step 1 (10k).
        ORDER BY idx DESC correctly selects Step 2 (46k).
        """
        conv_id = "test-blob-inversion-idx"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")

        # Step 1: BLOB has field 1 with 0xFF 0xFF (lexicographically greater than 0x00 0x00)
        blob_step_1 = build_usage_metadata_protobuf(prompt_tokens=10000, prefix_bytes=_encode_field(1, 2, b"\xff\xff"))
        # Step 2: BLOB has field 1 with 0x00 0x00 (lexicographically smaller)
        blob_step_2 = build_usage_metadata_protobuf(prompt_tokens=46000, prefix_bytes=_encode_field(1, 2, b"\x00\x00"))

        cur.execute("INSERT INTO steps (idx, metadata) VALUES (1, ?)", (blob_step_1,))
        cur.execute("INSERT INTO steps (idx, metadata) VALUES (2, ?)", (blob_step_2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 46000, "Must retrieve latest chronological step (idx=2), not 0xFF-prefixed step 1")

    def test_blob_ordering_fallback_step_index(self):
        """Tests chronological ordering when primary key is named 'step_index'."""
        conv_id = "test-blob-inversion-step-index"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (step_index INTEGER PRIMARY KEY, metadata BLOB)")

        blob_1 = build_usage_metadata_protobuf(prompt_tokens=12000, prefix_bytes=_encode_field(1, 2, b"\xfe\x00"))
        blob_2 = build_usage_metadata_protobuf(prompt_tokens=38000, prefix_bytes=_encode_field(1, 2, b"\x02\x00"))
        cur.execute("INSERT INTO steps (step_index, metadata) VALUES (1, ?)", (blob_1,))
        cur.execute("INSERT INTO steps (step_index, metadata) VALUES (2, ?)", (blob_2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 38000)

    def test_blob_ordering_fallback_rowid(self):
        """Tests fallback to rowid DESC when neither idx nor step_index column is declared."""
        conv_id = "test-blob-inversion-rowid"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (metadata BLOB)")

        blob_1 = build_usage_metadata_protobuf(prompt_tokens=15000, prefix_bytes=_encode_field(1, 2, b"\xfe\x00"))
        blob_2 = build_usage_metadata_protobuf(prompt_tokens=47000, prefix_bytes=_encode_field(1, 2, b"\x02\x00"))
        cur.execute("INSERT INTO steps (metadata) VALUES (?)", (blob_1,))
        cur.execute("INSERT INTO steps (metadata) VALUES (?)", (blob_2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 47000)

    def test_step_data_json_ordering_by_idx(self):
        """Verifies step_data JSON column orders by idx rather than string key sorting."""
        conv_id = "test-json-inversion"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_data TEXT)")

        # Step 1 starts with 'z_' (alphabetically after 'a_')
        s1 = json.dumps({"z_prop": 1, "tokens": 15000})
        s2 = json.dumps({"a_prop": 1, "tokens": 41000})
        cur.execute("INSERT INTO steps (idx, step_data) VALUES (1, ?)", (s1,))
        cur.execute("INSERT INTO steps (idx, step_data) VALUES (2, ?)", (s2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 41000)

    def test_gen_metadata_ordering_by_idx_and_rowid(self):
        """Verifies gen_metadata table orders by idx DESC or rowid DESC."""
        conv_id = "test-gen-meta-ordering"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")

        blob_1 = build_usage_metadata_protobuf(prompt_tokens=11000, prefix_bytes=_encode_field(1, 2, b"\xff\xff"))
        blob_2 = build_usage_metadata_protobuf(prompt_tokens=39000, prefix_bytes=_encode_field(1, 2, b"\x01\x00"))
        cur.execute("INSERT INTO gen_metadata (idx, data) VALUES (1, ?)", (blob_1,))
        cur.execute("INSERT INTO gen_metadata (idx, data) VALUES (2, ?)", (blob_2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 39000)


class TestVertexContextCacheProtobuf(unittest.TestCase):
    """Verifies protobuf UsageMetadata extraction and context cache summation (Defect 2)."""

    def test_extract_tokens_prompt_only_no_cache(self):
        """Standard prompt tokens without context caching."""
        payload = build_usage_metadata_protobuf(prompt_tokens=25000)
        self.assertEqual(extract_tokens_from_protobuf_metadata(payload), 25000)

    def test_extract_tokens_cache_only_no_prompt(self):
        """Context caching hits without uncached delta."""
        payload = build_usage_metadata_protobuf(cached_tokens=42000)
        self.assertEqual(extract_tokens_from_protobuf_metadata(payload), 42000)

    def test_extract_tokens_summation_live_step_91_reproduction(self):
        """
        Exact PM live scenario:
        promptTokenCount (subfield 2) = 2,879
        cachedContentTokenCount (subfield 5) = 94,046
        Expected Total = 96,925
        """
        payload = build_usage_metadata_protobuf(prompt_tokens=2879, cached_tokens=94046)
        self.assertEqual(extract_tokens_from_protobuf_metadata(payload), 96925)

    def test_extract_tokens_subfield_reverse_order(self):
        """Asserts order invariance when subfield 5 precedes subfield 2."""
        payload = build_usage_metadata_protobuf(
            prompt_tokens=10000,
            cached_tokens=50000,
            subfield_order=["cached", "prompt"],
        )
        self.assertEqual(extract_tokens_from_protobuf_metadata(payload), 60000)

    def test_extract_tokens_ignores_candidates_and_total_tokens(self):
        """Ensures subfield 1 (candidates) and subfield 3 (total) do not corrupt input token sum."""
        payload = build_usage_metadata_protobuf(
            candidates_tokens=1500,
            prompt_tokens=3000,
            total_tokens=99999,
            cached_tokens=45000,
        )
        # Should sum prompt (3000) + cached (45000) = 48000
        self.assertEqual(extract_tokens_from_protobuf_metadata(payload), 48000)

    def test_extract_tokens_corrupted_or_truncated_safe(self):
        """Asserts zero-crash fail-open behavior on corrupted or invalid payloads."""
        self.assertEqual(extract_tokens_from_protobuf_metadata(b""), 0)
        self.assertEqual(extract_tokens_from_protobuf_metadata(None), 0)
        self.assertEqual(extract_tokens_from_protobuf_metadata("not_bytes"), 0)
        self.assertEqual(extract_tokens_from_protobuf_metadata(b"\x4a\x05\x10\xff"), 0)

    def test_end_to_end_context_cache_triggers_critical_urgency(self):
        """End-to-end integration test asserting CRITICAL urgency tier when cache hits exceed 45k."""
        with tempfile.TemporaryDirectory() as td:
            db_dir = Path(td)
            conv_id = "test-session-cache-critical"
            db_path = db_dir / f"{conv_id}.db"
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()
            cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")

            # 2,879 uncached + 232,000 cached = 234,879 total tokens (>230k CRITICAL)
            pb = build_usage_metadata_protobuf(prompt_tokens=2879, cached_tokens=232000)
            cur.execute("INSERT INTO steps (idx, metadata) VALUES (1, ?)", (pb,))
            conn.commit()
            conn.close()

            res = check_token_proximity(conv_id, db_dir=db_dir, emit_stderr=False)
            self.assertEqual(res["decision"], "allow")
            self.assertEqual(res["tokens"], 234879)
            self.assertEqual(res["tier"], "CRITICAL")
            self.assertTrue(res["warned"])


class TestCheckpointStepTypeRecognition(unittest.TestCase):
    """Verifies that compaction checkpoints (step_type = 23) boundary scans correctly (Defect 3)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_checkpoint_step_type_constant_and_helper(self):
        """Asserts CHECKPOINT_STEP_TYPE == 23 and is_checkpoint_step correctly classifies enums."""
        self.assertEqual(CHECKPOINT_STEP_TYPE, 23)
        self.assertTrue(is_checkpoint_step(23))
        self.assertTrue(is_checkpoint_step("23"))
        self.assertFalse(is_checkpoint_step(4))
        self.assertFalse(is_checkpoint_step("4"))
        self.assertFalse(is_checkpoint_step(15))
        self.assertFalse(is_checkpoint_step(None))
        self.assertFalse(is_checkpoint_step("invalid"))

    def test_checkpoint_step_type_23_stops_backward_scan(self):
        """
        Step 1 (idx=1, step_type=15): 48,000 tokens (Pre-compaction)
        Step 2 (idx=2, step_type=23): Compaction Checkpoint (no tokens)
        Step 3 (idx=3, step_type=14): User Turn post-compaction (no tokens)
        Querying at Step 3 must stop scanning at Step 2 and NOT report Step 1's 48k tokens.
        """
        conv_id = "test-checkpoint-boundary"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")

        pb_step_1 = build_usage_metadata_protobuf(prompt_tokens=48000)
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (1, 15, ?)", (pb_step_1,))
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (2, 23, NULL)")
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (3, 14, NULL)")
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 0, "Scan must not bleed past step_type 23 compaction checkpoint into pre-compaction history")

    def test_checkpoint_step_type_23_with_post_compaction_model_step(self):
        """
        Step 1 (idx=1, step_type=15): 49,000 tokens (Pre-compaction)
        Step 2 (idx=2, step_type=23): Compaction Checkpoint
        Step 3 (idx=3, step_type=15): 14,000 tokens (Post-compaction model step)
        Querying must return 14,000 tokens (SAFE tier).
        """
        conv_id = "test-checkpoint-post-model"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")

        pb_1 = build_usage_metadata_protobuf(prompt_tokens=49000)
        pb_3 = build_usage_metadata_protobuf(prompt_tokens=14000)
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (1, 15, ?)", (pb_1,))
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (2, 23, NULL)")
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (3, 15, ?)", (pb_3,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 14000)

    def test_step_type_4_is_not_treated_as_checkpoint(self):
        """
        Step 1 (idx=1, step_type=15): 38,000 tokens
        Step 2 (idx=2, step_type=4): Non-checkpoint step in Antigravity (no tokens)
        Step 3 (idx=3, step_type=14): User turn (no tokens)
        Since step_type = 4 is NOT a checkpoint, scan continues and returns 38,000 tokens.
        """
        conv_id = "test-step-type-4-non-checkpoint"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")

        pb_1 = build_usage_metadata_protobuf(prompt_tokens=38000)
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (1, 15, ?)", (pb_1,))
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (2, 4, NULL)")
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (3, 14, NULL)")
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 38000, "step_type = 4 must not halt backward scan")

    def test_missing_step_type_column_schema_resilience(self):
        """Verifies backward compatibility when steps table lacks step_type column."""
        conv_id = "test-no-step-type"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")

        pb = build_usage_metadata_protobuf(prompt_tokens=36000)
        cur.execute("INSERT INTO steps (idx, metadata) VALUES (1, ?)", (pb,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 36000)

    def test_checkpoint_in_step_data_json(self):
        """Verifies checkpoint barrier in step_data JSON format."""
        conv_id = "test-checkpoint-json"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_data TEXT)")

        s1 = json.dumps({"step_type": 15, "tokens": 45000})
        s2 = json.dumps({"step_type": 23, "summary": "compacted"})
        cur.execute("INSERT INTO steps (idx, step_data) VALUES (1, ?)", (s1,))
        cur.execute("INSERT INTO steps (idx, step_data) VALUES (2, ?)", (s2,))
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 0, "JSON step_type 23 must act as compaction barrier")

    def test_checkpoint_in_dedicated_token_column(self):
        """Verifies checkpoint barrier when steps table has dedicated token column."""
        conv_id = "test-checkpoint-col"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, step_type INTEGER)")

        cur.execute("INSERT INTO steps VALUES (1, 48000, 15)")
        cur.execute("INSERT INTO steps VALUES (2, NULL, 23)")
        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 0, "Dedicated token column query must respect checkpoint barrier")

    def test_tokens_resolved_with_many_intermediate_tool_steps(self):
        """
        Issue #82: Asserts token count is resolved even when >10 tool steps
        (e.g. 19 tool steps of step_type=14 without token metadata) intervene
        between the latest PLANNER_RESPONSE (step_type=15) and the latest step.
        """
        conv_id = "test-many-tool-steps"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")

        # Step 1: PLANNER_RESPONSE with 42,000 tokens
        val = 42000
        varint_bytes = bytearray()
        while val > 0x7F:
            varint_bytes.append((val & 0x7F) | 0x80)
            val >>= 7
        varint_bytes.append(val)
        chunk = bytearray([0x10]) + varint_bytes
        pb_tokens = bytearray([0x4A, len(chunk)]) + chunk

        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (1, 15, ?)", (bytes(pb_tokens),))

        # Steps 2 to 20: 19 intermediate tool steps (step_type=14, no token metadata)
        for i in range(2, 21):
            cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (?, 14, NULL)", (i,))

        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 42000, "Should resolve 42,000 tokens despite 19 intervening tool steps")

    def test_checkpoint_barrier_respected_with_many_intermediate_tool_steps(self):
        """
        Issue #82: Asserts compaction checkpoint (step_type=23) barrier halts backward scan
        even when >10 tool steps intervene after the checkpoint.
        """
        conv_id = "test-checkpoint-many-tool-steps"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")

        # Step 1: PLANNER_RESPONSE with 45,000 tokens (Pre-compaction)
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (1, 15, ?)", (b"dummy_meta",))
        # Step 2: Compaction checkpoint
        cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (2, 23, NULL)")
        # Steps 3 to 20: 18 tool steps after checkpoint
        for i in range(3, 21):
            cur.execute("INSERT INTO steps (idx, step_type, metadata) VALUES (?, 14, NULL)", (i,))

        conn.commit()
        conn.close()

        tokens = get_active_conversation_tokens(conv_id, db_dir=self.db_dir)
        self.assertEqual(tokens, 0, "Checkpoint barrier must return 0 despite 18 intervening tool steps")


class TestTokenBurnVelocity(unittest.TestCase):
    """Hermetic unit tests for differential token burn rate velocity and compaction projection (Issue #68)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_multi_step_timestamp_burn_rate_calculation(self):
        """Verifies (delta_tokens / delta_time_s) * 60 calculation across timestamped steps."""
        conv_id = "test-velocity-multistep"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        # Step 1: at t=0s, 10,000 tokens
        # Step 2: at t=60s, 12,000 tokens (diff: 2,000 tokens over 60s -> 2,000 tok/min)
        cur.execute("INSERT INTO steps VALUES (1, 10000, '2026-10-27 12:00:00')")
        cur.execute("INSERT INTO steps VALUES (2, 12000, '2026-10-27 12:01:00')")
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["tokens"], 12000)
        self.assertAlmostEqual(vel["burn_rate_tokens_per_min"], 2000.0, places=1)
        self.assertEqual(vel["velocity_tier"], "ELEVATED")
        # mins_to_compaction = (230000 - 12000) / 2000 = 109.0
        self.assertIsNotNone(vel["mins_to_compaction"])
        self.assertAlmostEqual(vel["mins_to_compaction"], 109.0, places=1)
        self.assertAlmostEqual(vel["mins_to_50k"], 109.0, places=1)
        # mins_to_100k = (100000 - 12000) / 2000 = 44.0
        self.assertIsNotNone(vel["mins_to_100k"])
        self.assertAlmostEqual(vel["mins_to_100k"], 44.0, places=1)

    def test_single_step_fallback(self):
        """Single step yields 0.0 burn rate, None projections, and SAFE tier."""
        conv_id = "test-velocity-single"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        cur.execute("INSERT INTO steps VALUES (1, 25000, '2026-10-27 12:00:00')")
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["tokens"], 25000)
        self.assertEqual(vel["burn_rate_tokens_per_min"], 0.0)
        self.assertIsNone(vel["mins_to_50k"])
        self.assertIsNone(vel["mins_to_100k"])
        self.assertEqual(vel["velocity_tier"], "SAFE")

    def test_missing_timestamp_fallback(self):
        """Multiple steps with missing timestamps yield 0.0 burn rate and SAFE tier."""
        conv_id = "test-velocity-no-ts"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        cur.execute("INSERT INTO steps VALUES (1, 10000, NULL)")
        cur.execute("INSERT INTO steps VALUES (2, 20000, NULL)")
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["tokens"], 20000)
        self.assertEqual(vel["burn_rate_tokens_per_min"], 0.0)
        self.assertIsNone(vel["mins_to_50k"])
        self.assertEqual(vel["velocity_tier"], "SAFE")

    def test_threshold_classifications(self):
        """Validates velocity tier classification boundaries: <2000 SAFE, 2000-4000 ELEVATED, >=4000 CRITICAL."""
        self.assertEqual(MAX_SAFE_BURN_RATE_PER_MIN, 2000.0)
        self.assertEqual(CRITICAL_BURN_RATE_PER_MIN, 4000.0)

        # Critical: 4500 tok/min
        conv_crit = "test-velocity-crit"
        db_path = self.db_dir / f"{conv_crit}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        cur.execute("INSERT INTO steps VALUES (1, 10000, '2026-10-27 12:00:00')")
        cur.execute("INSERT INTO steps VALUES (2, 14500, '2026-10-27 12:01:00')")
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_crit, db_dir=self.db_dir)
        self.assertAlmostEqual(vel["burn_rate_tokens_per_min"], 4500.0, places=1)
        self.assertEqual(vel["velocity_tier"], "CRITICAL")

    def test_compaction_projection_clamping(self):
        """Tokens >= 230,000 clamp mins_to_compaction to 0.0, and tokens >= 100,000 clamp mins_to_100k to 0.0."""
        conv_id = "test-velocity-clamped"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        cur.execute("INSERT INTO steps VALUES (1, 230000, '2026-10-27 12:00:00')")
        cur.execute("INSERT INTO steps VALUES (2, 233000, '2026-10-27 12:01:00')")
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["tokens"], 233000)
        self.assertEqual(vel["mins_to_compaction"], 0.0)
        self.assertEqual(vel["mins_to_50k"], 0.0)
        self.assertEqual(vel["mins_to_100k"], 0.0)

    def test_gauge_formatting_with_velocity(self):
        """Asserts velocity badge is rendered in format_terminal_gauge."""
        gauge = format_terminal_gauge(
            38420,
            burn_rate=1850.0,
            mins_to_compaction=6.2,
            velocity_tier="ELEVATED",
        )
        self.assertIn("38,420 / 256,000 (15.0%)", gauge)
        self.assertIn("(+1,850 tok/min | ~6m to 230k)", gauge)
        self.assertIn("ELEVATED", gauge)

    def test_urgency_warning_triggered_by_rapid_burn(self):
        """Tokens below amber (<35,000) trigger warning when burn rate >= 2000."""
        conv_id = "test-rapid-burn-warning"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        # 15,000 tokens growing to 18,000 in 60s (3,000 tok/min)
        cur.execute("INSERT INTO steps VALUES (1, 15000, '2026-10-27 12:00:00')")
        cur.execute("INSERT INTO steps VALUES (2, 18000, '2026-10-27 12:01:00')")
        conn.commit()
        conn.close()

        res = check_token_proximity(conv_id, db_dir=self.db_dir, emit_stderr=False)
        self.assertEqual(res["decision"], "allow")
        self.assertEqual(res["tokens"], 18000)
        self.assertTrue(res["warned"], "Rapid burn (3000 tok/min) must trigger warning despite tokens < 35k")
        self.assertEqual(res["velocity"]["velocity_tier"], "ELEVATED")


class TestDynamicContextWindowScaling(unittest.TestCase):
    """Track 6: Dynamic maxContextTokens protobuf/JSON probing and threshold scaling."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def _build_gen_metadata_cwm_protobuf(
        estimated_tokens: Optional[int] = None,
        max_context_tokens: Optional[int] = None,
        outer_mode: str = "canonical",
    ) -> bytes:
        cwm = bytearray()
        if estimated_tokens is not None:
            cwm.extend(_encode_field(1, 0, estimated_tokens))
        if max_context_tokens is not None:
            cwm.extend(_encode_field(4, 0, max_context_tokens))
        f10 = _encode_field(10, 2, bytes(cwm))
        if outer_mode == "direct_10":
            return f10
        f9 = _encode_field(9, 2, f10)
        if outer_mode == "f9_f10":
            return f9
        return _encode_field(1, 2, f9)

    def test_extract_context_window_from_protobuf_metadata_variants(self):
        """Decodes field 1 -> field 9 -> field 10, field 9 -> field 10, direct field 10, and avoids UsageMetadata collision."""
        from harness.hooks.token_proximity_guard import extract_context_window_from_protobuf_metadata

        # 1. Canonical gen_metadata protobuf (field 1 -> field 9 -> field 10)
        pb_512k = self._build_gen_metadata_cwm_protobuf(estimated_tokens=374475, max_context_tokens=512000)
        self.assertEqual(extract_context_window_from_protobuf_metadata(pb_512k), (374475, 512000))
        self.assertEqual(extract_tokens_from_protobuf_metadata(pb_512k), 374475)

        # 2. Direct field 9 -> field 10 and direct field 10
        pb_f9 = self._build_gen_metadata_cwm_protobuf(estimated_tokens=450000, max_context_tokens=1000000, outer_mode="f9_f10")
        self.assertEqual(extract_context_window_from_protobuf_metadata(pb_f9), (450000, 1000000))

        pb_f10 = self._build_gen_metadata_cwm_protobuf(estimated_tokens=120000, max_context_tokens=512000, outer_mode="direct_10")
        self.assertEqual(extract_context_window_from_protobuf_metadata(pb_f10), (120000, 512000))

        # 3. Non-message field 1 bytes (e.g. b"\xff\xff") + UsageMetadata field 9 -> {2, 5}
        usage_pb = build_usage_metadata_protobuf(prompt_tokens=10000, prefix_bytes=_encode_field(1, 2, b"\xff\xff"))
        self.assertEqual(extract_context_window_from_protobuf_metadata(usage_pb), (0, 0))
        self.assertEqual(extract_tokens_from_protobuf_metadata(usage_pb), 10000)

    def test_scaled_thresholds_and_urgency_tier(self):
        """512k scales to (360k, 460k) so 374,475 tokens is ELEVATED, not CRITICAL."""
        from harness.hooks.token_proximity_guard import get_scaled_thresholds

        self.assertEqual(get_scaled_thresholds(None), (180000, 230000))
        self.assertEqual(get_scaled_thresholds(256000), (180000, 230000))
        self.assertEqual(get_scaled_thresholds(512000), (360000, 460000))
        amber_1m, red_1m = get_scaled_thresholds(1000000)
        self.assertEqual(amber_1m, int(round(1000000 * 180000 / 256000)))
        self.assertEqual(red_1m, int(round(1000000 * 230000 / 256000)))

        # 374,475 on 256k is CRITICAL, but on 512k is ELEVATED
        self.assertEqual(get_urgency_tier(374475), "CRITICAL")
        self.assertEqual(get_urgency_tier(374475, max_context_tokens=512000), "ELEVATED")
        self.assertEqual(get_urgency_tier(460000, max_context_tokens=512000), "CRITICAL")

    def test_db_reads_both_steps_and_gen_metadata_protobuf_512k(self):
        """Inspects gen_metadata even when steps yielded tokens, preserving 512k capacity."""
        from harness.hooks.token_proximity_guard import get_active_conversation_context_window

        conv_id = "test-512k-steps-plus-gen-meta"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        # steps has 370k UsageMetadata
        conn.execute("INSERT INTO steps VALUES (1, 15, ?)", (build_usage_metadata_protobuf(prompt_tokens=370000),))
        # gen_metadata has 374,475 / 512,000
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (self._build_gen_metadata_cwm_protobuf(estimated_tokens=374475, max_context_tokens=512000),),
        )
        conn.commit()
        conn.close()

        ctx_win = get_active_conversation_context_window(conv_id, db_dir=self.db_dir)
        # Authoritative UsageMetadata (370k) takes precedence over inflated pre-call gen_metadata (374,475)
        self.assertEqual(ctx_win["tokens"], 370000)
        self.assertEqual(ctx_win["raw_estimated_tokens"], 374475)
        self.assertFalse(ctx_win["is_provisional"])
        self.assertEqual(ctx_win["max_context_tokens"], 512000)
        self.assertEqual(ctx_win["amber_threshold"], 360000)
        self.assertEqual(ctx_win["red_threshold"], 460000)
        self.assertEqual(ctx_win["compaction_threshold"], 460000)
        self.assertTrue(ctx_win["has_explicit_max_context"])

        res = check_token_proximity(conv_id, db_dir=self.db_dir, emit_stderr=False)
        self.assertEqual(res["tier"], "ELEVATED")
        self.assertEqual(res["max_context_tokens"], 512000)

    def test_checkpoint_barrier_resets_tokens_but_keeps_max_context(self):
        """When steps hit CHECKPOINT (23), active tokens reset to 0 while max_context_tokens remains 512000."""
        from harness.hooks.token_proximity_guard import get_active_conversation_context_window

        conv_id = "test-512k-checkpoint-barrier"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        conn.execute("INSERT INTO steps VALUES (1, 15, ?)", (build_usage_metadata_protobuf(prompt_tokens=370000),))
        conn.execute("INSERT INTO steps VALUES (2, 23, NULL)")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (self._build_gen_metadata_cwm_protobuf(estimated_tokens=374475, max_context_tokens=512000),),
        )
        conn.commit()
        conn.close()

        ctx_win = get_active_conversation_context_window(conv_id, db_dir=self.db_dir)
        self.assertEqual(ctx_win["tokens"], 0)
        self.assertEqual(ctx_win["max_context_tokens"], 512000)
        self.assertEqual(ctx_win["compaction_threshold"], 460000)

    def test_velocity_and_gauge_scale_to_512k(self):
        """Velocity compaction ETA and terminal gauge render against 460k / 512,000."""
        conv_id = "test-velocity-512k"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO steps VALUES (1, 360000, '2026-10-27 12:00:00')")
        conn.execute("INSERT INTO steps VALUES (2, 370000, '2026-10-27 12:05:00')")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 370000, "maxContextTokens": 512000}}}),),
        )
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["max_context_tokens"], 512000)
        self.assertEqual(vel["compaction_threshold"], 460000)
        # burn_rate = 10000 / 5min = 2000 tok/min; (460000 - 370000) / 2000 = 45.0 mins
        self.assertAlmostEqual(vel["burn_rate_tokens_per_min"], 2000.0, places=1)
        self.assertAlmostEqual(vel["mins_to_compaction"], 45.0, places=1)

        gauge = format_terminal_gauge(
            370000,
            threshold=512000,
            burn_rate=vel["burn_rate_tokens_per_min"],
            mins_to_compaction=vel["mins_to_compaction"],
        )
        self.assertIn("370,000 / 512,000", gauge)
        self.assertIn("~45m to 460k", gauge)
        self.assertIn("ELEVATED", gauge)
        self.assertNotIn("\a", gauge)

    def test_main_and_run_guard_scale_to_512k(self):
        """run_token_proximity_guard and main() actions (get_tokens, render_gauge) honor 512k window."""
        conv_id = "test-main-512k"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 374475, "maxContextTokens": 512000}}}),),
        )
        conn.commit()
        conn.close()

        with patch.dict(os.environ, {"AGYIS_CONVERSATIONS_DIR": str(self.db_dir)}):
            err_buf = io.StringIO()
            res = run_token_proximity_guard({"conversationId": conv_id}, stderr=err_buf)
            self.assertEqual(res, {"decision": "allow"})
            self.assertIn("374,475 / 512,000", err_buf.getvalue())
            self.assertIn("ELEVATED", err_buf.getvalue())
            self.assertNotIn("\a", err_buf.getvalue())

            with patch("sys.stdin", io.StringIO(json.dumps({"action": "get_tokens", "conversationId": conv_id}))), patch(
                "sys.stdout", new_callable=io.StringIO
            ) as mock_out:
                guard_main()
                data = json.loads(mock_out.getvalue().strip())
                self.assertEqual(data["tokens"], 374475)
                self.assertEqual(data["max_context_tokens"], 512000)
                self.assertEqual(data["tier"], "ELEVATED")

        with patch(
            "sys.stdin",
            io.StringIO(json.dumps({"action": "render_gauge", "tokens": 374475, "max_context_tokens": 512000})),
        ), patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            guard_main()
            gdata = json.loads(mock_out.getvalue().strip())
            self.assertIn("374,475 / 512,000", gdata["gauge"])
            self.assertIn("ELEVATED", gdata["gauge"])

    def test_post_compaction_step_data_tokens_not_cleared_by_metadata_scan(self):
        """Block 1.3 metadata scan for maxContextTokens must not set checkpoint_hit when tokens_found > 0 from Block 1.1."""
        from harness.hooks.token_proximity_guard import get_active_conversation_context_window

        conv_id = "test-512k-post-compaction-step-data"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT, metadata BLOB)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        conn.execute("INSERT INTO steps VALUES (1, 15, ?, NULL)", (json.dumps({"tokens": 450000}),))
        conn.execute("INSERT INTO steps VALUES (2, 23, NULL, NULL)")
        conn.execute("INSERT INTO steps VALUES (3, 15, ?, NULL)", (json.dumps({"tokens": 25000}),))
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (self._build_gen_metadata_cwm_protobuf(estimated_tokens=None, max_context_tokens=512000),),
        )
        conn.commit()
        conn.close()

        ctx_win = get_active_conversation_context_window(conv_id, db_dir=self.db_dir)
        self.assertEqual(ctx_win["tokens"], 25000)
        self.assertEqual(ctx_win["max_context_tokens"], 512000)

    def test_burn_rate_critical_clamped_below_25_percent_fill_in_gauge_display(self):
        """High burn rate below 25% fill clamps CRITICAL display tier to ELEVATED unless ETA <= 5m."""
        from harness.trajectory.health import resolve_display_velocity_tier

        self.assertEqual(resolve_display_velocity_tier(48_353, 512_000, "CRITICAL", 28.0), "ELEVATED")
        self.assertEqual(resolve_display_velocity_tier(128_000, 512_000, "CRITICAL", 28.0), "CRITICAL")
        self.assertEqual(resolve_display_velocity_tier(20_000, 512_000, "CRITICAL", 4.5), "CRITICAL")

        gauge_low_fill = format_terminal_gauge(
            48_353,
            threshold=512_000,
            burn_rate=21_599.0,
            mins_to_compaction=19.0,
            velocity_tier="CRITICAL",
        )
        self.assertIn("+21,599 tok/min", gauge_low_fill)
        self.assertIn("~19m to 460k", gauge_low_fill)
        self.assertIn(" - ELEVATED", gauge_low_fill)
        self.assertNotIn(" - CRITICAL", gauge_low_fill)

        conv_id = "test-low-fill-fast-burn"
        db_path = self.db_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO steps VALUES (1, 40000, '2026-10-27 12:00:00')")
        conn.execute("INSERT INTO steps VALUES (2, 48000, '2026-10-27 12:01:00')")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 48000, "maxContextTokens": 512000}}}),),
        )
        conn.commit()
        conn.close()

        vel = get_active_conversation_token_velocity(conv_id, db_dir=self.db_dir)
        self.assertEqual(vel["velocity_tier"], "CRITICAL")

        with patch.dict(os.environ, {"AGYIS_CONVERSATIONS_DIR": str(self.db_dir)}):
            err_buf = io.StringIO()
            run_token_proximity_guard({"conversationId": conv_id}, stderr=err_buf)
            rendered = err_buf.getvalue()
            self.assertIn("+8,000 tok/min", rendered)
            self.assertIn("ELEVATED", rendered)
            self.assertNotIn("CRITICAL", rendered)

        with self.subTest("flock_cooldown_across_parallel_calls_and_triggers"):
            from concurrent.futures import ThreadPoolExecutor
            import time

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db_dir = root / "convs"
                state_dir = root / "state"
                db_dir.mkdir(parents=True, exist_ok=True)
                state_dir.mkdir(parents=True, exist_ok=True)

                cid_par = "aaaaaaaa-9999-4999-8999-000000000001"
                p_db = db_dir / f"{cid_par}.db"
                c_par = sqlite3.connect(p_db)
                c_par.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
                c_par.execute("INSERT INTO steps VALUES (1, 15, ?)", (json.dumps({"step_type": 15, "token_count": 195_000}),))
                c_par.commit()
                c_par.close()

                def _call_guard(_idx: int) -> str:
                    buf = io.StringIO()
                    run_token_proximity_guard(
                        {"conversationId": cid_par},
                        stderr=buf,
                        state_dir=state_dir,
                    )
                    return buf.getvalue()

                with patch.dict(os.environ, {"AGYIS_CONVERSATIONS_DIR": str(db_dir), "AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        outs = list(pool.map(_call_guard, range(8)))
                    emitted = [o for o in outs if o.strip()]
                    self.assertEqual(len(emitted), 1)
                    self.assertTrue((state_dir / f".token_gauge_{cid_par}.json").is_file())

                    # Within <5 steps on same tier -> suppressed
                    c_step3 = sqlite3.connect(p_db)
                    for i in range(2, 4):
                        c_step3.execute("INSERT INTO steps VALUES (?, 15, ?)", (i, json.dumps({"step_type": 15, "token_count": 195_000})))
                    c_step3.commit()
                    c_step3.close()
                    err_s3 = io.StringIO()
                    run_token_proximity_guard({"conversationId": cid_par}, stderr=err_s3, state_dir=state_dir)
                    self.assertEqual(err_s3.getvalue(), "")

                    # >=5 steps on same tier -> re-emits
                    c_step6 = sqlite3.connect(p_db)
                    for i in range(4, 7):
                        c_step6.execute("INSERT INTO steps VALUES (?, 15, ?)", (i, json.dumps({"step_type": 15, "token_count": 195_000})))
                    c_step6.commit()
                    c_step6.close()
                    err_s6 = io.StringIO()
                    run_token_proximity_guard({"conversationId": cid_par}, stderr=err_s6, state_dir=state_dir)
                    self.assertIn("ELEVATED", err_s6.getvalue())

                    # Escalation ELEVATED -> CRITICAL at same step emits immediately
                    c_esc = sqlite3.connect(p_db)
                    c_esc.execute("INSERT INTO steps VALUES (7, 15, ?)", (json.dumps({"step_type": 15, "token_count": 235_000}),))
                    c_esc.commit()
                    c_esc.close()
                    err_crit = io.StringIO()
                    run_token_proximity_guard({"conversationId": cid_par}, stderr=err_crit, state_dir=state_dir)
                    self.assertIn("CRITICAL", err_crit.getvalue())

        with self.subTest("eff_checkpoint_steps_clamp_fix_when_invocation_num_below_start_idx"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db_dir = root / "convs"
                state_dir = root / "state"
                db_dir.mkdir(parents=True, exist_ok=True)
                state_dir.mkdir(parents=True, exist_ok=True)

                cid_clamp = "bbbbbbbb-9999-4999-8999-000000000002"
                p_db = db_dir / f"{cid_clamp}.db"
                c_clamp = sqlite3.connect(p_db)
                c_clamp.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
                for i in range(1, 150):
                    c_clamp.execute("INSERT INTO steps VALUES (?, ?, ?)", (i, 15, json.dumps({"step_type": 15, "token_count": 10_000})))
                c_clamp.execute("INSERT INTO steps VALUES (150, 23, ?)", (json.dumps({"step_type": 23}),))
                for i in range(151, 236):
                    c_clamp.execute("INSERT INTO steps VALUES (?, ?, ?)", (i, 15, json.dumps({"step_type": 15, "token_count": 15_000})))
                c_clamp.commit()
                c_clamp.close()

                with patch.dict(os.environ, {"AGYIS_CONVERSATIONS_DIR": str(db_dir), "AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                    err_clamp = io.StringIO()
                    run_token_proximity_guard(
                        {"conversationId": cid_clamp, "invocationNum": 2, "role": "deep_execution"},
                        stderr=err_clamp,
                        state_dir=state_dir,
                    )
                    self.assertIn("[CHECKPOINT HORIZON: 85/80 STEPS]", err_clamp.getvalue())

        with self.subTest("workspace_based_cid_resolution_when_omitted_in_payload"):
            from harness.trajectory.sqlite_reader import read_active_workspace_cid

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                app_dir = root / "app"
                db_dir = app_dir / "conversations"
                state_dir = root / "state"
                ws_dir = root / "repo_ws"
                app_dir.mkdir(parents=True, exist_ok=True)
                db_dir.mkdir(parents=True, exist_ok=True)
                state_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                cid_ws = "cccccccc-9999-4999-8999-000000000003"
                sum_db = app_dir / "conversation_summaries.db"
                sc = sqlite3.connect(sum_db)
                sc.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, last_modified_time REAL, killed INTEGER)")
                sc.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, 0)", (cid_ws, json.dumps([ws_dir.as_uri()]), time.time()))
                sc.commit()
                sc.close()

                conv_db = db_dir / f"{cid_ws}.db"
                cc = sqlite3.connect(conv_db)
                cc.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
                cc.execute("INSERT INTO steps VALUES (1, 15, ?)", (json.dumps({"step_type": 15, "token_count": 235_000}),))
                cc.commit()
                cc.close()

                with patch.dict(os.environ, {
                    "AGYIS_APP_DATA_DIR": str(app_dir),
                    "AGYIS_CONVERSATIONS_DIR": str(db_dir),
                    "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                }):
                    self.assertEqual(read_active_workspace_cid(ws_dir), cid_ws)
                    err_ws = io.StringIO()
                    run_token_proximity_guard({"workspace": str(ws_dir)}, stderr=err_ws, state_dir=state_dir)
                    self.assertIn("CRITICAL", err_ws.getvalue())

        with self.subTest("boolean_fields_ignored_and_state_dir_forwarded_to_role_resolution"):
            from harness.hooks.token_proximity_guard import _extract_payload_step

            self.assertIsNone(_extract_payload_step({"step_count": True, "invocationNum": False}))

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db_dir = root / "convs"
                custom_state = root / "custom_state"
                db_dir.mkdir(parents=True, exist_ok=True)
                custom_state.mkdir(parents=True, exist_ok=True)
                cid_sd = "dddddddd-9999-4999-8999-000000000004"

                (custom_state / f"role_state_{cid_sd}.json").write_text(
                    json.dumps({
                        "conversation_id": cid_sd,
                        "checkpoint": 0,
                        "role": "deep_execution",
                        "pinned_role": "deep_execution",
                        "agent_name": "builder",
                        "source": "crosstalk_role",
                        "is_fallback": False,
                    }),
                    encoding="utf-8",
                )

                with patch.dict(os.environ, {"AGYIS_CONVERSATIONS_DIR": str(db_dir), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                    err_sd = io.StringIO()
                    run_token_proximity_guard(
                        {"conversationId": cid_sd, "step_count": 85, "checkpoint_index": True},
                        stderr=err_sd,
                        state_dir=custom_state,
                    )
                    self.assertIn("[CHECKPOINT HORIZON: 85/80 STEPS]", err_sd.getvalue())
                    gauge_data = json.loads((custom_state / f".token_gauge_{cid_sd}.json").read_text(encoding="utf-8"))
                    self.assertEqual(gauge_data["checkpoint"], 0)


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from contextlib import closing
from harness.hooks.token_proximity_guard import (
    _velocity_from_telemetry_db,
    format_terminal_gauge,
    run_token_proximity_guard,
)

class _FakeTtyBuffer(io.StringIO):
    """Minimal StringIO stub reporting isatty() == True for ANSI TTY tests."""

    def isatty(self) -> bool:
        return True


class TestTokenGaugeAndBelRemoval(unittest.TestCase):
    """Verifies zero ASCII BEL and Orbital Aegis TrueColor / 256 / NO_COLOR gauge modes."""

    def test_no_color_and_dumb_term_emit_plain_gauge_without_bel(self) -> None:
        for env in (
            {"NO_COLOR": "1", "FORCE_COLOR": "1", "COLORTERM": "truecolor"},
            {"TERM": "dumb", "NO_COLOR": "", "FORCE_COLOR": "1"},
        ):
            with patch.dict(os.environ, env):
                for tokens in (10_000, 195_000, 245_000):
                    gauge = format_terminal_gauge(tokens, threshold=256_000)
                    self.assertIn("[AGYIS TOKEN GAUGE]", gauge)
                    self.assertNotIn("\033[", gauge)
                    self.assertNotIn("\a", gauge)


    def test_truecolor_and_256_color_orbital_aegis_styles(self) -> None:
        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "truecolor", "NO_COLOR": "", "TERM": "xterm-256color"}):
            safe_tc = format_terminal_gauge(10_000, threshold=256_000)
            warn_tc = format_terminal_gauge(195_000, threshold=256_000)
            crit_tc = format_terminal_gauge(245_000, threshold=256_000)
        self.assertIn("\033[38;2;42;208;137m", safe_tc)
        self.assertIn("\033[38;2;245;183;79m", warn_tc)
        self.assertIn("\033[38;2;255;107;107m", crit_tc)
        for g in (safe_tc, warn_tc, crit_tc):
            self.assertNotIn("\a", g)

        with patch.dict(os.environ, {"FORCE_COLOR": "1", "COLORTERM": "", "NO_COLOR": "", "TERM": "xterm-256color"}):
            safe_256 = format_terminal_gauge(10_000, threshold=256_000)
            warn_256 = format_terminal_gauge(195_000, threshold=256_000)
            crit_256 = format_terminal_gauge(245_000, threshold=256_000)
        self.assertIn("\033[38;5;42m", safe_256)
        self.assertIn("\033[38;5;214m", warn_256)
        self.assertIn("\033[38;5;203m", crit_256)
        for g in (safe_256, warn_256, crit_256):
            self.assertNotIn("\a", g)


    def test_tty_stream_styled_while_pipe_stays_plain(self) -> None:
        tty_buf = _FakeTtyBuffer()
        pipe_buf = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "", "FORCE_COLOR": "", "CLICOLOR_FORCE": "", "COLORTERM": "truecolor", "TERM": "xterm"}):
            tty_gauge = format_terminal_gauge(245_000, threshold=256_000, stream=tty_buf)
            pipe_gauge = format_terminal_gauge(245_000, threshold=256_000, stream=pipe_buf)
        self.assertIn("\033[38;2;255;107;107m", tty_gauge)
        self.assertNotIn("\033[", pipe_gauge)
        self.assertNotIn("\a", tty_gauge)
        self.assertNotIn("\a", pipe_gauge)


    def test_hooks_directory_contains_zero_bel_characters(self) -> None:
        hooks_dir = Path(__file__).resolve().parents[2] / "harness" / "hooks"
        for py_file in sorted(hooks_dir.glob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            self.assertNotIn("\a", text, f"Raw ASCII BEL found in {py_file.name}")
            self.assertNotIn('"\\a"', text, f"Escaped BEL literal found in {py_file.name}")
            self.assertNotIn("'\\a'", text, f"Escaped BEL literal found in {py_file.name}")


    def test_run_token_proximity_guard_no_bel_on_critical_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conv_id = "brand-critical-conv"
            db_dir = Path(tmp)
            import sqlite3
            db_path = db_dir / f"{conv_id}.db"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
            conn.execute(
                "INSERT INTO gen_metadata VALUES (1, ?)",
                (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 245_000, "maxContextTokens": 256_000}}}),),
            )
            conn.commit()
            conn.close()
            err = io.StringIO()
            with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATIONS_DIR": str(db_dir), "NO_COLOR": "1"}):
                res = run_token_proximity_guard({"conversationId": conv_id}, stderr=err)
            self.assertEqual(res, {"decision": "allow"})
            self.assertIn("[AGYIS TOKEN GAUGE]", err.getvalue())
            self.assertNotIn("\a", err.getvalue())
            self.assertNotIn("\033[", err.getvalue())



class TestTokenProximityRealTelemetrySchema(unittest.TestCase):
    """Telemetry DB schema compatibility for token_proximity_guard."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_token_proximity_real_telemetry_schema(self) -> None:
        db_path = self.state_dir / "telemetry.db"
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("""
                CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    file_size_bytes INTEGER
                )
            """)
            conn.execute("""
                CREATE TABLE steps (
                    session_id TEXT,
                    step_index INTEGER,
                    created_at TEXT,
                    content_length INTEGER,
                    thinking_length INTEGER
                )
            """)
            conn.execute("INSERT INTO sessions VALUES ('sess-1', 40000)")
            conn.execute("INSERT INTO steps VALUES ('sess-1', 0, '2026-11-22T10:00:00Z', 1000, 200)")
            conn.execute("INSERT INTO steps VALUES ('sess-1', 1, '2026-11-22T10:01:00Z', 2000, 400)")

        metrics = _velocity_from_telemetry_db(db_path, "sess-1", window_seconds=300)
        self.assertIsNotNone(metrics)
        self.assertEqual(metrics["tokens"], (1200 + 2400) // 4)


if __name__ == "__main__":
    unittest.main()
