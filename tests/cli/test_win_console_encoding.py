# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for Windows CP1252 console encoding hardening (Track 1).

Verifies:
- harness.utils.stdio is a pure stdlib leaf module
- ensure_utf8_stdio() reconfigures real CP1252 TextIOWrapper streams to UTF-8
  without raising on mocks, closed streams, or missing attributes, and honors
  AGYIS_KEEP_STDIO_ENCODING
- can_encode() respects AGYIS_ASCII and strict encoding checks
- harness.utils.theme.{badge,banner,rule,status_line,format_table} fall back to
  ASCII on non-reconfigurable CP1252 streams and AGYIS_ASCII=1 while preserving
  Orbital Aegis Unicode glyphs on UTF-8 streams
- Real subprocess invocations of `python3 -m harness.cli --version` and
  `install --dry-run` under PYTHONIOENCODING=cp1252 and PYTHONUTF8=0 exit 0
"""

from __future__ import annotations

import ast
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest

from harness.utils import stdio, theme

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


class _NonReconfigurableCP1252(io.TextIOWrapper):
    """Real CP1252 TextIOWrapper whose reconfigure() is absent/disabled to test fallback."""

    def reconfigure(self, **kwargs):  # type: ignore[override]
        raise io.UnsupportedOperation("reconfigure disabled")


class _FakeBrokenEncodingStream:
    """Minimal stream object whose encoding property raises."""

    @property
    def encoding(self) -> str:
        raise OSError("no encoding")


class _FakeNoneEncodingStream:
    """Minimal stream with encoding=None."""

    encoding = None


class _RaisingReconfigureStream:
    """Minimal CP1252-like stream whose reconfigure() raises a chosen exception."""

    def __init__(self, exc: Exception) -> None:
        self.encoding = "cp1252"
        self.closed = False
        self._exc = exc

    def reconfigure(self, **kwargs) -> None:
        raise self._exc


class TestStdioHelper(unittest.TestCase):
    """Validates ensure_utf8_stdio() and can_encode() contracts."""

    def test_pure_stdlib_leaf_invariant(self) -> None:
        stdio_path = REPO_ROOT / "harness" / "utils" / "stdio.py"
        tree = ast.parse(stdio_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith("harness"), f"Forbidden harness import: {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                self.assertFalse(mod.startswith("harness"), f"Forbidden harness import: {mod}")

    def test_ensure_utf8_stdio_reconfigures_real_cp1252_streams(self) -> None:
        out_buf = io.BytesIO()
        err_buf = io.BytesIO()
        in_buf = io.BytesIO("●\n".encode("utf-8"))
        out_stream = io.TextIOWrapper(out_buf, encoding="cp1252", errors="strict")
        err_stream = io.TextIOWrapper(err_buf, encoding="cp1252", errors="strict")
        in_stream = io.TextIOWrapper(in_buf, encoding="cp1252", errors="strict")
        try:
            with patch.dict(os.environ, {"AGYIS_KEEP_STDIO_ENCODING": ""}, clear=False):
                with (
                    patch.object(sys, "stdin", in_stream),
                    patch.object(sys, "stdout", out_stream),
                    patch.object(sys, "stderr", err_stream),
                ):
                    stdio.ensure_utf8_stdio(include_stdin=True)
                    self.assertEqual(in_stream.encoding.lower(), "utf-8")
                    self.assertEqual(in_stream.errors, "replace")
                    self.assertEqual(out_stream.encoding.lower(), "utf-8")
                    self.assertEqual(out_stream.errors, "replace")
                    self.assertEqual(err_stream.encoding.lower(), "utf-8")
                    self.assertEqual(err_stream.errors, "replace")
                    self.assertEqual(in_stream.read().strip(), "●")
                    out_stream.write(theme.badge("PASS", "ok", stream=out_stream) + " \ud800\n")
                    err_stream.write(theme.badge("FAIL", "err", stream=err_stream) + " \ud800\n")
                    out_stream.flush()
                    err_stream.flush()
            decoded_out = out_buf.getvalue().decode("utf-8")
            decoded_err = err_buf.getvalue().decode("utf-8")
            self.assertIn("● ok ?", decoded_out)
            self.assertIn("✕ err ?", decoded_err)
        finally:
            in_stream.close()
            out_stream.close()
            err_stream.close()

    def test_ensure_utf8_stdio_reconfigures_cp437_stream(self) -> None:
        buf = io.BytesIO()
        cp437_stream = io.TextIOWrapper(buf, encoding="cp437", errors="strict")
        try:
            with patch.dict(os.environ, {"AGYIS_KEEP_STDIO_ENCODING": ""}, clear=False):
                stdio.ensure_utf8_stream(cp437_stream)
                self.assertEqual(cp437_stream.encoding.lower(), "utf-8")
                self.assertEqual(cp437_stream.errors, "replace")
                cp437_stream.write("●\n")
                cp437_stream.flush()
            self.assertEqual(buf.getvalue().decode("utf-8").strip(), "●")
        finally:
            cp437_stream.close()

    def test_ensure_utf8_stdio_honors_keep_env_and_safe_noops(self) -> None:
        out_stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
        closed_stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
        closed_stream.close()
        try:
            for val in ("1", "true", "yes"):
                with patch.dict(os.environ, {"AGYIS_KEEP_STDIO_ENCODING": val}, clear=False):
                    with patch.object(sys, "stdout", out_stream):
                        stdio.ensure_utf8_stdio()
                self.assertEqual(out_stream.encoding.lower(), "cp1252")

            with patch.dict(os.environ, {"AGYIS_KEEP_STDIO_ENCODING": ""}, clear=False):
                for candidate in (
                    io.StringIO(),
                    closed_stream,
                    None,
                    _FakeBrokenEncodingStream(),
                    _FakeNoneEncodingStream(),
                    _RaisingReconfigureStream(OSError("os failure")),
                    _RaisingReconfigureStream(ValueError("bad value")),
                    object(),
                ):
                    with patch.object(sys, "stdout", candidate), patch.object(sys, "stderr", candidate):
                        stdio.ensure_utf8_stdio()
        finally:
            out_stream.close()

    def test_can_encode_respects_agyis_ascii_and_stream_encoding(self) -> None:
        cp_stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
        utf_stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="strict")
        ascii_stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
        try:
            with patch.dict(os.environ, {"AGYIS_ASCII": ""}, clear=False):
                self.assertTrue(stdio.can_encode("●", utf_stream))
                self.assertFalse(stdio.can_encode("●", cp_stream))
                self.assertTrue(stdio.can_encode("•", cp_stream))
                self.assertFalse(stdio.can_encode("•", ascii_stream))
                self.assertTrue(stdio.can_encode("●", io.StringIO()))

            for truthy in ("1", "true", "YES"):
                with patch.dict(os.environ, {"AGYIS_ASCII": truthy}, clear=False):
                    self.assertFalse(stdio.can_encode("ok", utf_stream))
        finally:
            cp_stream.close()
            utf_stream.close()
            ascii_stream.close()


class TestThemeAsciiFallback(unittest.TestCase):
    """Validates Orbital Aegis theme ASCII fallback on CP1252 and AGYIS_ASCII=1."""

    def test_cp1252_non_reconfigurable_stream_renders_ascii_without_error(self) -> None:
        buf = io.BytesIO()
        cp_stream = _NonReconfigurableCP1252(buf, encoding="cp1252", errors="strict")
        try:
            with patch.dict(os.environ, {"NO_COLOR": "1", "AGYIS_ASCII": "", "AGYIS_KEEP_STDIO_ENCODING": ""}, clear=False):
                with patch.object(sys, "stdout", cp_stream):
                    stdio.ensure_utf8_stdio()
                parts = [
                    theme.badge("PASS", "OK", stream=cp_stream),
                    theme.badge("WARN", "WARN", stream=cp_stream),
                    theme.badge("FAIL", "FAIL", stream=cp_stream),
                    theme.badge("INFO", "INFO", stream=cp_stream),
                    theme.badge("BRAND", "BRAND", stream=cp_stream),
                    theme.rule(width=10, stream=cp_stream),
                    theme.rule("━", width=10, stream=cp_stream),
                    theme.rule("═", width=5, stream=cp_stream),
                    theme.banner("AGYIS", subtitle="Sub", badge_label="PASS", status="PASS", width=40, stream=cp_stream),
                    theme.status_line("Hooks", "ok", status="PASS", label_width=8, stream=cp_stream),
                    theme.format_table(["Col", "Val"], [[theme.badge("PASS", "OK", stream=cp_stream), "1"]], stream=cp_stream),
                ]
                rendered = "\n".join(parts) + "\n"
                cp_stream.write(rendered)
                cp_stream.flush()
            decoded = buf.getvalue().decode("cp1252")
            self.assertIn("* OK", decoded)
            self.assertIn("! WARN", decoded)
            self.assertIn("x FAIL", decoded)
            self.assertIn("o INFO", decoded)
            self.assertIn("----------", decoded)
            self.assertIn("==========", decoded)
            self.assertIn("?????", decoded)
            self.assertIn("* AGYIS [PASS]", decoded)
            self.assertIn("  * Hooks    ok", decoded)
            self.assertIn("| Col", decoded)
            for forbidden in ("●", "◆", "▲", "✕", "○", "▸", "━", "─", "│", "═"):
                self.assertNotIn(forbidden, decoded)
        finally:
            cp_stream.close()

    def test_agyis_ascii_forces_ascii_even_on_utf8_stream(self) -> None:
        utf_stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="strict")
        try:
            with patch.dict(os.environ, {"NO_COLOR": "1", "AGYIS_ASCII": "1"}, clear=False):
                self.assertEqual(theme.badge("PASS", "OK", stream=utf_stream), "* OK")
                self.assertEqual(theme.badge("BRAND", "AGY", stream=utf_stream), "* AGY")
                self.assertEqual(theme.badge("WARN", "STALE", stream=utf_stream), "! STALE")
                self.assertEqual(theme.badge("FAIL", "DEAD", stream=utf_stream), "x DEAD")
                self.assertEqual(theme.badge("INFO", "IDLE", stream=utf_stream), "o IDLE")
                self.assertEqual(theme.rule(width=5, stream=utf_stream), "-----")
                self.assertEqual(theme.rule("━", width=5, stream=utf_stream), "=====")
                self.assertEqual(theme.rule("═", width=5, stream=utf_stream), "?????")
                self.assertIn("| A |", theme.format_table(["A"], [["1"]], stream=utf_stream))
                self.assertEqual(theme.status_line("S", "ok", status="PASS", stream=utf_stream), "  * S ok")
                self.assertIn("* T", theme.banner("T", width=16, stream=utf_stream))
        finally:
            utf_stream.close()

    def test_utf8_stream_preserves_unicode_glyphs(self) -> None:
        utf_stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="strict")
        try:
            with patch.dict(os.environ, {"NO_COLOR": "1", "AGYIS_ASCII": ""}, clear=False):
                self.assertEqual(theme.badge("PASS", "OK", stream=utf_stream), "● OK")
                self.assertEqual(theme.badge("WARN", "STALE", stream=utf_stream), "▲ STALE")
                self.assertEqual(theme.badge("FAIL", "DEAD", stream=utf_stream), "✕ DEAD")
                self.assertEqual(theme.badge("INFO", "IDLE", stream=utf_stream), "○ IDLE")
                self.assertEqual(theme.badge("BRAND", "AGY", stream=utf_stream), "◆ AGY")
                self.assertEqual(theme.rule(width=5, stream=utf_stream), "─────")
                self.assertIn("━" * 16, theme.banner("T", width=16, stream=utf_stream))
                self.assertIn("│ A │", theme.format_table(["A"], [["1"]], stream=utf_stream))
        finally:
            utf_stream.close()


class TestSubprocessCP1252CLI(unittest.TestCase):
    """Real subprocess checks under PYTHONIOENCODING=cp1252 and PYTHONUTF8=0."""

    def test_cli_version_and_install_dry_run_under_cp1252(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "NO_COLOR": "1",
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
                "AGYIS_HARNESS_STATE_DIR": str(tmp_path / "state"),
                "AGYIS_PLUGINS_DIR": str(tmp_path / "plugins"),
            }
            env.pop("AGYIS_KEEP_STDIO_ENCODING", None)
            env.pop("AGYIS_ASCII", None)

            ver_proc = subprocess.run(
                [sys.executable, "-m", "harness.cli", "--version"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(ver_proc.returncode, 0, msg=ver_proc.stderr.decode("utf-8", errors="replace"))
            self.assertIn("agyis-harness", ver_proc.stdout.decode("utf-8", errors="replace"))

            inst_proc = subprocess.run(
                [sys.executable, "-m", "harness.cli", "install", "--dry-run"],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(
                inst_proc.returncode,
                0,
                msg=f"stdout={inst_proc.stdout!r}\nstderr={inst_proc.stderr!r}",
            )
            stderr_text = inst_proc.stderr.decode("utf-8", errors="replace")
            self.assertNotIn("UnicodeEncodeError", stderr_text)
            self.assertTrue(inst_proc.stdout.decode("utf-8", errors="replace").strip())

            # Also verify non-reconfigurable fallback path via AGYIS_KEEP_STDIO_ENCODING=1 + AGYIS_ASCII=1.
            fallback_env = {
                **env,
                "AGYIS_KEEP_STDIO_ENCODING": "1",
                "AGYIS_ASCII": "1",
            }
            fb_proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from harness.utils import stdio, theme; stdio.ensure_utf8_stdio(); print(theme.badge('PASS', 'dry'))",
                ],
                cwd=str(REPO_ROOT),
                env=fallback_env,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(fb_proc.returncode, 0, msg=fb_proc.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(fb_proc.stdout.decode("cp1252").strip(), "* dry")

            # Also verify auto-detection of CP1252 WITHOUT forcing AGYIS_ASCII=1.
            autodetect_env = {
                **env,
                "AGYIS_KEEP_STDIO_ENCODING": "1",
                "AGYIS_ASCII": "",
            }
            ad_proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from harness.utils import stdio, theme; stdio.ensure_utf8_stdio(); print(theme.badge('PASS', 'dry'))",
                ],
                cwd=str(REPO_ROOT),
                env=autodetect_env,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(ad_proc.returncode, 0, msg=ad_proc.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(ad_proc.stdout.decode("cp1252").strip(), "* dry")

    def test_mcp_app_server_utf8_jsonrpc_under_cp1252(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = {
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "PYTHONUTF8": "0",
                "NO_COLOR": "1",
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
                "AGYIS_HARNESS_STATE_DIR": str(tmp_path / "state"),
            }
            env.pop("AGYIS_KEEP_STDIO_ENCODING", None)
            env.pop("AGYIS_ASCII", None)

            req_payload = (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"clientInfo": {"name": "win-client-●"}},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from harness.gui.mcp_app import run_mcp_app_server; raise SystemExit(run_mcp_app_server(fleet_auto_launch=False))",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                input=req_payload,
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))
            lines = [line for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 1, f"Expected 1 JSON-RPC line, got: {lines!r}")
            parsed = json.loads(lines[0])
            self.assertEqual(parsed.get("jsonrpc"), "2.0")
            self.assertEqual(parsed.get("id"), 1)
            self.assertEqual(parsed.get("result", {}).get("serverInfo", {}).get("name"), "agyis-hud")


if __name__ == "__main__":
    unittest.main()
