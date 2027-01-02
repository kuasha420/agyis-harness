#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for full Windows OpenSSH parity across harness/fleet/ and RemoteRunner."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

from harness.fleet.board_db import FleetBoardDB
from harness.fleet.board_driver import (
    WorkerHandle,
    apply_stream_event,
    build_stream_ssh_command,
)
import pytest

pytestmark = pytest.mark.unit
from harness.fleet.board_server import _run_bg_nodes_refresh
from harness.fleet.board_stream import WIN_OPENSSH_AUTH_HINT, enrich_windows_auth_error
from harness.fleet.capabilities import preflight_node_transport
from harness.fleet.dispatch import (
    _build_headless_dispatch_cmd,
    _build_visible_dispatch_cmd,
    _run_node_command,
    dispatch_task,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode
from harness.fleet.node_onboarding import (
    _build_next_steps,
    _refresh_snapshot_safe,
    derive_hardware_tags,
    discover_remote_repos,
    probe_candidates_parallel,
    probe_onboarding_candidate,
)
from harness.fleet.ops import keepawake_node, recover_node
from harness.fleet.remote_steer import _invoke_bridge, _load_bridge_script, list_remote_threads
from harness.fleet.status import probe_node_status
from harness.fleet.sync_git import (
    _build_ssh_repo_url,
    _derive_sibling_repo_path,
    _repo_basename,
    _resolve_worktree_target,
    cleanup_remote_worktree,
    provision_remote_worktree,
    sync_node_git,
)
from harness.fleet.win_probes import (
    COMPACT_PS_PREFIX,
    ENCODED_PS_PREFIX,
    WINDOWS_NODE_TAGS,
    build_win_capability_probe_command,
    build_win_keepawake_command,
    build_win_node_probe_command,
    build_win_python_stdin_runner_command,
    build_win_repo_discovery_command,
    encode_compact_powershell_command,
    encode_powershell_command,
    is_windows_node,
    load_win_node_probe_script,
    looks_like_windows_shell_error,
    ps_single_quote,
    run_local_shell,
)
from harness.remote.runner import RemoteRunner


def _decode_ps_cmd(cmd: str) -> str:
    if cmd.startswith(ENCODED_PS_PREFIX):
        b64 = cmd[len(ENCODED_PS_PREFIX):].strip()
        return base64.b64decode(b64).decode("utf-16le")
    if cmd.startswith(COMPACT_PS_PREFIX):
        m = re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", cmd)
        if not m:
            raise AssertionError(f"Expected DeflateStream base64 payload in: {cmd[:120]!r}")
        return zlib.decompress(base64.b64decode(m.group(1)), -zlib.MAX_WBITS).decode("utf-8")
    raise AssertionError(f"Expected encoded or compact PowerShell command, got: {cmd[:80]!r}")


def _is_win_ps_cmd(cmd: str) -> bool:
    return cmd.startswith((ENCODED_PS_PREFIX, COMPACT_PS_PREFIX))


def _inflate_probe_cmd(cmd: str) -> tuple[str, str]:
    inner = _decode_ps_cmd(cmd)
    return cmd, inner


def _mk_win_node(**overrides: object) -> FleetNode:
    data = {
        "alias": "win11-gaming",
        "ssh_host": "win11-gaming",
        "role": "compute",
        "hardware_tags": ("windows", "win11", "powershell", "cuda"),
        "repo_roots": ("Z:\\", "C:\\Dev\\agyis-harness"),
        "ssh_port": None,
        "enabled": True,
        "is_local": False,
    }
    data.update(overrides)
    return FleetNode(**data)  # type: ignore[arg-type]


def _mk_posix_node(**overrides: object) -> FleetNode:
    data = {
        "alias": "linux-worker",
        "ssh_host": "linux-worker",
        "role": "worker",
        "hardware_tags": ("linux", "x86_64"),
        "repo_roots": ("~/Dev/agyis-harness",),
        "ssh_port": None,
        "enabled": True,
        "is_local": False,
    }
    data.update(overrides)
    return FleetNode(**data)  # type: ignore[arg-type]


class _RecordingRunner:
    """Minimal fake RemoteRunner capturing all SSH calls and kwargs."""

    def __init__(self, responses: list[subprocess.CompletedProcess[str]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def run(self, **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(dict(kwargs))
        if not self._responses:
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        return self._responses.pop(0)

    def cleanup_target_socket(self, *_args: object, **_kwargs: object) -> list[Path]:
        return []


_WIN_PROBE_STDOUT = "\n".join([
    "HOST=WIN11-GAMING",
    "OS=windows",
    "ARCH=x86_64",
    "CPU_CORES=16",
    "LOADAVG=2.40",
    "MEM=12288/32768",
    "DISK=420G/1000G (42%)",
    "GPU=NVIDIA GeForce RTX 4090, 1024 MiB, 24564 MiB",
    "RC_DAEMON=active",
    "LS_COUNT=1",
    "AGY_CLI=agy 1.2.3",
    "AGENTAPI=available",
    "AGYIS_CLI=agyis 2.2.0",
    "GIT=Z:\\|missing|none|0",
    "GIT=C:\\Dev\\agyis-harness|develop|abc1234|2",
])


class TestWinProbeAssetAndHelpers(unittest.TestCase):
    """Verify win_node_probe.ps1 asset invariants and win_probes helper functions."""

    def test_win_node_probe_asset_invariants(self) -> None:
        script = load_win_node_probe_script()
        self.assertTrue(script.startswith("# SPDX-License-Identifier: Apache-2.0"))
        self.assertNotIn("\r\n", script)
        self.assertTrue(all(ord(ch) < 128 for ch in script), "win_node_probe.ps1 must be ASCII-clean")
        self.assertIn("Set-StrictMode -Version Latest", script)
        self.assertIn("microsoft (basic|remote) display", script.lower())
        self.assertIn("Test-Path -LiteralPath", script)
        self.assertIn("if(!$p.ExitCode){return _L $o.Result 120}", script)
        self.assertNotIn("-or $a -match 'ver'", script)
        self.assertNotIn("$e.Result", script)
        self.assertIn("if($null -eq $v){'missing'}", script)
        self.assertNotIn("Win32_Processor", script)
        self.assertNotIn("Win32_LogicalDisk", script)
        self.assertIn("[IO.DriveInfo]::new($sd)", script)
        self.assertIn("[Diagnostics.Process]::GetProcesses()", script)
        self.assertIn('gcim Win32_Process -Filter "Name=\'agy.exe\' OR Name=\'node.exe\'"', script)
        self.assertNotIn("@(gcim Win32_Process)", script)
        self.assertIn("LOADAVG=0.00", script)
        self.assertNotIn("??", script)
        self.assertNotIn("?.", script)
        # Concurrent launch: all 3 ProcessStartInfo subprocesses start before CIM OS query and before _W awaits.
        pn_idx = script.index("$pn=if($nv){_S $nv")
        pa_idx = script.index("$pa=if($ab){_S $ab")
        pi_idx = script.index("$pi=if($ib){_S $ib")
        os_idx = script.index("gcim Win32_OperatingSystem")
        wait_idx = script.index("_W $pn")
        self.assertLess(max(pn_idx, pa_idx, pi_idx), os_idx)
        self.assertLess(os_idx, wait_idx)
        for key in (
            "HOST=",
            "OS=windows",
            "ARCH=",
            "CPU_CORES=",
            "LOADAVG=",
            "MEM=",
            "DISK=",
            "GPU=",
            "RC_DAEMON=",
            "LS_COUNT=",
            "AGY_CLI=",
            "AGENTAPI=",
            "AGYIS_CLI=",
            "GIT=",
        ):
            self.assertIn(key, script)

    def test_is_windows_node_and_error_detection(self) -> None:
        for tag in WINDOWS_NODE_TAGS:
            node = _mk_posix_node(hardware_tags=(tag.upper(),))
            self.assertTrue(is_windows_node(node))
        self.assertFalse(is_windows_node(_mk_posix_node()))

        local_node = _mk_posix_node(is_local=True, hardware_tags=())
        with patch("harness.fleet.win_probes.sys.platform", "win32"):
            self.assertTrue(is_windows_node(local_node))
            # Explicit POSIX tags beat local win32 fallback (fixes macOS compat tests on Windows CI).
            local_mac = _mk_posix_node(is_local=True, hardware_tags=("macos", "arm64"))
            self.assertFalse(is_windows_node(local_mac))
            local_linux = _mk_posix_node(is_local=True, hardware_tags=("linux",))
            self.assertFalse(is_windows_node(local_linux))
        with patch("harness.fleet.win_probes.sys.platform", "linux"):
            self.assertFalse(is_windows_node(local_node))

        self.assertTrue(looks_like_windows_shell_error("At line:1 char:23 + read -r _h < /proc/sys", ""))
        self.assertTrue(looks_like_windows_shell_error("The '<' operator is reserved for future use.", ""))
        self.assertTrue(looks_like_windows_shell_error("The term 'set' is not recognized as the name of a cmdlet", ""))
        self.assertTrue(looks_like_windows_shell_error("'export' is not recognized as an internal or external command", ""))
        self.assertTrue(looks_like_windows_shell_error("", "CategoryInfo : ParserError: (:) []"))
        self.assertTrue(looks_like_windows_shell_error("The system cannot find the path specified.", ""))
        self.assertTrue(looks_like_windows_shell_error("The system cannot find the file specified.", ""))
        self.assertTrue(looks_like_windows_shell_error("HEAD was unexpected at this time.", ""))
        self.assertFalse(looks_like_windows_shell_error("Permission denied (publickey).", ""))

    def test_quoting_encoding_and_run_local_shell_no_double_wrap(self) -> None:
        self.assertEqual(ps_single_quote("C:\\Bob's Repo"), "'C:\\Bob''s Repo'")
        encoded = encode_powershell_command("Write-Output 'ok'")
        self.assertEqual(_decode_ps_cmd(encoded), "Write-Output 'ok'")

        probe_cmd = build_win_node_probe_command(["Z:\\", "C:\\Bob's Repo", "r3", "r4", "r5", "r6"])
        self.assertLess(len(probe_cmd), 8191, "5-root probe must fit under cmd.exe 8,191-char limit")
        self.assertNotIn("$", probe_cmd)
        outer, inner = _inflate_probe_cmd(probe_cmd)
        self.assertIn(",[IO.Compression.CompressionMode]0)", outer)
        self.assertTrue(inner.startswith("$RepoRoots=@('Z:\\','C:\\Bob''s Repo','r3','r4','r5');"))
        self.assertNotIn("'r6'", inner)
        self.assertIn("OS=windows", inner)
        self.assertIn("AGY_CLI=", inner)
        self.assertIn("GIT=", inner)

        # Even 5 long realistic repo roots stay well under cmd.exe's 8,191-char ceiling.
        long_roots = [f"C:\\Users\\developer\\Projects\\organization-repo-number-{i}" for i in range(1, 6)]
        long_probe_cmd = build_win_node_probe_command(long_roots)
        self.assertLess(len(long_probe_cmd), 8191)
        self.assertNotIn("$", long_probe_cmd)

        cap_decoded = _decode_ps_cmd(build_win_capability_probe_command())
        self.assertNotIn("+(if(", cap_decoded)
        self.assertIn("AGY_CLI=", cap_decoded)
        self.assertIn("AGENTAPI=", cap_decoded)
        self.assertIn("LS_COUNT=", cap_decoded)

        with patch("harness.fleet.win_probes.subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess([], 0, "ok", "")
            run_local_shell(encoded, is_windows=True, timeout=5.0)
            argv = mock_run.call_args[0][0]
            self.assertEqual(argv[:4], ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand"])
            self.assertEqual(argv[4], encoded[len(ENCODED_PS_PREFIX):])
            # Verify no double-wrapping!
            self.assertEqual(base64.b64decode(argv[4]).decode("utf-16le"), "Write-Output 'ok'")

            compact = encode_compact_powershell_command("Write-Output 'compact'")
            run_local_shell(compact, is_windows=True, timeout=5.0)
            argv_c = mock_run.call_args[0][0]
            self.assertEqual(argv_c[:4], ["powershell", "-NoProfile", "-NonInteractive", "-Command"])
            self.assertNotIn("-EncodedCommand", argv_c)

            run_local_shell("echo hi", is_windows=False, login_shell=True, timeout=5.0)
            self.assertEqual(mock_run.call_args[0][0], ["bash", "-l", "-c", "echo hi"])

    def test_python_stdin_runner_sizing_and_encoding(self) -> None:
        small = build_win_python_stdin_runner_command("import sys; print(sys.stdin.read())")
        self.assertLess(len(small), 8191)
        self.assertNotIn("$", small)
        small_dec = _decode_ps_cmd(small)
        self.assertIn("$env:PYTHONUTF8='1'", small_dec)
        self.assertIn("'-X','utf8','-s','-c'", small_dec)
        self.assertIn("import base64; exec(compile(base64.b64decode(", small_dec)
        self.assertIn("'<bridge>'", small_dec)

        bridge_cmd = build_win_python_stdin_runner_command(_load_bridge_script(), script_name="<bridge>")
        # Must stay strictly under cmd.exe's 8,191-character command-line limit!
        self.assertLess(len(bridge_cmd), 8191)
        self.assertNotIn("$", bridge_cmd)
        self.assertNotIn("%", bridge_cmd)
        bridge_dec = _decode_ps_cmd(bridge_cmd)
        self.assertIn("$env:PYTHONUTF8='1'", bridge_dec)
        self.assertIn("'-X','utf8','-s','-c'", bridge_dec)
        self.assertIn("base64.b64decode(", bridge_dec)
        self.assertIn("zlib.decompress(", bridge_dec)
        self.assertIn("'<bridge>'", bridge_dec)
        # Verify the stripped+compressed+decompressed bridge script still compiles cleanly.
        m = re.search(r"base64\.b64decode\(''([A-Za-z0-9+/=]+)''\)", bridge_dec)
        self.assertIsNotNone(m)
        decompressed = zlib.decompress(base64.b64decode(m.group(1))).decode("utf-8")  # type: ignore[union-attr]
        compile(decompressed, "<bridge>", "exec")
        self.assertIn("SUPPORTED_ACTIONS", decompressed)
        self.assertIn("/api/crosstalk/send", decompressed)


class TestRemoteRunnerWindowsTarget(unittest.TestCase):
    """Verify RemoteRunner windows_target bypasses POSIX login_shell wrapper."""

    def test_build_command_and_run_windows_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            runner = RemoteRunner(socket_dir=Path(td))
            win_cmd = encode_powershell_command("Write-Output 'PONG'")
            argv_win = runner.build_command(
                "win11-gaming",
                win_cmd,
                login_shell=True,
                windows_target=True,
            )
            self.assertEqual(argv_win[-1], win_cmd)
            self.assertNotIn('sh -c \'case "${SHELL:-}"', " ".join(argv_win))

            argv_posix = runner.build_command(
                "linux-box",
                "echo ok",
                login_shell=True,
                windows_target=False,
            )
            self.assertIn('sh -c \'case "${SHELL:-}"', argv_posix[-1])

            with patch("harness.remote.runner.subprocess.run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess([], 0, "PONG\n", "")
                proc = runner.run("win11-gaming", win_cmd, login_shell=True, windows_target=True)
                self.assertEqual(proc.stdout, "PONG\n")
                self.assertEqual(mock_run.call_args[0][0][-1], win_cmd)


class TestStatusAndCapabilitiesWindows(unittest.TestCase):
    """Verify probe_node_status and preflight_node_transport on tagged and untagged Windows hosts."""

    def test_probe_tagged_windows_node_and_local_windows(self) -> None:
        node = _mk_win_node()
        runner = _RecordingRunner([subprocess.CompletedProcess([], 0, _WIN_PROBE_STDOUT, "")])
        res = probe_node_status(node, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(res["reachable"])
        self.assertEqual(res["os_name"], "windows")
        self.assertEqual(res["arch"], "x86_64")
        self.assertEqual(res["cpu_cores"], 16)
        self.assertEqual(res["ram_used_mb"], 12288)
        self.assertEqual(res["ram_total_mb"], 32768)
        self.assertEqual(res["active_ls_count"], 1)
        self.assertTrue(res["agy_cli_available"])
        self.assertEqual(res["agy_cli_version"], "1.2.3")
        self.assertTrue(res["agentapi_available"])
        self.assertTrue(res["agyis_cli_available"])
        self.assertEqual(res["supported_transports"], ["headless_stream", "visible"])
        self.assertEqual(len(res["git_repos"]), 2)
        self.assertEqual(res["git_repos"][0]["branch"], "missing")
        self.assertEqual(res["git_repos"][1]["dirty_count"], 2)
        outer, inner = _inflate_probe_cmd(str(runner.calls[0]["remote_cmd"]))
        self.assertIn("$RepoRoots=@('Z:\\','C:\\Dev\\agyis-harness')", inner)
        self.assertIn("GIT=", inner)
        self.assertLess(len(str(runner.calls[0]["remote_cmd"])), 8191)

        local_win = _mk_win_node(alias="local-win", ssh_host="localhost", is_local=True, hardware_tags=())
        seen_cmds: list[str] = []

        def _fake_local(cmd: str, _timeout: float) -> subprocess.CompletedProcess[str]:
            seen_cmds.append(cmd)
            return subprocess.CompletedProcess([], 0, _WIN_PROBE_STDOUT, "")

        with patch("harness.fleet.win_probes.sys.platform", "win32"):
            local_res = probe_node_status(local_win, local_runner=_fake_local)
        self.assertTrue(local_res["reachable"])
        self.assertTrue(_is_win_ps_cmd(seen_cmds[0]))

    def test_probe_untagged_windows_host_auto_fallback(self) -> None:
        untagged = _mk_posix_node(alias="mystery-win", ssh_host="mystery-win", hardware_tags=())
        runner = _RecordingRunner([
            subprocess.CompletedProcess([], 1, "", "At line:1 char:15 The '<' operator is reserved for future use."),
            subprocess.CompletedProcess([], 0, _WIN_PROBE_STDOUT, ""),
        ])
        res = probe_node_status(untagged, runner=runner)  # type: ignore[arg-type]
        self.assertTrue(res["reachable"])
        self.assertEqual(res["os_name"], "windows")
        self.assertEqual(len(runner.calls), 2)
        self.assertTrue(str(runner.calls[0]["remote_cmd"]).startswith("set +e;"))
        self.assertTrue(_is_win_ps_cmd(str(runner.calls[1]["remote_cmd"])))

        posix_err_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 255, "", "Permission denied (publickey)."),
        ])
        res_fail = probe_node_status(untagged, runner=posix_err_runner)  # type: ignore[arg-type]
        self.assertFalse(res_fail["reachable"])
        self.assertEqual(len(posix_err_runner.calls), 1)

    def test_capabilities_preflight_windows(self) -> None:
        win_node = _mk_win_node()
        runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, "AGY_CLI=missing\nAGENTAPI=available\nLS_COUNT=1\n", "")
        ])
        pf = preflight_node_transport(win_node, "headless_stream", snapshot={}, runner=runner, allow_live_probe=True)  # type: ignore[arg-type]
        self.assertFalse(pf["ok"])
        self.assertEqual(pf["code"], "MISSING_AGY_CLI")
        self.assertTrue(pf["suggest_visible"])
        self.assertTrue(str(runner.calls[0]["remote_cmd"]).startswith(ENCODED_PS_PREFIX))

        untagged = _mk_posix_node(hardware_tags=())
        retry_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 1, "", "The term 'set' is not recognized"),
            subprocess.CompletedProcess([], 0, "AGY_CLI=1.2.3\nAGENTAPI=available\nLS_COUNT=1\n", ""),
        ])
        pf_retry = preflight_node_transport(untagged, "headless_stream", snapshot={}, runner=retry_runner, allow_live_probe=True)  # type: ignore[arg-type]
        self.assertTrue(pf_retry["ok"])
        self.assertEqual(len(retry_runner.calls), 2)
        self.assertTrue(str(retry_runner.calls[1]["remote_cmd"]).startswith(ENCODED_PS_PREFIX))

        local_win = _mk_win_node(is_local=True, hardware_tags=())
        local_cmds: list[str] = []
        with patch("harness.fleet.win_probes.sys.platform", "win32"):
            pf_local = preflight_node_transport(
                local_win,
                "headless_stream",
                snapshot={},
                local_runner=lambda c, _t: (local_cmds.append(c), subprocess.CompletedProcess([], 0, "AGY_CLI=1.2.3\n", ""))[1],
                allow_live_probe=True,
            )
        self.assertTrue(pf_local["ok"])
        self.assertTrue(local_cmds[0].startswith(ENCODED_PS_PREFIX))


class TestOpsAndOnboardingWindows(unittest.TestCase):
    """Verify keepawake, recover Stages 1-4, tag derivation, repo discovery, and next steps."""

    def test_keepawake_and_recover_windows(self) -> None:
        win_node = _mk_win_node()
        manifest = FleetManifest(schema_version="fleet.v1", anchor="local", nodes=[win_node], virtual_targets=[])

        ka_runner = _RecordingRunner([subprocess.CompletedProcess([], 0, "4824\n", "")])
        ka = keepawake_node("win11-gaming", minutes=45, manifest=manifest, runner=ka_runner)  # type: ignore[arg-type]
        self.assertTrue(ka["ok"])
        self.assertEqual(ka["pid"], 4824)
        ka_decoded = _decode_ps_cmd(str(ka_runner.calls[0]["remote_cmd"]))
        self.assertIn("Start-Process", ka_decoded)
        inner_b64 = re.search(r"'-EncodedCommand','([A-Za-z0-9+/=]+)'", ka_decoded)
        self.assertIsNotNone(inner_b64)
        inner_decoded = base64.b64decode(inner_b64.group(1)).decode("utf-16le")  # type: ignore[union-attr]
        self.assertIn("SetThreadExecutionState", inner_decoded)
        self.assertIn("2700", inner_decoded)

        rec_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, "PONG\n", ""),
            subprocess.CompletedProcess([], 0, "UP=12h4m\nMEM=12288/32768\nDISK=42%\n", ""),
            subprocess.CompletedProcess([], 0, "REPO=C:\\Dev\\agyis-harness|3|yes|2\n", ""),
            subprocess.CompletedProcess([], 0, "DAEMON=active\nLS=1\n", ""),
        ])
        rec = recover_node("win11-gaming", manifest=manifest, runner=rec_runner)  # type: ignore[arg-type]
        self.assertTrue(rec["ok"])
        self.assertFalse(rec["healthy"])
        self.assertEqual(len(rec_runner.calls), 4)
        for call in rec_runner.calls:
            self.assertTrue(str(call["remote_cmd"]).startswith(ENCODED_PS_PREFIX))
        self.assertEqual(rec["dirty_repos"], [{
            "path": "C:\\Dev\\agyis-harness",
            "dirty_count": 3,
            "stale_index_lock": True,
            "worktree_count": 2,
        }])
        self.assertTrue(rec["stages"][3]["ok"])

        ka_direct = _decode_ps_cmd(build_win_keepawake_command(10))
        self.assertIn("Write-Output $p.Id", ka_direct)

    def test_onboarding_tags_repo_discovery_and_next_steps(self) -> None:
        tags = derive_hardware_tags({
            "os_name": "windows",
            "arch": "amd64",
            "cpu_cores": 16,
            "ram_total_mb": 32768,
            "gpu": "NVIDIA GeForce RTX 4090",
        })
        self.assertIn("windows", tags)
        self.assertIn("x86_64", tags)
        self.assertIn("cuda", tags)

        win_node = _mk_win_node()
        runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, "C:\\Dev\\agyis-harness\nC:\\Users\\kuasha\\Projects\\demo\n", "")
        ])
        repos = discover_remote_repos(win_node, runner=runner, max_repos=5)  # type: ignore[arg-type]
        self.assertEqual(repos, ["C:\\Dev\\agyis-harness", "C:\\Users\\kuasha\\Projects\\demo"])
        disc_decoded = _decode_ps_cmd(str(runner.calls[0]["remote_cmd"]))
        self.assertIn("C:\\Dev", disc_decoded)
        self.assertIn("Projects", disc_decoded)
        self.assertTrue(build_win_repo_discovery_command(3).startswith(ENCODED_PS_PREFIX))

        steps, bootstrap = _build_next_steps(
            "win11-gaming",
            {
                "reachable": True,
                "ssh_host": "win11-gaming",
                "os_name": "windows",
                "agyis_cli_available": False,
                "agy_cli_available": True,
                "active_ls_count": 1,
            },
        )
        self.assertTrue(any("install.ps1" in s for s in steps))
        self.assertIsNotNone(bootstrap)
        self.assertIn("https://kuasha420.github.io/agyis-harness/install.ps1", str(bootstrap))
        self.assertIn("Invoke-WebRequest -UseBasicParsing", str(bootstrap))
        self.assertIn("-ExecutionPolicy Bypass -File", str(bootstrap))
        self.assertNotIn("iex", str(bootstrap).lower())
        self.assertNotIn("invoke-expression", str(bootstrap).lower())
        self.assertNotIn("raw.githubusercontent.com", str(bootstrap).lower())

        # Untagged Windows candidate probed during onboarding runs Windows repo discovery (not POSIX find/awk).
        untagged_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 1, "", "The system cannot find the path specified."),
            subprocess.CompletedProcess([], 0, _WIN_PROBE_STDOUT, ""),
            subprocess.CompletedProcess([], 0, "C:\\Dev\\agyis-harness\n", ""),
        ])
        onb_res = probe_onboarding_candidate(
            {"alias": "new-win", "ssh_host": "new-win"},
            runner=untagged_runner,  # type: ignore[arg-type]
            discover_repos=True,
        )
        self.assertTrue(onb_res["reachable"])
        self.assertIn("windows", onb_res["recommended_tags"])
        self.assertEqual(onb_res["discovered_repos"], ["C:\\Dev\\agyis-harness"])
        self.assertEqual(len(untagged_runner.calls), 3)
        disc_cmd = str(untagged_runner.calls[2]["remote_cmd"])
        self.assertTrue(_is_win_ps_cmd(disc_cmd))
        self.assertIn("C:\\Dev", _decode_ps_cmd(disc_cmd))


class TestSyncGitWindows(unittest.TestCase):
    """Verify Windows path handling, SSH URLs, sync, provision, and cleanup."""

    def test_windows_path_and_url_helpers(self) -> None:
        self.assertEqual(_repo_basename("C:\\Dev\\agyis-harness"), "agyis-harness")
        self.assertEqual(_repo_basename("C:\\Dev\\agyis-harness\\"), "agyis-harness")
        self.assertEqual(_repo_basename("Z:\\"), "")
        self.assertEqual(_repo_basename("Z:/"), "")
        self.assertEqual(_repo_basename("~/Dev/agyis-harness"), "agyis-harness")

        self.assertEqual(_derive_sibling_repo_path("Z:\\", "agyis-harness"), "Z:\\agyis-harness")
        self.assertEqual(_derive_sibling_repo_path("C:\\Dev\\other", "agyis-harness"), "C:\\Dev\\agyis-harness")
        self.assertEqual(_derive_sibling_repo_path("C:\\Dev", "agyis-harness"), "C:\\agyis-harness")
        self.assertEqual(_derive_sibling_repo_path("C:/Dev/other", "agyis-harness"), "C:/Dev/agyis-harness")
        self.assertEqual(_derive_sibling_repo_path("~/Dev/other", "agyis-harness"), "~/Dev/agyis-harness")

        wt_rel, slug_rel = _resolve_worktree_target("C:\\Dev\\agyis-harness", "feat-win")
        self.assertEqual((wt_rel, slug_rel), ("C:\\Dev\\agyis-harness\\.worktrees\\feat-win", "feat-win"))
        wt_drv, slug_drv = _resolve_worktree_target("Z:\\", "win task")
        self.assertEqual((wt_drv, slug_drv), ("Z:\\.worktrees\\win-task", "win-task"))
        wt_exp, slug_exp = _resolve_worktree_target("C:\\Dev\\repo", "D:\\wt\\custom")
        self.assertEqual((wt_exp, slug_exp), ("D:\\wt\\custom", "custom"))

        node = _mk_win_node(ssh_port=None)
        self.assertEqual(_build_ssh_repo_url(node, "C:\\Dev\\repo"), "ssh://win11-gaming/C:/Dev/repo")
        node_port = _mk_win_node(ssh_port=2222)
        self.assertEqual(_build_ssh_repo_url(node_port, "C:\\Dev\\repo"), "ssh://win11-gaming:2222/C:/Dev/repo")

    def test_sync_provision_and_cleanup_windows_worktree(self) -> None:
        win_node = _mk_win_node()
        manifest = FleetManifest(schema_version="fleet.v1", anchor="local", nodes=[win_node], virtual_targets=[])

        sync_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 0, "Preparing worktree\n", ""),
        ])
        sync_res = sync_node_git(
            "win11-gaming",
            manifest=manifest,
            repo_root="C:\\Dev\\agyis-harness",
            worktree="win-wt",
            runner=sync_runner,  # type: ignore[arg-type]
        )
        self.assertTrue(sync_res["ok"])
        self.assertEqual(sync_res["worktree_path"], "C:\\Dev\\agyis-harness\\.worktrees\\win-wt")
        self.assertEqual(len(sync_runner.calls), 3)
        for call in sync_runner.calls:
            self.assertTrue(str(call["remote_cmd"]).startswith(ENCODED_PS_PREFIX))

        with tempfile.TemporaryDirectory() as td:
            anchor = Path(td) / "agyis-harness"
            anchor.mkdir()
            prov_ssh = _RecordingRunner([
                subprocess.CompletedProcess([], 0, "Preparing worktree\n", ""),
            ])
            local_git_cmds: list[str] = []
            prov_res = provision_remote_worktree(
                win_node,
                anchor,
                "flt1",
                "w1",
                remote_repo="C:\\Dev\\agyis-harness",
                ssh_runner=prov_ssh,  # type: ignore[arg-type]
                local_runner=lambda c, _t: (local_git_cmds.append(c), subprocess.CompletedProcess([], 0, "", ""))[1],
            )
            self.assertTrue(prov_res["ok"])
            self.assertEqual(prov_res["push_url"], "ssh://win11-gaming/C:/Dev/agyis-harness")
            self.assertEqual(prov_res["worktree_path"], "C:\\Dev\\agyis-harness\\.worktrees\\fleet-flt1-w1")
            self.assertTrue(any("ssh://win11-gaming/C:/Dev/agyis-harness" in c for c in local_git_cmds))
            prov_decoded = _decode_ps_cmd(str(prov_ssh.calls[0]["remote_cmd"]))
            self.assertIn("info/exclude", prov_decoded)
            self.assertIn("worktree add", prov_decoded)

            clean_ssh = _RecordingRunner([
                subprocess.CompletedProcess([], 0, "BASE_REF_PRUNED\n", ""),
            ])
            clean_res = cleanup_remote_worktree(
                win_node,
                anchor,
                "flt1",
                "w1",
                remote_repo="C:\\Dev\\agyis-harness",
                ssh_runner=clean_ssh,  # type: ignore[arg-type]
            )
            self.assertTrue(clean_res["ok"])
            self.assertTrue(clean_res["base_ref_pruned"])
            clean_decoded = _decode_ps_cmd(str(clean_ssh.calls[0]["remote_cmd"]))
            self.assertIn("worktree remove --force", clean_decoded)
            self.assertIn("$wrc=$LASTEXITCODE", clean_decoded)
            self.assertIn("$wrc -eq 0 -and -not $wlNorm.Contains($mk)", clean_decoded)
            self.assertIn("BASE_REF_PRUNED", clean_decoded)

            # Tilde expansion + trailing backslash normalization on non-drive paths
            tilde_res = sync_node_git(
                "win11-gaming",
                manifest=manifest,
                repo_root="~/Dev/agyis-harness/",
                runner=_RecordingRunner([
                    subprocess.CompletedProcess([], 0, "", ""),
                    subprocess.CompletedProcess([], 0, "", ""),
                    subprocess.CompletedProcess([], 0, "", ""),
                ]),  # type: ignore[arg-type]
            )
            self.assertTrue(tilde_res["ok"])
            from harness.fleet.win_git_probes import build_win_git_status_command
            tilde_dec = _decode_ps_cmd(build_win_git_status_command("~/Dev/agyis-harness/"))
            self.assertIn("$env:USERPROFILE", tilde_dec)
            self.assertIn("replace '[\\\\/]+$',''", tilde_dec)


class TestSteerDispatchAndBoardDriverWindows(unittest.TestCase):
    """Verify remote_steer, dispatch, and board_driver Windows SSH paths."""

    def test_remote_steer_windows_bridge_skips_posix_path_export(self) -> None:
        win_node = _mk_win_node()
        manifest = FleetManifest(schema_version="fleet.v1", anchor="local", nodes=[win_node], virtual_targets=[])
        payload = {"ok": True, "count": 1, "threads": [{"id": "cid-1", "title": "Win Thread"}]}
        runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, json.dumps(payload) + "\n", "")
        ])
        rc, parsed = _invoke_bridge(win_node, {"action": "threads", "payload": {}}, runner=runner)  # type: ignore[arg-type]
        self.assertEqual(rc, 0)
        self.assertTrue(parsed["ok"])
        sent_cmd = str(runner.calls[0]["remote_cmd"])
        self.assertTrue(_is_win_ps_cmd(sent_cmd))
        self.assertLess(len(sent_cmd), 8191)
        self.assertNotIn("$", sent_cmd)
        self.assertNotIn("export PATH=", sent_cmd)
        self.assertFalse(runner.calls[0]["login_shell"])
        self.assertEqual(json.loads(str(runner.calls[0]["input"]))["action"], "threads")

        runner2 = _RecordingRunner([
            subprocess.CompletedProcess([], 0, json.dumps(payload) + "\n", "")
        ])
        listed = list_remote_threads("win11-gaming", manifest=manifest, runner=runner2)  # type: ignore[arg-type]
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 1)

    def test_dispatch_windows_commands_and_runner_flags(self) -> None:
        win_node = _mk_win_node()
        manifest = FleetManifest(schema_version="fleet.v1", anchor="local", nodes=[win_node], virtual_targets=[])

        vis_cmd = _build_visible_dispatch_cmd(win_node)
        self.assertTrue(_is_win_ps_cmd(vis_cmd))
        self.assertLess(len(vis_cmd), 8191)
        self.assertNotIn("$", vis_cmd)

        hl_cmd = _build_headless_dispatch_cmd(
            model="gemini-2.5-pro",
            effort="high",
            json_schema="{}",
            repo_root="C:\\Dev\\agyis-harness",
            node=win_node,
        )
        hl_dec = _decode_ps_cmd(hl_cmd)
        self.assertIn("$env:PYTHONUTF8='1'", hl_dec)
        self.assertIn("WORKSPACE_NOT_FOUND", hl_dec)
        self.assertIn("Set-Location -LiteralPath $ws -ErrorAction Stop", hl_dec)
        self.assertIn("'--model'", hl_dec)
        self.assertIn("'--effort'", hl_dec)
        self.assertIn("'stream-json'", hl_dec)

        bridge_dec = _decode_ps_cmd(build_win_python_stdin_runner_command(_load_bridge_script()))
        self.assertIn("gcm $c -All -CommandType Application", bridge_dec)
        self.assertIn("windowsapps", bridge_dec)
        self.assertIn("uv\\python", bridge_dec)

        rec_runner = _RecordingRunner([
            subprocess.CompletedProcess([], 0, json.dumps({"conversation_id": "win-cid-9"}) + "\n", "")
        ])
        proc = _run_node_command(
            win_node,
            hl_cmd,
            input_text="run tests",
            runner=rec_runner,  # type: ignore[arg-type]
            login_shell=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(rec_runner.calls[0]["windows_target"])
        self.assertFalse(rec_runner.calls[0]["login_shell"])
        self.assertNotIn("export PATH=", str(rec_runner.calls[0]["remote_cmd"]))

        with tempfile.TemporaryDirectory() as td:
            db = FleetJobsDB(Path(td) / "jobs.db")
            disp_runner = _RecordingRunner([
                subprocess.CompletedProcess([], 0, json.dumps({"conversation_id": "win-cid-10"}) + "\n", "")
            ])
            res = dispatch_task(
                "win11-gaming",
                prompt="verify build",
                mode="headless",
                repo_root="C:\\Dev\\agyis-harness",
                force=True,
                manifest=manifest,
                db=db,
                runner=disp_runner,  # type: ignore[arg-type]
                usage_runner=lambda _c, _t: subprocess.CompletedProcess([], 1, "", ""),
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["remote_conversation_id"], "win-cid-10")
            self.assertTrue(disp_runner.calls[0]["windows_target"])
            self.assertTrue(str(disp_runner.calls[0]["remote_cmd"]).startswith(ENCODED_PS_PREFIX))

    def test_board_driver_build_stream_ssh_command_windows(self) -> None:
        win_node = _mk_win_node(ssh_port=2222)
        with tempfile.TemporaryDirectory() as td:
            runner = RemoteRunner(socket_dir=Path(td))
            argv_tun = build_stream_ssh_command(
                win_node,
                anchor_port=40912,
                workspace_path="C:\\Dev\\agyis-harness",
                model="gemini-2.5-pro",
                runner=runner,
                use_stdin_bootstrap=True,
            )
            self.assertIn("-R", argv_tun)
            self.assertIn("2222", argv_tun)
            self.assertNotIn("bash -l -c", " ".join(argv_tun))
            self.assertTrue(_is_win_ps_cmd(argv_tun[-1]))
            self.assertLess(len(argv_tun[-1]), 8191)
            self.assertNotIn("$", argv_tun[-1])
            tun_dec = _decode_ps_cmd(argv_tun[-1])
            self.assertIn("$env:PYTHONUTF8='1'", tun_dec)
            self.assertIn("'-X','utf8','-s','-c'", tun_dec)
            self.assertIn("WORKSPACE_NOT_FOUND", tun_dec)
            self.assertIn("Set-Location -LiteralPath $ws -ErrorAction Stop", tun_dec)
            self.assertIn("'<bootstrap>'", tun_dec)
            self.assertIn("'--input-format'", tun_dec)

            argv_notun = build_stream_ssh_command(
                win_node,
                anchor_port=0,
                workspace_path="C:\\Dev\\agyis-harness",
                runner=runner,
                use_stdin_bootstrap=False,
            )
            self.assertNotIn('sh -c \'case "${SHELL:-}"', " ".join(argv_notun))
            notun_dec = _decode_ps_cmd(argv_notun[-1])
            self.assertIn("AGY_NOT_FOUND", notun_dec)
            self.assertIn("'stream-json'", notun_dec)

    def test_windows_soak_probe_timeouts_and_auth_diagnostics(self) -> None:
        import inspect
        import threading
        from types import SimpleNamespace

        # 1. Onboarding probe defaults >= 10s while preserving explicit caller timeout overrides.
        self.assertEqual(inspect.signature(probe_onboarding_candidate).parameters["timeout"].default, 10.0)
        self.assertEqual(inspect.signature(probe_candidates_parallel).parameters["timeout"].default, 10.0)

        seen_probe_timeouts: list[float] = []

        def _fake_probe(_node: object, **_kw: object) -> dict[str, object]:
            seen_probe_timeouts.append(float(_kw["timeout"]))  # type: ignore[arg-type]
            return {"reachable": False, "error": "timeout"}

        with patch("harness.fleet.node_onboarding.probe_node_status", side_effect=_fake_probe):
            probe_onboarding_candidate({"alias": "w1", "ssh_host": "w1"})
            probe_onboarding_candidate({"alias": "w1", "ssh_host": "w1"}, timeout=3.5)
            probe_candidates_parallel([{"alias": "w1", "ssh_host": "w1"}])
            probe_candidates_parallel([{"alias": "w1", "ssh_host": "w1"}], timeout=4.25)
        self.assertEqual(seen_probe_timeouts, [10.0, 3.5, 10.0, 4.25])

        # 2. Background snapshot refreshes (board_server.py & node_onboarding.py) use 12.0s timeout.
        seen_collect_timeouts: list[float] = []

        def _fake_collect(**kw: object) -> dict[str, object]:
            seen_collect_timeouts.append(float(kw["timeout"]))  # type: ignore[arg-type]
            return {}

        with patch("harness.fleet.status.collect_fleet_status", side_effect=_fake_collect):
            srv = SimpleNamespace(
                _stopped=False,
                _nodes_refresh_fn=None,
                _nodes_file_explicit=False,
                nodes_file=Path("/tmp/nodes.json"),
                _initial_nodes_file=Path("/tmp/nodes.json"),
                board_db=SimpleNamespace(resolve_active_fleet_id=lambda _x: ""),
                publish_tick=lambda *_a, **_kw: None,
                _nodes_refresh_lock=threading.Lock(),
                _nodes_refresh_inflight=True,
            )
            _run_bg_nodes_refresh(srv)  # type: ignore[arg-type]
            self.assertFalse(srv._nodes_refresh_inflight)

        with patch("harness.fleet.node_onboarding.collect_fleet_status", side_effect=_fake_collect):
            _refresh_snapshot_safe(Path("/tmp/manifest.json"))
        self.assertEqual(seen_collect_timeouts, [12.0, 12.0])

        # 3. Windows OpenSSH Credential Manager auth diagnostic enrichment (pure + DB round-trip).
        raw_auth = "authentication failed or timed out"
        self.assertEqual(enrich_windows_auth_error(raw_auth, is_windows=False), raw_auth)
        win_enriched = enrich_windows_auth_error(raw_auth, is_windows=True)
        self.assertIn(WIN_OPENSSH_AUTH_HINT, win_enriched)
        self.assertEqual(enrich_windows_auth_error(win_enriched, is_windows=True), win_enriched)
        logon_enriched = enrich_windows_auth_error(
            raw_auth, is_windows=False, stderr_tail=["Error: A specified logon session does not exist."]
        )
        self.assertIn(WIN_OPENSSH_AUTH_HINT, logon_enriched)
        self.assertEqual(enrich_windows_auth_error("rate limit exceeded", is_windows=True), "rate limit exceeded")

        with tempfile.TemporaryDirectory() as td:
            bdb = FleetBoardDB(Path(td) / "board.db")
            bdb.create_fleet("verify win auth hint", fleet_id="flt-win-auth")
            bdb.upsert_member("flt-win-auth", "w-win", node_alias="win11", role="worker")
            bdb.upsert_member("flt-win-auth", "w-linux", node_alias="linux1", role="worker")
            handle = WorkerHandle(
                fleet_id="flt-win-auth", worker_name="w-win", node_alias="win11", is_windows=True
            )
            res = apply_stream_event(
                bdb, "flt-win-auth", "w-win",
                json.dumps({"event": "error", "error": raw_auth}),
                handle=handle,
            )
            self.assertIsNotNone(res)
            self.assertIn(WIN_OPENSSH_AUTH_HINT, handle.last_error)
            member = res["member"]  # type: ignore[index]
            self.assertIn(WIN_OPENSSH_AUTH_HINT, member["activity"])
            self.assertIn(WIN_OPENSSH_AUTH_HINT, member["metadata"]["last_error"])

            linux_handle = WorkerHandle(
                fleet_id="flt-win-auth", worker_name="w-linux", node_alias="linux1", is_windows=False
            )
            res_linux = apply_stream_event(
                bdb, "flt-win-auth", "w-linux",
                json.dumps({"event": "error", "error": raw_auth}),
                handle=linux_handle,
            )
            self.assertEqual(linux_handle.last_error, raw_auth)
            self.assertNotIn(WIN_OPENSSH_AUTH_HINT, res_linux["member"]["activity"])  # type: ignore[index]


if __name__ == "__main__":
    unittest.main()
