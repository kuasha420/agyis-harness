# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for P0 `agyis fleet exec` quoting, local alias resolution, and board client ECONNREFUSED."""

from __future__ import annotations

import errno
import io
import shlex
import subprocess
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.fleet import board_client
from harness.fleet.dispatch import exec_on_node, format_exec_command
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.win_probes import build_win_python_stdin_runner_command


def _posix_manifest() -> FleetManifest:
    return FleetManifest(
        anchor="desktop",
        nodes=[
            FleetNode(alias="desktop", ssh_host="localhost", role="anchor", is_local=True, hardware_tags=("linux",)),
            FleetNode(alias="laptop", ssh_host="laptop.local", role="worker", is_local=False, hardware_tags=("linux",)),
            FleetNode(alias="win11", ssh_host="win11.local", role="worker", is_local=False, hardware_tags=("windows", "win11")),
        ],
    )


class TestFleetExecQuoting(unittest.TestCase):
    """Ensure multi-token `fleet exec` never splits shell strings into bare `export`."""

    def test_single_token_preserves_compound_command_string(self) -> None:
        raw = "git status && echo ok"
        self.assertEqual(format_exec_command([raw], is_windows=False), raw)
        self.assertEqual(format_exec_command([raw], is_windows=True), raw)

    def test_posix_multi_token_quotes_sh_c_export_safely(self) -> None:
        tokens = ["sh", "-c", 'export PATH="$HOME/.local/bin:$PATH"; echo SAFE_OK']
        quoted = format_exec_command(tokens, is_windows=False)
        self.assertEqual(quoted, shlex.join(tokens))
        # Parsing the quoted command with shlex must preserve the 3rd arg intact (no bare export).
        self.assertEqual(shlex.split(quoted), tokens)

    def test_windows_multi_token_uses_powershell_call_operator(self) -> None:
        tokens = ["python", "-c", "print('SAFE_OK')"]
        quoted = format_exec_command(tokens, is_windows=True)
        self.assertEqual(quoted, "& 'python' '-c' 'print(''SAFE_OK'')'")

    def test_exec_on_node_posix_sh_c_does_not_leak_env(self) -> None:
        manifest = _posix_manifest()
        captured: list[str] = []

        def fake_local(cmd: str, input_text: str | None, timeout: float) -> subprocess.CompletedProcess[str]:
            captured.append(cmd)
            return subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=timeout, check=False)

        tokens = ["sh", "-c", 'export PATH="$HOME/.local/bin:$PATH"; echo SAFE_OK']
        with patch.dict("os.environ", {"GEMINI_API_KEY": "SENTINEL_SECRET_KEY"}, clear=False):
            res = exec_on_node("local", command_tokens=tokens, manifest=manifest, local_runner=fake_local)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["stdout"].strip(), "SAFE_OK")
        self.assertNotIn("SENTINEL_SECRET_KEY", res["stdout"])
        self.assertEqual(captured[0], shlex.join(tokens))

    def test_exec_on_node_windows_quotes_tokens(self) -> None:
        manifest = _posix_manifest()

        class _FakeRunner:
            def __init__(self) -> None:
                self.cmds: list[str] = []

            def run(self, *, target: str, remote_cmd: str, **kwargs) -> subprocess.CompletedProcess[str]:
                self.cmds.append(remote_cmd)
                return subprocess.CompletedProcess(args=[target], returncode=0, stdout="ok\n", stderr="")

        runner = _FakeRunner()
        res = exec_on_node(
            "win11",
            command_tokens=["python", "-c", "print('hi')"],
            manifest=manifest,
            runner=runner,  # type: ignore[arg-type]
        )
        self.assertTrue(res["ok"])
        self.assertEqual(runner.cmds[0], "& 'python' '-c' 'print(''hi'')'")

    def test_cli_fleet_exec_passes_tokens_not_unquoted_join(self) -> None:
        tokens = ["sh", "-c", "export FOO=bar; echo ok"]
        with patch("harness.fleet.dispatch.exec_on_node", return_value={"ok": True, "stdout": "ok\n", "returncode": 0}) as mock_exec, \
             patch("sys.stdout", new_callable=io.StringIO) as out_buf:
            rc = cli_main(["fleet", "exec", "laptop", "--", *tokens], prog="agyis")
        self.assertEqual(rc, 0)
        self.assertEqual(out_buf.getvalue(), "ok\n")
        self.assertEqual(mock_exec.call_count, 1)
        args, kwargs = mock_exec.call_args
        self.assertEqual(args[0], "laptop")
        self.assertEqual(kwargs["command_tokens"], tokens)
        self.assertEqual(args[1], "")


class TestManifestLocalAliasesAndWinProbes(unittest.TestCase):
    """Verify local anchor alias resolution and Windows Python/uv PATH prepending."""

    def test_manifest_resolves_local_aliases_to_anchor(self) -> None:
        manifest = _posix_manifest()
        for alias in ("local", "LOCAL", "anchor", "localhost", " coordinator "):
            with self.subTest(alias=alias):
                node = manifest.get_node(alias)
                self.assertIsNotNone(node)
                assert node is not None
                self.assertTrue(node.is_local)
                self.assertEqual(node.alias, "desktop")

    def test_win_py_locator_prepends_venv_and_uv_ahead_of_windowsapps(self) -> None:
        import base64
        import zlib

        cmd = build_win_python_stdin_runner_command("print('ok')")
        self.assertLess(len(cmd), 8191)
        marker = "FromBase64String('"
        b64 = cmd.split(marker, 1)[1].split("')", 1)[0]
        decoded = zlib.decompress(base64.b64decode(b64), -zlib.MAX_WBITS).decode("utf-8")
        self.assertIn(".venv\\Scripts\\python.exe", decoded)
        self.assertIn("uv\\python", decoded)
        self.assertIn("windowsapps", decoded.lower())
        self.assertIn("$env:PATH=", decoded)


class TestBoardClientConnectionRefused(unittest.TestCase):
    """Verify actionable recovery guidance when loopback Fleet Board refuses connection."""

    def test_loopback_econnrefused_returns_recovery_hint(self) -> None:
        exc = ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        with patch("harness.fleet.board_client.http.client.HTTPConnection") as mock_conn:
            mock_conn.return_value.request.side_effect = exc
            res = board_client.remote_board_read("http://127.0.0.1:49999", "tok-test")
        self.assertFalse(res["ok"])
        self.assertEqual(res.get("error_code"), "connection_refused")
        self.assertIn("agyis fleet board", res["error"])
        self.assertIn("agyis fleet status", res["error"])


if __name__ == "__main__":
    unittest.main()
