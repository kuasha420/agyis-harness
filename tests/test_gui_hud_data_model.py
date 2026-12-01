# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for Trajectory HUD data model, JS global export hygiene, and token attribution (split from test_gui.py).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.resources
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.cli import build_parser
from harness.commands.gui import (
    CDPConnectionError,
    CDPError,
    CDPTargetNotFoundError,
    CDPTimeoutError,
    CDPWebSocketClient,
    build_hotkey_script,
    cmd_gui,
    discover_language_server_endpoint,
    find_page_target,
    format_devtools_urls,
    generate_gui_systemd_path_unit,
    generate_gui_systemd_service_unit,
    get_cdp_targets,
    get_devtools_active_port,
    handle_gui_service_command,
    inject_trajectory_debug,
)
from harness.gui.trajectory_hud import (
    atc_context_layout,
    build_trajectory_hud_script,
    estimate_tokens,
    get_recent_conversations,
    load_conversation_trajectory,
    xtc_segment_width,
    ytc_layout_pass,
    ztc_row_count,
)


_Tok = tuple[str, str]
_GLOBAL_TARGETS = frozenset({("IDENT", t) for t in ("window", "global", "globalThis", "self")})
_MEMBER_OPS, _NON_REGEX_OPS = frozenset({("OP", "."), ("OP", "?.")}), frozenset({")", "]", "++", "--"})
_NEST_OPEN, _NEST_CLOSE = frozenset({("OP", "("), ("OP", "["), ("OP", "{")}), frozenset({("OP", ")"), ("OP", "]"), ("OP", "}")})
_SHORT_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]{0,3}$")
_REGEX_WORDS = frozenset({"return", "throw", "case", "typeof", "void", "delete", "await", "yield", "in", "of", "instanceof", "new", "else", "do"})
_TMPL_CHUNK_RE = re.compile(r"(?:\\[\s\S]|\$(?!\{)|[^`\\$])*")
_REGEX_RE = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[\n])+/[A-Za-z]*")
_TOKEN_RE = re.compile(
    r"(?P<WS>(?:\s|//[^\n]*|/\*(?:[\s\S]*?\*/|[\s\S]*))+)|(?P<STR>'(?:\\[\s\S]|[^'\\])*'|\"(?:\\[\s\S]|[^\"\\])*\")"
    r"|(?P<NUM>(?:0[xXbBoO][0-9A-Fa-f_]+|\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?\d+)?|\.\d[\d_]*)n?)|(?P<IDENT>[A-Za-z_$][A-Za-z0-9_$]*)"
    r"|(?P<OP>===|!==|>>>=|>>>|<<=|>>=|\*\*=|&&=|\|\|=|\?\?=|\.\.\.|\?\.(?!\d)|=>|==|!=|<=|>=|&&|\|\||\?\?|\+\+|--|\*\*|<<|>>|[+\-*/%&|^]=|[()\[\]{}.,:;?~!+\-*/%<>=&|^])"
)


def _advance_special(src: str, idx: int, depth: int, stack: list[int], regex_ok: bool) -> tuple[_Tok | None, int, int, bool] | None:
    """Scan a JS template boundary/resumption or regex literal at idx."""
    ch = src[idx]
    if ch == "`" or (ch == "}" and stack[-1:] == [depth - 1]):
        if ch == "}":
            stack.pop()
            depth -= 1
        m = _TMPL_CHUNK_RE.match(src, idx + 1)
        if src.startswith("${", m.end()):
            stack.append(depth)
            return ("STRING", m.group()), m.end() + 2, depth + 1, True
        return ("STRING", m.group()), min(len(src), m.end() + 1), depth, False
    if regex_ok and ch == "/" and (m := _REGEX_RE.match(src, idx)):
        return None, m.end(), depth, False
    return None


def _emit_token(m: re.Match[str], depth: int, regex_ok: bool, tokens: list[_Tok]) -> tuple[_Tok | None, int, bool]:
    """Convert a _TOKEN_RE match to an optional (kind, text) token and updated state."""
    kind, text = m.lastgroup, m.group()
    if kind in {"WS", "NUM"}:
        return None, depth, (regex_ok if kind == "WS" else False)
    if kind == "STR":
        return ("STRING", text[1:-1]), depth, False
    if kind == "IDENT":
        return ("IDENT", text), depth, text in _REGEX_WORDS and (not tokens or tokens[-1] not in _MEMBER_OPS)
    return ("OP", text), max(0, depth + (text == "{") - (text == "}")), text not in _NON_REGEX_OPS


def _tokenize_js(src: str) -> list[_Tok]:
    """Tokenize JS in a single shallow pass into (kind, text) for IDENT, STRING, and OP."""
    tokens, stack, idx, n, depth, regex_ok = [], [], 0, len(src), 0, True
    while idx < n:
        if special := _advance_special(src, idx, depth, stack, regex_ok):
            tok, idx, depth, regex_ok = special
        elif m := _TOKEN_RE.match(src, idx):
            tok, depth, regex_ok = _emit_token(m, depth, regex_ok, tokens)
            idx = m.end()
        else:
            tok, idx = None, idx + 1
        if tok is not None:
            tokens.append(tok)
    return tokens


def _extract_object_keys(tokens: list[_Tok], idx: int) -> tuple[list[str], int]:
    """Extract top-level property keys from a '{ ... }' span starting after '{'."""
    keys, n, depth, at_key = [], len(tokens), 0, True
    while idx < n:
        tok = tokens[idx]
        if depth == 0:
            if tok == ("OP", "}"):
                return keys, idx + 1
            if at_key:
                nxt = tuple(tokens[idx + 1 : idx + 2])
                if (tok[0] == "IDENT" and nxt in {(("OP", ":"),), (("OP", ","),), (("OP", "}"),), (("OP", "("),)}) or (tok[0] == "STRING" and nxt == (("OP", ":"),)):
                    keys.append(tok[1])
                at_key = False
            else:
                at_key = tok == ("OP", ",")
        depth += (tok in _NEST_OPEN) - (tok in _NEST_CLOSE)
        idx += 1
    return keys, idx


def _scan_object_assign_args(tokens: list[_Tok], idx: int) -> list[str]:
    """Collect <=4-char top-level object literal keys passed to Object.assign."""
    found, n, depth, at_arg = [], len(tokens), 0, True
    while idx < n:
        tok = tokens[idx]
        if depth == 0:
            if tok == ("OP", ")"):
                break
            if at_arg and tok == ("OP", "{"):
                keys, idx = _extract_object_keys(tokens, idx + 1)
                found.extend(f"Object.assign:{k}" for k in keys if _SHORT_IDENT_RE.match(k))
                at_arg = False
                continue
            at_arg = tok == ("OP", ",")
        depth += (tok in _NEST_OPEN) - (tok in _NEST_CLOSE)
        idx += 1
    return found


def _match_target_export(span: list[_Tok]) -> str | None:
    """Match 'target.short =' or 'target[\"short\"] =' at start of token span."""
    if len(span) >= 4 and (span[1], span[3]) == (("OP", "."), ("OP", "=")):
        return f"dot:{span[2][1]}" if span[2][0] == "IDENT" and len(span[2][1]) <= 4 else None
    if len(span) >= 5 and (span[1], *span[3:5]) == (("OP", "["), ("OP", "]"), ("OP", "=")):
        return f"bracket:{span[2][1]}" if span[2][0] == "STRING" and _SHORT_IDENT_RE.match(span[2][1]) else None
    return None


def _match_object_export(tokens: list[_Tok], i: int) -> list[str]:
    """Match Object.defineProperty(target, 'short', ...) and Object.assign(target, ...)."""
    span = tokens[i : i + 7]
    if len(span) < 7 or span[:2] != [("IDENT", "Object"), ("OP", ".")] or span[4] not in _GLOBAL_TARGETS or (span[3], span[5]) != (("OP", "("), ("OP", ",")):
        return []
    if (span[2], span[6][0]) == (("IDENT", "defineProperty"), "STRING") and _SHORT_IDENT_RE.match(span[6][1]):
        return [f"defineProperty:{span[6][1]}"]
    return _scan_object_assign_args(tokens, i + 6) if span[2] == ("IDENT", "assign") else []


def _find_short_global_exports(source: str) -> list[str]:
    """Detect <=4-char global exports via dot, bracket, Object.defineProperty, or Object.assign."""
    tokens, offenders = _tokenize_js(source), []
    for i, tok in enumerate(tokens):
        if i > 0 and tokens[i - 1] in _MEMBER_OPS:
            continue
        if tok in _GLOBAL_TARGETS and (hit := _match_target_export(tokens[i : i + 5])):
            offenders.append(hit)
        elif tok == ("IDENT", "Object"):
            offenders.extend(_match_object_export(tokens, i))
    return offenders


class TestTrajectoryHUDDataModel(unittest.TestCase):
    """Tests data modeling, timing metrics extraction, and subagent pre-bundling."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.brain_dir = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_subagent_prebundling_and_parent_traversal(self) -> None:
        parent_id = "parent-1111-2222-3333-444444444444"
        child_id = "child-aaaa-bbbb-cccc-dddddddddddd"

        parent_dir = self.brain_dir / parent_id
        parent_logs = parent_dir / ".system_generated" / "logs"
        parent_logs.mkdir(parents=True, exist_ok=True)

        child_dir = self.brain_dir / child_id
        child_logs = child_dir / ".system_generated" / "logs"
        child_logs.mkdir(parents=True, exist_ok=True)

        # Parent transcript invokes child
        parent_transcript = parent_logs / "transcript.jsonl"
        parent_steps = [
            {"source": "user", "content": "Start task"},
            {
                "source": "model",
                "thinking": "Invoking specialist subagent...",
                "tool_calls": [{
                    "name": "invoke_subagent",
                    "args": {"agent_role": "builder", "objective": "Build feature"},
                    "output": f"Spawned child conversationId: {child_id}",
                }],
            },
        ]
        with open(parent_transcript, "w", encoding="utf-8") as f:
            for s in parent_steps:
                f.write(json.dumps(s) + "\n")

        # Child transcript has steps
        child_transcript = child_logs / "transcript.jsonl"
        child_steps = [
            {"source": "user", "content": f"Execute child task for {parent_id}"},
            {
                "source": "model",
                "content": "Child execution complete",
                "thinking": "Analyzing codebase...",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}],
            },
        ]
        with open(child_transcript, "w", encoding="utf-8") as f:
            for s in child_steps:
                f.write(json.dumps(s) + "\n")

        # Load parent trajectory
        parent_data = load_conversation_trajectory(parent_id, brain_dir=self.brain_dir)
        self.assertEqual(parent_data["conversation_id"], parent_id)
        self.assertIn(child_id, parent_data["subagents"])
        self.assertIn(child_id, parent_data["subagent_trajectories"])

        # Child trajectory pre-bundled in-memory
        child_prebundled = parent_data["subagent_trajectories"][child_id]
        self.assertEqual(child_prebundled["conversation_id"], child_id)
        self.assertEqual(len(child_prebundled["steps"]), 2)

        # Load child trajectory directly and check parent traversal
        child_data = load_conversation_trajectory(child_id, brain_dir=self.brain_dir)
        self.assertEqual(child_data["parent_id"], parent_id)

    def test_step_timing_metrics_and_cortex_types(self) -> None:
        convo_id = "test-timing-1234"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"

        steps = [
            {"source": "user", "content": "Please implement feature"},
            {"source": "model", "thinking": "Thinking deeply about architecture...", "content": "Here is the plan"},
            {"source": "model", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "pytest"}}]},
            {"source": "model", "tool_calls": [{"name": "view_file", "args": {"AbsolutePath": "/file.py"}}]},
            {"source": "model", "tool_calls": [{"name": "replace_file_content", "args": {"TargetFile": "/file.py"}}]},
        ]
        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        enriched = data["steps"]
        self.assertEqual(len(enriched), 5)

        # Assert Cortex type mapping
        self.assertEqual(enriched[0]["type"], "USER_INPUT")
        self.assertEqual(enriched[1]["type"], "PLANNER_RESPONSE")
        self.assertEqual(enriched[2]["type"], "RUN_COMMAND")
        self.assertEqual(enriched[3]["type"], "VIEW_FILE")
        self.assertEqual(enriched[4]["type"], "REPLACE_FILE_CONTENT")

        # Assert timing and size metrics
        for s in enriched:
            self.assertIn("thinking_duration_ms", s)
            self.assertIn("streaming_duration_ms", s)
            self.assertIn("total_duration_ms", s)
            self.assertIn("size_bytes", s)
            self.assertTrue(s["size_bytes"] > 0)

        # Honest telemetry: without duration fields or timestamps, thinking_duration_ms stays 0
        self.assertEqual(enriched[1]["thinking_duration_ms"], 0)
        self.assertEqual(enriched[1]["streaming_duration_ms"], 0)

    def test_step_timing_computed_from_explicit_durations_and_timestamps(self) -> None:
        convo_id = "test-timing-explicit"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"
        steps = [
            {
                "source": "model",
                "thinking": "Reasoning...",
                "content": "Done",
                "thinkingDuration": {"seconds": 1, "nanos": 250000000},
                "streamingDuration": {"seconds": 0, "nanos": 500000000},
            },
            {
                "source": "model",
                "content": "Timestamped",
                "createdAt": "2026-11-24T10:00:00.000Z",
                "viewableAt": "2026-11-24T10:00:00.400Z",
                "completedAt": "2026-11-24T10:00:01.000Z",
            },
        ]
        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

        enriched = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)["steps"]
        self.assertEqual(enriched[0]["thinking_duration_ms"], 1250)
        self.assertEqual(enriched[0]["streaming_duration_ms"], 500)
        self.assertEqual(enriched[0]["total_duration_ms"], 1750)
        self.assertEqual(enriched[1]["thinking_duration_ms"], 400)
        self.assertEqual(enriched[1]["streaming_duration_ms"], 600)
        self.assertEqual(enriched[1]["total_duration_ms"], 1000)

    def test_context_window_token_breakdown(self) -> None:
        convo_id = "test-tokens-5678"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"

        steps = [
            {"source": "user", "content": "Hello", "input_tokens": 1500, "output_tokens": 200},
            {"source": "model", "content": "Response", "input_tokens": 2500, "output_tokens": 300},
        ]
        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        breakdown = data["token_breakdown"]
        self.assertIn("system_prompt", breakdown)
        self.assertIn("tool_defs", breakdown)
        self.assertIn("checkpoint", breakdown)
        self.assertIn("user", breakdown)
        self.assertIn("model", breakdown)
        self.assertIn("tool", breakdown)
        self.assertIn("system", breakdown)

    def test_build_trajectory_hud_script_generation(self) -> None:
        script = build_trajectory_hud_script(
            convo_id="convo-abc",
            trajectory_data={"conversation_id": "convo-abc", "steps": []},
            conversations=[{"id": "convo-abc", "mtime": 1700000000}],
            open_view=True,
            toggle=False,
        )
        self.assertIn("agyis-trajectory-hud", script)
        self.assertIn("convo-abc", script)
        self.assertIn("Side-by-Side", script)
        self.assertIn("Stacked", script)
        self.assertIn("context-cell-selected", script)
        self.assertIn("EXEC", script)
        self.assertIn("INV", script)
        self.assertIn("SIZE", script)
        self.assertIn("existingHud.remove()", script)
        self.assertIn("window.__agyis_hud_load_convo", script)
        self.assertIn("agyis-refresh-btn", script)
        # Verify Activity mode packed horizontal lanes
        self.assertIn("agyis-timeline-lane-row", script)
        self.assertIn("Model &amp; Thinking", script.replace("&", "&amp;"))
        self.assertIn("Terminal Execution", script)
        self.assertIn("Files &amp; Code", script.replace("&", "&amp;"))

        # Verify dynamic connectRpcPort and connectRpcUrl injection
        script_with_port = build_trajectory_hud_script(
            convo_id="convo-abc",
            trajectory_data={"conversation_id": "convo-abc", "steps": []},
            conversations=[],
            open_view=True,
            connect_rpc_port=46203,
            connect_rpc_url="https://127.0.0.1:46203",
        )
        self.assertIn('"connectRpcPort": 46203', script_with_port)
        self.assertIn('"connectRpcUrl": "https://127.0.0.1:46203"', script_with_port)
        self.assertIn("agyis-tl-zoom-in", script)
        self.assertIn("agyis-tl-zoom-out", script)
        self.assertIn("agyis-layout-side", script)
        self.assertIn("agyis-layout-stack", script)
        self.assertIn("agyis-subagent-item", script)

    def test_default_256k_context_capacity(self) -> None:
        convo_id = "test-256k-cap"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"
        transcript.write_text(json.dumps({"source": "user", "content": "hi"}) + "\n", encoding="utf-8")

        # Default 256k
        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        self.assertEqual(data["max_context_tokens"], 256000)

        # Explicit in transcript
        convo_meta_id = "test-meta-cap"
        meta_dir = self.brain_dir / convo_meta_id / ".system_generated" / "logs"
        meta_dir.mkdir(parents=True, exist_ok=True)
        meta_transcript = meta_dir / "transcript.jsonl"
        meta_transcript.write_text(
            json.dumps({
                "source": "system",
                "chatStartMetadata": {"contextWindowMetadata": {"maxContextTokens": 1000000}},
            }) + "\n",
            encoding="utf-8",
        )
        data_meta = load_conversation_trajectory(convo_meta_id, brain_dir=self.brain_dir)
        self.assertEqual(data_meta["max_context_tokens"], 1000000)

    def test_character_token_estimation_ratio(self) -> None:
        self.assertEqual(estimate_tokens(35), 10)
        self.assertEqual(estimate_tokens(7), 2)
        self.assertEqual(estimate_tokens(0), 0)

        convo_id = "test-token-est"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"
        text_70 = "a" * 70
        transcript.write_text(json.dumps({"source": "user", "content": text_70}) + "\n", encoding="utf-8")
        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        self.assertEqual(data["steps"][0]["tokens"], 20)

    def test_compaction_summary_extraction_and_checkpoint_accounting(self) -> None:
        convo_id = "test-compaction"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"
        steps = [
            {"source": "user", "content": "Initial prompt"},
            {
                "source": "system",
                "content": "<CONTEXT_SUMMARY>Compacted memory state from prior turns</CONTEXT_SUMMARY>",
                "input_tokens": 500,
                "output_tokens": 100,
            },
        ]
        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        self.assertEqual(data["steps"][1]["type"], "CHECKPOINT")
        self.assertEqual(data["steps"][1]["compaction_summary"], "Compacted memory state from prior turns")
        self.assertGreater(data["token_breakdown"]["checkpoint"], 0)

    def test_cleanroom_atc_sizing_math(self) -> None:
        # 1. Minimum segment clamp (xtc)
        w = xtc_segment_width(segment_tokens=1, px_per_token=0.001, min_segment_px=2.0)
        self.assertEqual(w, 2.0)

        # 2. Layout pass metrics (ytc)
        segments = [
            {"id": "sys", "tokens": 1000},
            {"id": "user", "tokens": 500},
            {"id": "step-1", "tokens": 10},
        ]
        metrics = ytc_layout_pass(segments, capacity_tokens=10000, container_width=1000.0, min_segment_px=2.0)
        self.assertAlmostEqual(metrics["px_per_token"], 0.1)
        self.assertGreater(metrics["capacity_px"], 0)

        # 3. Dynamic multi-row layout (Atc)
        layout = atc_context_layout(segments, capacity_tokens=10000, container_width=1000.0, min_segment_px=2.0)
        self.assertIn("rows", layout)
        self.assertGreater(len(layout["rows"]), 0)
        first_row = layout["rows"][0]
        self.assertTrue(any(c["segment"] is None for c in first_row))
        for cell in first_row:
            self.assertGreaterEqual(cell["start_fraction"], 0.0)
            self.assertLessEqual(cell["start_fraction"] + cell["width_fraction"], 1.0001)

    def test_build_trajectory_hud_script_2_26_0_parity(self) -> None:
        script = build_trajectory_hud_script(
            convo_id="convo-abc",
            trajectory_data={"conversation_id": "convo-abc", "steps": []},
            conversations=[{"id": "convo-abc", "mtime": 1700000000}],
            open_view=True,
            toggle=False,
        )
        self.assertIn("Context Window", script)
        self.assertIn("Timeline", script)
        self.assertIn("256000", script)
        self.assertIn("Unused capacity:", script)
        self.assertIn("scrollIntoView", script)
        self.assertIn("function Atc", script)

    def test_cumulative_context_token_accounting(self) -> None:
        convo_id = "test-cumulative-tokens"
        convo_dir = self.brain_dir / convo_id / ".system_generated" / "logs"
        convo_dir.mkdir(parents=True, exist_ok=True)
        transcript = convo_dir / "transcript.jsonl"
        steps = [
            {"source": "user", "content": "Question 1", "tokens": 1200},
            {"source": "model", "content": "Answer 1", "tokens": 3000},
            {"source": "model", "type": "TOOL_CALL", "tool_calls": [{"name": "run_command"}], "tokens": 1500},
            {"source": "system", "content": "<summary>Compact</summary>", "type": "CHECKPOINT", "tokens": 2000},
            {"source": "user", "content": "Question 2", "output_tokens": 500},  # delta only
        ]
        with open(transcript, "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s) + "\n")

        data = load_conversation_trajectory(convo_id, brain_dir=self.brain_dir)
        total_tokens = data["total_tokens"]
        breakdown = data["token_breakdown"]

        # Active checkpoint window post-checkpoint only (excludes pre-checkpoint 1200+3000+1500 steps)
        self.assertEqual(total_tokens, 2500)
        self.assertEqual(sum(breakdown.values()), total_tokens)
        self.assertEqual(breakdown["checkpoint"], 2000)
        self.assertEqual(breakdown["user"], 500)
        self.assertEqual(breakdown["tool"], 0)
        self.assertEqual(breakdown["system_prompt"], 0)
        self.assertEqual(breakdown["tool_defs"], 0)
        self.assertEqual(breakdown["unattributed"], 0)

    def test_hud_css_titlebar_offset_and_no_drag(self) -> None:
        script = build_trajectory_hud_script(
            convo_id="convo-hud-fix",
            trajectory_data={"conversation_id": "convo-hud-fix", "steps": []},
            conversations=[],
            open_view=True,
            toggle=False,
        )
        # Titlebar clipping fix assertions
        self.assertIn("top: var(--pane-titlebar-height, 40px);", script)
        self.assertIn("height: calc(100vh - var(--pane-titlebar-height, 40px)) !important;", script)
        self.assertIn("-webkit-app-region: no-drag;", script)
        # Cumulative token sync in JS
        self.assertIn("rawSegmentsSum = segments.reduce", script)
        self.assertIn("activeTokensSum = selectedCheckpointTotal > 0 ? selectedCheckpointTotal : rawSegmentsSum", script)

    def test_hud_assets_do_not_clobber_minified_globals(self) -> None:
        """Regression: HUD injection must never export short Closure-minified globals (e.g. xtc/ytc/ztc/Atc)."""
        assets_dir = importlib.resources.files("harness.gui.assets")
        js_entries = sorted(
            (entry for entry in assets_dir.iterdir() if entry.name.endswith(".js")),
            key=lambda entry: entry.name,
        )
        self.assertGreaterEqual(len(js_entries), 13)

        offenders = []
        for entry in js_entries:
            for finding in _find_short_global_exports(entry.read_text(encoding="utf-8")):
                offenders.append(f"{entry.name}: {finding}")

        self.assertEqual(
            offenders,
            [],
            f"HUD JS assets must not export <=4-char globals that can collide with Antigravity minified code: {offenders}",
        )

        script = build_trajectory_hud_script(
            convo_id="convo-no-clobber",
            trajectory_data={"conversation_id": "convo-no-clobber", "steps": []},
            conversations=[],
            open_view=False,
            toggle=False,
        )
        compiled_offenders = _find_short_global_exports(script)
        self.assertEqual(
            compiled_offenders,
            [],
            f"Compiled HUD script must not export <=4-char globals: {compiled_offenders}",
        )

    def test_short_global_export_scanner_edge_cases(self) -> None:
        """Verify _find_short_global_exports handles strings/templates/regexes/members and catches exports."""
        cases = [
            ("string_dot", 'const s = "window.xtc = 1";', []),
            ("string_assign", "const s = 'Object.assign(global, { xtc: 1 })';", []),
            ("template_static", "const t = `global.xtc = 1`;", []),
            ("regex_literal", "const r = /window.xtc=1/;", []),
            ("member_chain_dot", "obj.global.xtc = 1;", []),
            ("member_chain_bracket", 'foo.self["xtc"] = 1;', []),
            ("equality_check", "if (window.xtc == 1 || window.ytc === 2) {}", []),
            ("value_shorthand_fp", "Object.assign(window, { longName: xtc });", []),
            ("spaced_dot", "window . xtc = 1;", ["dot:xtc"]),
            ("newline_dot", "window\n  .xtc = 1;", ["dot:xtc"]),
            ("assign_after_void_regex", "Object.assign(window, void /)/, { xtc: 1 });", ["Object.assign:xtc"]),
            ("assign_shorthand", "Object.assign(global, { xtc });", ["Object.assign:xtc"]),
            ("bracket_assign", 'window["xtc"] = 1;', ["bracket:xtc"]),
            ("define_property", 'Object.defineProperty(globalThis, "Atc", { value: 1 });', ["defineProperty:Atc"]),
            ("template_interp_export", "const t = `${window.xtc = 1}`;", ["dot:xtc"]),
        ]
        for label, snippet, expected in cases:
            with self.subTest(case=label):
                self.assertEqual(_find_short_global_exports(snippet), expected)

    def test_hud_script_vm_preserves_minified_globals(self) -> None:
        """Black-box Node VM verification that executing compiled HUD script preserves xtc/ytc/ztc/Atc."""
        if (node_bin := shutil.which("node")) is None:
            self.skipTest("node binary not found; skipping Node VM runtime verification")
        trajectory = {
            "conversation_id": "convo-vm-no-clobber", "model": "claude-sonnet-4", "total_tokens": 12500, "max_context_tokens": 200000,
            "steps": [{"step_index": 0, "type": "USER_INPUT", "content": "Hello", "tokens": 500}, {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "World", "tokens": 2000}],
            "checkpoints": [{"checkpoint_index": 0, "start_index": 0, "end_index": 1, "step_count": 2, "total_tokens": 12500}],
            "system_prompt_slices": [{"name": "identity", "tag": "identity", "tokens": 4000}],
            "tool_def_slices": [{"name": "run_command", "tokens": 6000}],
        }
        script = build_trajectory_hud_script(
            convo_id="convo-vm-no-clobber", trajectory_data=trajectory,
            conversations=[{"conversation_id": "convo-vm-no-clobber", "summary": "VM Test", "step_count": 2}], open_view=True, toggle=False,
        )
        node_vm_harness = r"""
const fs = require("fs"), vm = require("vm");
const noop = () => {}, empty = () => [], nil = () => null, byId = new Map();
const makeEl = (tag) => ({
    tagName: String(tag || "div").toUpperCase(), id: "", className: "", textContent: "", _html: "",
    get innerHTML() { return this._html; }, set innerHTML(v) { this._html = String(v ?? ""); },
    value: "", style: {}, children: [], parentNode: null, clientWidth: 1000, clientHeight: 700, dataset: {},
    classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
    setAttribute: noop, getAttribute: nil, removeAttribute: noop, querySelector: nil, querySelectorAll: empty,
    addEventListener: noop, removeEventListener: noop, focus: noop, setSelectionRange: noop, scrollIntoView: noop,
    contains(o) { return o === this || this.children.includes(o); },
    appendChild(c) { if (c) { c.parentNode = this; this.children.push(c); if (c.id) byId.set(c.id, c); } return c; },
    removeChild(c) { const i = this.children.indexOf(c); if (i !== -1) this.children.splice(i, 1); if (c && c.id && byId.get(c.id) === c) byId.delete(c.id); return c; },
    remove() { if (this.id && byId.get(this.id) === this) byId.delete(this.id); },
});
const document = { head: makeEl("head"), body: makeEl("body"), activeElement: null, getElementById: (id) => byId.get(id) || null, createElement: makeEl, querySelector: nil, querySelectorAll: empty, addEventListener: noop, removeEventListener: noop };
const sentinels = { xtc() { return "x"; }, ytc() { return "y"; }, ztc() { return "z"; }, Atc() { return "A"; } }, consoleErrors = [];
const sandbox = {
    document, innerWidth: 1280, innerHeight: 800, addEventListener: noop, removeEventListener: noop, dispatchEvent: () => true,
    location: { hostname: "127.0.0.1", protocol: "http:", origin: "http://127.0.0.1:40624", pathname: "/", search: "" },
    history: { pushState: noop, replaceState: noop }, localStorage: { getItem: nil, setItem: noop, removeItem: noop },
    navigator: { clipboard: { writeText: async () => {} } }, CSS: { escape: String }, URLSearchParams, AbortController, TextEncoder, TextDecoder,
    Event: typeof Event !== "undefined" ? Event : function Event(t) { this.type = t; }, crypto: globalThis.crypto,
    MutationObserver: class { observe() {} disconnect() {} }, requestAnimationFrame: () => 1, cancelAnimationFrame: noop,
    fetch: async () => ({ ok: false, status: 503, json: async () => null }),
    console: { log: noop, warn: noop, error: (...a) => consoleErrors.push(a.map(String).join(" ")) },
    __AGYIS_SENTINELS__: sentinels, ...sentinels,
};
sandbox.window = sandbox.global = sandbox.globalThis = sandbox.self = sandbox;
vm.createContext(sandbox);
const preShort = new Set(vm.runInContext("Object.getOwnPropertyNames(globalThis)", sandbox).filter((k) => k.length <= 4));
const runResult = vm.runInContext(fs.readFileSync(0, "utf8"), sandbox);
const addedShortGlobals = vm.runInContext("Object.getOwnPropertyNames(globalThis)", sandbox).filter((k) => k.length <= 4 && !preShort.has(k));
const vmState = vm.runInContext(`(() => {
    const names = ["xtc", "ytc", "ztc", "Atc"], targets = [window, global, globalThis, self], ns = globalThis.__agyis_context_bar;
    return {
        sentinelsIntact: names.every((n) => targets.every((t) => t[n] === __AGYIS_SENTINELS__[n])),
        nsExportsCallable: Boolean(ns && typeof ns === "object" && names.every((n) => typeof ns[n] === "function" && ns[n] !== __AGYIS_SENTINELS__[n])),
        atcSample: ns ? ns.Atc([{ id: "s1", tokens: 100 }], 1000, 500) : null,
        hudGlobalsOk: typeof globalThis.renderContextBar === "function" && typeof globalThis.extractGranularSegments === "function" && typeof globalThis.bindContextBarEvents === "function",
    };
})()`, sandbox);
const hud = document.getElementById("agyis-trajectory-hud");
console.log(JSON.stringify({ success: Boolean(runResult && runResult.success), consoleErrors, addedShortGlobals, mounted: Boolean(hud && hud.innerHTML.includes("agyis-context-bar")), ...vmState }));
"""
        proc = subprocess.run([node_bin, "-e", node_vm_harness], input=script, capture_output=True, text=True, timeout=5, check=True)
        observed = json.loads(proc.stdout.strip())
        self.assertTrue(observed["success"])
        self.assertEqual(observed["consoleErrors"], [])
        self.assertTrue(observed["mounted"])
        self.assertTrue(observed["sentinelsIntact"])
        self.assertEqual(observed["addedShortGlobals"], [])
        self.assertTrue(observed["nsExportsCallable"])
        self.assertTrue(observed["hudGlobalsOk"])
        self.assertEqual(observed["atcSample"]["rowCount"], 1)
        self.assertEqual(observed["atcSample"]["pxPerToken"], 0.5)
        self.assertAlmostEqual(observed["atcSample"]["rows"][0][0]["widthFraction"], 0.1)
        self.assertEqual(observed["atcSample"]["rows"][0][0]["sliceTokens"], 100)

if __name__ == "__main__":
    unittest.main()
