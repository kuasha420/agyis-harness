# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification suite for Track 4: `status_widget`, `agyis status --widget`, NO_COLOR alignment, and Wave 2 UX skills."""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]

from harness.cli import build_parser  # noqa: E402
from harness.commands.status import _HOOK_DESCRIPTIONS, cmd_status  # noqa: E402
from harness.skills import DEFAULT_SKILLS_DIR, get_skill  # noqa: E402
from harness.ux import (  # noqa: E402
    load_ux_asset,
    normalize_status_view_data,
    render_status_cli_fallback,
    render_status_widget,
)

PLATFORM_SKILL_MAX_BYTES = 24576
WAVE2_SKILLS = ("cockpit-director", "milestone-handoff", "pause", "resume")


def _gfm_heading_slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s", "-", cleaned)


def _extract_markdown_headings(lines: list[str]) -> list[tuple[int, int, str, str]]:
    headings: list[tuple[int, int, str, str]] = []
    in_fence = False
    fence_char = ""
    slug_counts: dict[str, int] = {}

    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue

        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if not match:
            continue
        level = len(match.group(1))
        raw_text = re.sub(r"\s+#+\s*$", "", match.group(2)).strip()
        base_slug = _gfm_heading_slug(raw_text)
        seen = slug_counts.get(base_slug, 0) + 1
        slug_counts[base_slug] = seen
        slug = base_slug if seen == 1 else f"{base_slug}-{seen - 1}"
        headings.append((idx, level, raw_text, slug))

    return headings


class TestStatusWidgetAndHtml(unittest.TestCase):
    """Verifies `status_board.html` Generative UI compliance and `status_widget.py` rendering."""

    def test_status_board_html_obeys_generative_ui_rules(self) -> None:
        html = load_ux_asset("status_board.html")
        self.assertIn(
            '<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>',
            html,
        )
        self.assertIn('<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">', html)
        self.assertIn("var(--foreground)", html)
        self.assertIn("var(--card-border)", html)
        self.assertIn("var(--primary)", html)
        self.assertIn('window.addEventListener("themechange"', html)
        self.assertIn('classList.contains("light")', html)
        self.assertIn('id="status-data"', html)
        self.assertIn('id="sb-dispatch-badge"', html)
        self.assertNotIn('id="sb-quota-badge"', html)
        self.assertIn("data.roles_dispatch_mode", html)
        self.assertNotIn("roles_quota_mode", html)
        self.assertIn("__STATUS_VIEW_DATA__", html)
        self.assertIn("max-height: 430px", html)

        lower = html.lower()
        for forbidden in (
            "100vh",
            "min-h-screen",
            "h-screen",
            "height: 100%",
            "min-height: 100%",
            "<agent-embed height=",
            ":root {",
            ":root{",
            "--vscode-",
            "--app-",
            "innerhtml",
            "outerhtml",
            "insertadjacenthtml",
            "document.write",
            "font-size: 11px",
            "font-size: 10px",
        ):
            self.assertNotIn(forbidden, lower, f"status_board.html violated constraint: {forbidden}")

        external_urls = re.findall(r'https?://[^\s"\'<>]+', html)
        self.assertEqual(
            external_urls,
            ["https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"],
        )
        self.assertIn('/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(rawId)', html)
        self.assertIn('!rawId.includes("..")', html)
        self.assertIn('getAttribute("data-theme")', html)
        self.assertIn("prefers-color-scheme: light", html)
        self.assertIn('getPropertyValue("--background")', html)
        self.assertIn("MutationObserver", html)
        self.assertIn("grid-cols-3", html)
        self.assertIn("#8a5a00", html)
        self.assertNotIn("#bca136", html)
        self.assertIn("dataset.agyisTheme", html)

    def test_status_widget_xss_escaping_and_unsafe_id_filtering(self) -> None:
        evil = '</script><script>alert("xss")</script><!-- &'
        view = {
            "version": "1.2.2",
            "repository_root": f"/repo/{evil}",
            "platform": "linux (Python 3.14.3)",
            "token_metrics": {
                "active_tokens": 370_000,
                "max_context_tokens": 512_000,
                "amber_threshold": 360_000,
                "red_threshold": 460_000,
                "velocity_tier": "ELEVATED",
                "conversation_id": "../bad-cid",
            },
            "active_subagents": [
                {
                    "conversation_id": "../traversal",
                    "role": "builder",
                    "step_count": 5,
                    "token_count": 1000,
                    "health_zone": "HEALTHY",
                    "recommendation": "REUSE",
                },
                {
                    "conversation_id": "sub-good-01",
                    "role": "reviewer",
                    "step_count": 12,
                    "token_count": 45000,
                    "health_zone": "HEALTHY",
                    "recommendation": "REUSE",
                },
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            cp_path = Path(td) / "cp.md"
            view["artifacts"] = [
                {"label": "Evil", "path": "x", "uri": "javascript:alert(1)"},
                {"label": "Checkpoint", "path": str(cp_path)},
            ]
            res = render_status_widget(view, artifact_dir=Path(td) / "art", surface="desktop")
            html = res["html"]
            self.assertNotIn('</script><script>alert("xss")', html)
            self.assertNotIn("<script>alert", html)

            payload = res["json_payload"]
            self.assertEqual(payload["token_metrics"]["zone"], "AMBER")
            self.assertEqual(payload["token_metrics"]["conversation_id"], "")
            self.assertEqual(payload["active_subagents"][0]["id"], "")
            self.assertEqual(payload["active_subagents"][0]["cli_command"], "")
            self.assertEqual(payload["active_subagents"][1]["id"], "sub-good-01")
            uris = [lnk["uri"] for lnk in payload["links"]]
            self.assertIn("conversation://sub-good-01", uris)
            expected_cp_uri = cp_path.resolve().as_uri()
            self.assertIn(expected_cp_uri, uris)
            self.assertNotIn("javascript:alert(1)", uris)

    def test_status_widget_desktop_vs_cli_surfaces(self) -> None:
        sub_obj = SimpleNamespace(
            conversation_id="conv-sub-1234",
            role="builder",
            step_count=18,
            token_count=42_000,
            max_context_tokens=512_000,
            health_zone="HEALTHY",
            recommendation="REUSE",
            latency_ms=4.2,
        )
        view = {
            "version": "1.2.2",
            "platform": "linux",
            "skills_count": 35,
            "subagents_count": 9,
            "token_metrics": {
                "active_tokens": 120_000,
                "max_context_tokens": 512_000,
                "amber_threshold": 360_000,
                "red_threshold": 460_000,
                "burn_rate_tokens_per_min": 5000.0,
                "velocity_tier": "SAFE",
                "conversation_id": "conv-root-9999",
            },
            "active_subagents": [sub_obj],
            "artifacts": [{"label": "Status Board", "path": "/tmp/art/status_board.html"}],
        }
        norm = normalize_status_view_data(view, surface="desktop")
        self.assertEqual(norm["token_metrics"]["zone"], "HEALTHY")
        self.assertEqual(norm["roles_dispatch_mode"], "builtin-role-pinned")
        self.assertNotIn("roles_quota_mode", norm)
        self.assertEqual(norm["active_subagents"][0]["id"], "conv-sub-1234")

        with tempfile.TemporaryDirectory() as td:
            art_path = Path(td) / "status_board.html"
            view["artifacts"] = [{"label": "Status Board", "path": str(art_path)}]
            d_res = render_status_widget(view, artifact_dir=Path(td), surface="desktop")
            expected_uri = art_path.resolve().as_uri()
            self.assertTrue(d_res["is_desktop"])
            self.assertEqual(d_res["suggested_filename"], "status_board.html")
            self.assertEqual(d_res["embed_hint"], f'<agent-embed src="{expected_uri}"></agent-embed>')
            self.assertIn("[builder (conv-sub-123)](conversation://conv-sub-1234)", d_res["fallback_markdown"])
            self.assertIn(f"[Status Board]({expected_uri})", d_res["fallback_markdown"])

            c_res = render_status_widget(view, artifact_dir=Path(td), surface="cli")
            self.assertFalse(c_res["is_desktop"])
            self.assertEqual(c_res["embed_hint"], "")
            self.assertIn("agy --conversation conv-sub-1234", c_res["fallback_markdown"])
            self.assertNotIn("conversation://", c_res["fallback_markdown"])
            self.assertNotIn("<agent-embed", c_res["fallback_markdown"])

        cli_md = render_status_cli_fallback(view, surface="cli")
        self.assertIn("Agyis Harness Status (v1.2.2)", cli_md)
        self.assertIn("builtin-role-pinned", cli_md)


class TestStatusCliAndNoColorAlignment(unittest.TestCase):
    """Verifies `p_status` flags, `--widget` CLI behavior, and `NO_COLOR=1` alignment fixes."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conv_dir = self.root / "conversations"
        self.conv_dir.mkdir(parents=True)
        self.conv_id = "status-track4-test"
        db_path = self.conv_dir / f"{self.conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO steps VALUES (1, 100000, '2026-11-29 10:00:00')")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 100000, "maxContextTokens": 512000}}}),),
        )
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parser_accepts_status_widget_flags(self) -> None:
        parser = build_parser()
        ns = parser.parse_args([
            "status", "--widget", "--surface", "desktop",
            "--artifact-dir", "/tmp/art", "--write", "--json",
        ])
        self.assertTrue(ns.widget)
        self.assertEqual(ns.surface, "desktop")
        self.assertEqual(ns.artifact_dir, Path("/tmp/art"))
        self.assertTrue(ns.write)
        self.assertTrue(ns.json)

    def test_no_color_status_alignment_and_pre_invocation_description(self) -> None:
        self.assertIn("SessionStart", _HOOK_DESCRIPTIONS["pre-invocation"])
        self.assertIn("PreInvocation", _HOOK_DESCRIPTIONS["pre-invocation"])

        env_patch = {
            "AGYIS_CONVERSATIONS_DIR": str(self.conv_dir),
            "AGYIS_CONVERSATION_ID": self.conv_id,
            "ANTIGRAVITY_CONVERSATION_ID": self.conv_id,
            "NO_COLOR": "1",
        }
        with patch.dict(os.environ, env_patch, clear=False), \
             patch("harness.commands.status.DEFAULT_DB", self.root / "missing_telem.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing_telem.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[]):
            out = io.StringIO()
            with patch("sys.stdout", out):
                rc = cmd_status(argparse.Namespace(json=False, widget=False, workspace_dir=self.root))
            self.assertEqual(rc, 0)
            rendered = out.getvalue()

        lines = rendered.splitlines()

        # 1. Summary label alignment (17-char label pad + 1 space)
        summary_prefixes = (" Repository Root:", " Platform:", " Hermetic Python:", " Modular Skills:", " Subagents:", " Telemetry DB:")
        summary_cols = []
        for ln in lines:
            if ln.startswith("─"):
                break
            for pref in summary_prefixes:
                if ln.startswith(pref):
                    # Value starts after the label column (1 + 17 + 1 = 19)
                    val_start = len(ln) - len(ln[len(pref):].lstrip())
                    summary_cols.append(val_start)
        self.assertEqual(len(summary_cols), len(summary_prefixes))
        self.assertEqual(len(set(summary_cols)), 1, f"Summary columns misaligned: {summary_cols}")

        # 2. Hook check alignment (43+ col check pad)
        hook_paren_cols = [
            ln.index("(")
            for ln in lines
            if ln.startswith("   ● ") and (": " in ln) and ("hooks.json" not in ln)
            and any(tok in ln for tok in ("pre-tool-use", "post-tool-use", "verification-fence", "pre-invocation"))
        ]
        self.assertEqual(len(hook_paren_cols), 4, f"Expected 4 matched hook lines, got {hook_paren_cols}")
        self.assertEqual(len(set(hook_paren_cols)), 1, f"Hook check columns misaligned: {hook_paren_cols}")

        # 3. Zone labels alignment
        zone_val_cols = []
        for lbl in ("Healthy Zone:", "Amber Zone:", "Red Alert:"):
            matched = [ln for ln in lines if lbl in ln]
            self.assertEqual(len(matched), 1)
            after_lbl = matched[0].split(lbl, 1)[1]
            val_offset = len(matched[0]) - len(after_lbl.lstrip())
            zone_val_cols.append(val_offset)
        self.assertEqual(len(set(zone_val_cols)), 1, f"Zone columns misaligned: {zone_val_cols}")

        # 4. _print_telemetry_summary covers db_path fallback, sessions_count present/absent, and db_present=False
        from harness.commands.status import _print_telemetry_summary

        t_buf = io.StringIO()
        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False), patch("sys.stdout", t_buf):
            _print_telemetry_summary({"db_present": True, "db_path": "/tmp/custom.db", "sessions_count": 2, "steps_count": 5, "tool_calls_count": 1})
            _print_telemetry_summary({"db_present": True, "db_path": "/tmp/custom.db"})
            _print_telemetry_summary({"db_present": True, "db_path": ""})
        t_out = t_buf.getvalue()
        self.assertIn("custom.db (2 sessions, 5 steps, 1 tools)", t_out)
        self.assertIn("custom.db (present)", t_out)
        self.assertIn("telemetry.db (present)", t_out)

        # 4. Specialist Subagents [TypeName=self] alignment
        bracket_cols = [
            ln.index("[TypeName=")
            for ln in lines
            if "[TypeName=" in ln
        ]
        self.assertGreaterEqual(len(bracket_cols), 9)
        self.assertEqual(len(set(bracket_cols)), 1, f"Playbook columns misaligned: {bracket_cols}")

    def test_cmd_status_widget_desktop_write_cli_and_json(self) -> None:
        sub_obj = SimpleNamespace(
            conversation_id="sub-widget-01",
            role="builder",
            step_count=10,
            token_count=20_000,
            max_context_tokens=512_000,
            health_zone="HEALTHY",
            recommendation="REUSE",
            latency_ms=3.5,
        )
        art_dir = self.root / "artifacts"
        (self.root / ".agents" / "artifacts").mkdir(parents=True)
        (self.root / ".agents" / "artifacts" / "PARKED_STATE.md").write_text("# Parked", encoding="utf-8")

        env_patch = {
            "AGYIS_CONVERSATIONS_DIR": str(self.conv_dir),
            "AGYIS_CONVERSATION_ID": self.conv_id,
            "ANTIGRAVITY_CONVERSATION_ID": self.conv_id,
            "NO_COLOR": "1",
        }
        with patch.dict(os.environ, env_patch, clear=False), \
             patch("harness.commands.status.DEFAULT_DB", self.root / "missing_telem.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing_telem.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[sub_obj]):

            # Desktop + --write
            out_d = io.StringIO()
            with patch("sys.stdout", out_d):
                rc_d = cmd_status(argparse.Namespace(
                    json=False,
                    widget=True,
                    surface="desktop",
                    artifact_dir=art_dir,
                    write=True,
                    workspace_dir=self.root,
                ))
            self.assertEqual(rc_d, 0)
            txt_d = out_d.getvalue()
            html_file = art_dir / "status_board.html"
            self.assertTrue(html_file.is_file())
            self.assertIn(f'<agent-embed src="{html_file.resolve().as_uri()}"></agent-embed>', txt_d)
            self.assertIn("[builder (sub-widget-0)](conversation://sub-widget-01)", txt_d)
            self.assertIn("[Parked State Ledger](file://", txt_d)

            # CLI surface
            out_c = io.StringIO()
            with patch("sys.stdout", out_c):
                rc_c = cmd_status(argparse.Namespace(
                    json=False,
                    widget=True,
                    surface="cli",
                    artifact_dir=None,
                    write=False,
                    workspace_dir=self.root,
                ))
            self.assertEqual(rc_c, 0)
            txt_c = out_c.getvalue()
            self.assertIn("Agyis Harness Status", txt_c)
            self.assertIn("agy --conversation sub-widget-01", txt_c)
            self.assertNotIn("<agent-embed", txt_c)
            self.assertNotIn("conversation://", txt_c)

            # JSON widget output
            out_j = io.StringIO()
            with patch("sys.stdout", out_j):
                rc_j = cmd_status(argparse.Namespace(
                    json=True,
                    widget=True,
                    surface="desktop",
                    artifact_dir=art_dir,
                    write=True,
                    workspace_dir=self.root,
                ))
            self.assertEqual(rc_j, 0)
            payload = json.loads(out_j.getvalue())
            self.assertTrue(payload["success"])
            self.assertTrue(payload["is_desktop"])
            self.assertEqual(payload["suggested_filename"], "status_board.html")
            self.assertEqual(payload["written_path"], str(html_file.resolve()))
            self.assertIn("json_payload", payload)
            self.assertIn("fallback_markdown", payload)

    def test_status_cache_health_mcp_eager_fallback_and_short_gap(self) -> None:
        """A3: agyis status surfaces mcp_tool_tokens >5K warning and 3-way short_gap split in JSON + text."""
        def _varint(n: int) -> bytes:
            out = bytearray()
            while True:
                b = n & 0x7F
                n >>= 7
                out.append((b | 0x80) if n else b)
                if not n:
                    break
            return bytes(out)

        def _vf(fn: int, val: int) -> bytes:
            return _varint(fn << 3) + _varint(val)

        def _ld(fn: int, data: bytes) -> bytes:
            return _varint((fn << 3) | 2) + _varint(len(data)) + data

        def _gen_blob(inp: int, mcp_tok: int = 0) -> bytes:
            usage = _vf(2, inp) + _vf(10, 50)
            blob = _ld(1, _ld(4, usage) + _ld(19, b"gemini-4-neon"))
            if mcp_tok > 0:
                tb = _vf(2, mcp_tok + 10_000) + _ld(1, _vf(2, 4) + _vf(4, mcp_tok)) + _ld(1, _vf(2, 7) + _vf(4, 10_000))
                blob += _ld(10, _ld(3, tb))
            return blob

        def _write_pb_db(cid: str, mcp_tok: int) -> None:
            dbp = self.conv_dir / f"{cid}.db"
            conn = sqlite3.connect(dbp)
            conn.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
            conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, metadata BLOB, step_payload BLOB)")
            blobs = [_gen_blob(10_000), _gen_blob(5_000), _gen_blob(4_000), _gen_blob(3_000, mcp_tok=mcp_tok)]
            for i, b in enumerate(blobs):
                conn.execute("INSERT INTO gen_metadata VALUES (?, ?)", (i, b))
            for sidx, ep in ((10, 1_700_000_000), (20, 1_700_000_015), (30, 1_700_000_030), (40, 1_700_000_045)):
                conn.execute("INSERT INTO steps VALUES (?, 15, ?, NULL)", (sidx, _ld(1, _vf(1, ep))))
            conn.execute("INSERT INTO steps VALUES (15, 101, NULL, ?)", (b"[Message] swarm_wait wakeup",))
            conn.execute("INSERT INTO steps VALUES (25, 101, NULL, ?)", (b"[AGYIS ROLE RE-ANCHOR: builder]",))
            conn.commit()
            conn.close()

        # 1. Exactly 5,000 -> NO warning
        ok_cid = "status-mcp-5000"
        _write_pb_db(ok_cid, mcp_tok=5_000)
        ok_env = {
            "AGYIS_CONVERSATIONS_DIR": str(self.conv_dir),
            "AGYIS_CONVERSATION_ID": ok_cid,
            "ANTIGRAVITY_CONVERSATION_ID": ok_cid,
            "NO_COLOR": "1",
        }
        with patch.dict(os.environ, ok_env, clear=False), \
             patch("harness.commands.status.DEFAULT_DB", self.root / "missing_telem.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing_telem.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[]):
            buf_ok_j = io.StringIO()
            with patch("sys.stdout", buf_ok_j):
                self.assertEqual(cmd_status(argparse.Namespace(json=True, widget=False, workspace_dir=self.root)), 0)
            ch_ok = json.loads(buf_ok_j.getvalue())["cache_health"]
            self.assertFalse(ch_ok["mcp_eager_fallback_warning"])
            self.assertEqual(ch_ok["max_mcp_tool_tokens"], 5_000)

            buf_ok_t = io.StringIO()
            with patch("sys.stdout", buf_ok_t):
                self.assertEqual(cmd_status(argparse.Namespace(json=False, widget=False, workspace_dir=self.root)), 0)
            self.assertNotIn("MCP Eager Fallback", buf_ok_t.getvalue())

        # 2. 7,500 (>5,000) -> warning + 3-way short_gap split in JSON and text
        warn_cid = "status-mcp-7500"
        _write_pb_db(warn_cid, mcp_tok=7_500)
        warn_env = {
            "AGYIS_CONVERSATIONS_DIR": str(self.conv_dir),
            "AGYIS_CONVERSATION_ID": warn_cid,
            "ANTIGRAVITY_CONVERSATION_ID": warn_cid,
            "NO_COLOR": "1",
        }
        with patch.dict(os.environ, warn_env, clear=False), \
             patch("harness.commands.status.DEFAULT_DB", self.root / "missing_telem.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing_telem.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[]):
            buf_j = io.StringIO()
            with patch("sys.stdout", buf_j):
                self.assertEqual(cmd_status(argparse.Namespace(json=True, widget=False, workspace_dir=self.root)), 0)
            ch = json.loads(buf_j.getvalue())["cache_health"]
            self.assertTrue(ch["mcp_eager_fallback_warning"])
            self.assertEqual(ch["mcp_eager_fallback_sessions"], [warn_cid])
            self.assertEqual(ch["max_mcp_tool_tokens"], 7_500)
            self.assertEqual(ch["cold_causes"]["short_gap"], 3)
            self.assertEqual(
                ch["short_gap_breakdown"],
                {"short_gap_swarm_message": 1, "short_gap_hook": 1, "short_gap_pure_tool": 1},
            )
            self.assertEqual(sum(ch["short_gap_breakdown"].values()), ch["cold_causes"]["short_gap"])
            self.assertEqual(sum(ch["short_gap_token_breakdown"].values()), ch["cold_cause_tokens"]["short_gap"])

            buf_t = io.StringIO()
            with patch("sys.stdout", buf_t):
                self.assertEqual(cmd_status(argparse.Namespace(json=False, widget=False, workspace_dir=self.root)), 0)
            txt = buf_t.getvalue()
            self.assertIn("MCP Eager Fallback: mcp_tool_tokens=7,500 (>5,000)", txt)
            self.assertIn("swarm_message=1, hook=1, pure_tool=1", txt)

            from harness.commands.status import _print_cache_health_diagnostics

            buf_u20 = io.StringIO()
            with patch("sys.stdout", buf_u20):
                _print_cache_health_diagnostics({
                    "estimated_cost_usd": 8.5,
                    "est_tier_5h_pct": {"tier": "ultra_20x", "gemini": 1.25, "3p": 4.0},
                    "est_paid_pro_5h_pct": {"gemini": 25.0, "3p": 40.0},
                    "est_to_actual_ratio": 1.33,
                    "flags": [],
                })
            u20_txt = buf_u20.getvalue()
            self.assertIn("Quota Burn:", u20_txt)
            self.assertIn("1.25% ultra_20x 5h", u20_txt)
            self.assertIn("4.00% ultra_20x 5h", u20_txt)

            buf_fb = io.StringIO()
            with patch("sys.stdout", buf_fb):
                _print_cache_health_diagnostics({
                    "estimated_cost_usd": 4.0,
                    "est_tier_5h_pct": {},
                    "est_paid_pro_5h_pct": {"gemini": 12.5, "3p": 2.0},
                    "flags": [],
                })
            fb_txt = buf_fb.getvalue()
            self.assertIn("12.50% 5h", fb_txt)
            self.assertIn("2.00% 5h", fb_txt)
            self.assertNotIn("paid_pro 5h", fb_txt)


class TestWave2ContinuitySkillsUX(unittest.TestCase):
    """Validates Wave 2 continuity skills: byte cap <24KB, ToC integrity, and Tiered Native UX."""

    def test_wave2_skills_size_toc_and_tiered_ux(self) -> None:
        for skill_name in WAVE2_SKILLS:
            with self.subTest(skill=skill_name):
                skill_md = DEFAULT_SKILLS_DIR / skill_name / "SKILL.md"
                self.assertTrue(skill_md.is_file())
                self.assertLess(skill_md.stat().st_size, PLATFORM_SKILL_MAX_BYTES)

                lines = skill_md.read_text(encoding="utf-8").splitlines()
                headings = _extract_markdown_headings(lines)
                toc_entries = [h for h in headings if h[1] == 2 and h[2] == "Table of Contents"]
                self.assertEqual(len(toc_entries), 1, f"{skill_name} must have exactly one ## Table of Contents")

                toc_start = toc_entries[0][0] + 1
                toc_end = len(lines)
                for idx in range(toc_start, len(lines)):
                    stripped = lines[idx].strip()
                    if stripped == "---" or stripped.startswith("## "):
                        toc_end = idx
                        break

                toc_block = "\n".join(lines[toc_start:toc_end])
                anchors = re.findall(r"\[[^\]]+\]\(#([^)\s]+)\)", toc_block)
                self.assertGreater(len(anchors), 0)

                all_slugs = {h[3] for h in headings}
                for anchor in anchors:
                    self.assertIn(anchor, all_slugs, f"{skill_name} broken ToC anchor #{anchor}")

                h2_slugs = {h[3] for h in headings if h[1] == 2 and h[2] != "Table of Contents"}
                self.assertEqual(sorted(h2_slugs - set(anchors)), [], f"{skill_name} ToC missing H2 headings")

                spec = get_skill(skill_name)
                self.assertIsNotNone(spec)
                assert spec is not None
                for token in ("<agent-embed", "conversation://", "file://", "agyis status --widget"):
                    self.assertIn(token, spec.body, f"{skill_name} missing Tiered UX token {token}")


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import argparse
import sqlite3
from harness.commands.status import _load_live_hooks_summary, cmd_status
from harness.trajectory.health import resolve_display_velocity_tier

class TestHooksSummaryAndStatusRender(unittest.TestCase):
    """Verifies flat PreInvocation & Stop hook rendering and burn-rate clamping in `agyis status`."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_load_live_hooks_summary_parses_real_preinvocation_and_stop(self) -> None:
        """Real harness/hooks/hooks.json renders non-blank PreInvocation and Stop checks."""
        checks, blocks = _load_live_hooks_summary()
        self.assertIn("pre-invocation", checks)
        self.assertIn("verification-fence", checks)

        by_name = {b["name"]: b for b in blocks}
        self.assertIn("agyis-compaction-advisory", by_name)
        advisory = by_name["agyis-compaction-advisory"]
        self.assertEqual(advisory["events"], ["PreInvocation", "SessionStart"])
        self.assertEqual(advisory["checks"], ["pre-invocation"])

        fence = by_name["agyis-stop-verification-fence"]
        self.assertIn("Stop", fence["events"])
        self.assertIn("verification-fence", fence["checks"])


    def test_load_live_hooks_summary_custom_flat_and_module_commands(self) -> None:
        """Flat hook entries using -m module or script paths never yield empty check names."""
        custom_hooks = self.root / "hooks.json"
        custom_hooks.write_text(
            json.dumps({
                "custom-pre": {
                    "PreInvocation": [
                        {"type": "command", "command": "python3 -m harness.hooks.pre_invocation_hook", "timeout": 5}
                    ]
                },
                "custom-stop": {
                    "Stop": [
                        {"type": "command", "command": "python3 /opt/hooks/stop_fence.py"}
                    ]
                },
            }),
            encoding="utf-8",
        )
        checks, blocks = _load_live_hooks_summary(hooks_path=custom_hooks)
        self.assertEqual(checks, ["pre-invocation-hook", "stop-fence"])
        self.assertEqual(blocks[0]["checks"], ["pre-invocation-hook"])
        self.assertEqual(blocks[1]["checks"], ["stop-fence"])


    def test_resolve_display_velocity_tier_boundaries(self) -> None:
        """Exhaustive boundary tests for 25% fill and 5.0-minute compaction ETA gate."""
        self.assertEqual(resolve_display_velocity_tier(20_000, 256_000, "CRITICAL", 40.0), "ELEVATED")
        self.assertEqual(resolve_display_velocity_tier(50_000, 1_000_000, "CRITICAL", None), "ELEVATED")
        self.assertEqual(resolve_display_velocity_tier(63_999, 256_000, "CRITICAL", 5.1), "ELEVATED")
        self.assertEqual(resolve_display_velocity_tier(64_000, 256_000, "CRITICAL", 40.0), "CRITICAL")
        self.assertEqual(resolve_display_velocity_tier(20_000, 256_000, "CRITICAL", 5.0), "CRITICAL")
        self.assertEqual(resolve_display_velocity_tier(20_000, 256_000, "ELEVATED", 40.0), "ELEVATED")
        self.assertEqual(resolve_display_velocity_tier(20_000, 256_000, "SAFE", None), "SAFE")
        self.assertEqual(resolve_display_velocity_tier(20_000, 0, "CRITICAL", 40.0), "CRITICAL")


    def test_cmd_status_text_and_json_clamp_low_fill_critical_and_show_preinvocation(self) -> None:
        """`agyis status` renders `pre-invocation` (never blank) and clamps low-fill CRITICAL burn to ELEVATED."""
        conv_dir = self.root / "conversations"
        conv_dir.mkdir(parents=True)
        conv_id = "status-low-fill-burn"
        db_path = conv_dir / f"{conv_id}.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, token_count INTEGER, created_at TEXT)")
        conn.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data TEXT)")
        # 48,353 / 512,000 = 9.4% fill, +10,000 tok/min -> raw velocity_tier = CRITICAL, ETA ~41m
        conn.execute("INSERT INTO steps VALUES (1, 38353, '2026-11-27 12:00:00')")
        conn.execute("INSERT INTO steps VALUES (2, 48353, '2026-11-27 12:01:00')")
        conn.execute(
            "INSERT INTO gen_metadata VALUES (1, ?)",
            (json.dumps({"chatStartMetadata": {"contextWindowMetadata": {"estimatedTokensUsed": 48353, "maxContextTokens": 512000}}}),),
        )
        conn.commit()
        conn.close()

        env_patch = {
            "AGYIS_CONVERSATIONS_DIR": str(conv_dir),
            "AGYIS_CONVERSATION_ID": conv_id,
            "ANTIGRAVITY_CONVERSATION_ID": conv_id,
            "NO_COLOR": "1",
        }
        with patch.dict(os.environ, env_patch, clear=False), \
             patch("harness.commands.status.DEFAULT_DB", self.root / "missing_telem.db"), \
             patch("harness.telemetry.config.resolve_db_path", return_value=self.root / "missing_telem.db"), \
             patch("harness.subagents.list_active_subagent_statuses", return_value=[]):
            out_txt = io.StringIO()
            with patch("sys.stdout", out_txt):
                rc_txt = cmd_status(argparse.Namespace(json=False, workspace_dir=self.root))
            self.assertEqual(rc_txt, 0)
            rendered = out_txt.getvalue()
            self.assertIn("pre-invocation", rendered)
            self.assertNotIn("●                          (PreInvocation)", rendered)
            self.assertIn("+10,000 tok/min", rendered)
            self.assertIn(" - ELEVATED", rendered)
            self.assertNotIn(" - CRITICAL", rendered)

            out_json = io.StringIO()
            with patch("sys.stdout", out_json):
                rc_json = cmd_status(argparse.Namespace(json=True, workspace_dir=self.root))
            self.assertEqual(rc_json, 0)
            payload = json.loads(out_json.getvalue())
            self.assertIn("pre-invocation", payload["active_hooks"])
            self.assertEqual(payload["token_metrics"]["velocity_tier"], "ELEVATED")
            self.assertAlmostEqual(payload["token_metrics"]["burn_rate_tokens_per_min"], 10000.0, places=1)
            self.assertIsNotNone(payload["token_metrics"]["mins_to_compaction"])


if __name__ == "__main__":
    unittest.main()
