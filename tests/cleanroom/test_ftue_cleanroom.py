#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Tier 1 Fast Hermetic Clean-Room FTUE Subprocess Suite.

Builds a real wheel once into a temporary directory, installs it offline into an
isolated virtualenv (zero network), and drives the entire first-time user
experience as real subprocesses under a scrubbed environment (no PYTHONPATH,
no repo .venv, no AGYIS_* overrides, unrelated cwd).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Any, Dict, List, Optional
import unittest
import urllib.error
import urllib.request
import zipfile

import pytest

from harness.delivery.constants import REPO_ROOT

pytestmark = pytest.mark.cleanroom
from harness.delivery.copy_install import build_frozen_wheel
from harness.fleet.status import build_node_probe_command


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _read_pyproject_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _install_wheel_offline(wheel_path: Path, venv_dir: Path) -> tuple[Path, Path]:
    """Create an isolated venv and unpack the wheel + console entrypoint strictly offline."""
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(venv_dir)],
        check=True,
        capture_output=True,
        text=True,
    )
    venv_bin = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    if os.name == "nt":
        venv_python = venv_bin / "python.exe"
    else:
        venv_python = venv_bin / "python3"
        if not venv_python.exists():
            venv_python = venv_bin / "python"

    purelib_out = subprocess.check_output(
        [str(venv_python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        text=True,
    ).strip()
    site_packages = Path(purelib_out)
    site_packages.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(wheel_path, "r") as zf:
        zf.extractall(site_packages)

    agyis_entry = venv_bin / "agyis"
    agyis_entry.write_text(
        f"#!{venv_python}\n"
        "import sys\n"
        "from harness.cli import main\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    if os.name != "nt":
        os.chmod(agyis_entry, 0o755)
    return venv_python, agyis_entry


def _build_minimal_sys_bin() -> str:
    """Return minimal system PATH without repo .venv or user shims."""
    candidates: List[str] = []
    if os.name == "nt":
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        candidates.extend([str(Path(sys_root) / "System32"), sys_root])
    else:
        candidates.extend(["/usr/local/bin", "/usr/bin", "/bin"])
    for tool in ("sh", "git"):
        found = shutil.which(tool)
        if found:
            parent = str(Path(found).parent)
            if parent not in candidates:
                candidates.append(parent)
    return os.pathsep.join(d for d in candidates if Path(d).is_dir())


class TestFTUECleanRoom(unittest.TestCase):
    """End-to-end clean-room FTUE suite against a real wheel installed in an isolated venv."""

    maxDiff = None

    _tmp: tempfile.TemporaryDirectory[str]
    _wheel_dir: Path
    _wheel_path: Path
    _venv_dir: Path
    _venv_python: Path
    _venv_agyis: Path
    _fresh_home: Path
    _unrelated_cwd: Path
    _clean_env: Dict[str, str]
    _installed_agyis: Path
    _plugin_dir: Path
    _expected_version: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp = tempfile.TemporaryDirectory(prefix="agyis-ftue-cleanroom-")
        root = Path(cls._tmp.name).resolve()
        cls._wheel_dir = root / "wheels"
        cls._wheel_dir.mkdir(parents=True, exist_ok=True)
        cls._wheel_path = build_frozen_wheel(REPO_ROOT, cls._wheel_dir)

        cls._venv_dir = root / "venv"
        cls._venv_python, cls._venv_agyis = _install_wheel_offline(cls._wheel_path, cls._venv_dir)

        cls._fresh_home = root / "fresh_home"
        cls._fresh_home.mkdir(parents=True, exist_ok=True)
        cls._unrelated_cwd = root / "unrelated_cwd"
        cls._unrelated_cwd.mkdir(parents=True, exist_ok=True)

        minimal_sys_bin = _build_minimal_sys_bin()
        local_bin = cls._fresh_home / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        # Mirror a post-install.sh host: expose uv if installed on the runner and a hermetic
        # CPython >=3.12 toolchain via UV_PYTHON_INSTALL_DIR without adding repo .venv or node/pnpm/gh.
        uv_bin = shutil.which("uv")
        if uv_bin:
            uv_name = "uv.exe" if os.name == "nt" else "uv"
            uv_link = local_bin / uv_name
            if not uv_link.exists() and not uv_link.is_symlink():
                try:
                    uv_link.symlink_to(Path(uv_bin).resolve())
                except OSError:
                    shutil.copy2(Path(uv_bin).resolve(), uv_link)
        uv_py_dir = root / "uv_python"
        if sys.version_info >= (3, 12):
            ver_tag = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            py_bin_dir = uv_py_dir / f"cpython-{ver_tag}-cleanroom" / ("Scripts" if os.name == "nt" else "bin")
            py_bin_dir.mkdir(parents=True, exist_ok=True)
            py_name = "python.exe" if os.name == "nt" else "python3"
            py_target = py_bin_dir / py_name
            try:
                py_target.symlink_to(Path(sys.executable).resolve())
            except OSError:
                shutil.copy2(Path(sys.executable).resolve(), py_target)
        cls._clean_env = {
            "HOME": str(cls._fresh_home),
            "USERPROFILE": str(cls._fresh_home),
            "PATH": f"{local_bin}{os.pathsep}{minimal_sys_bin}",
            "TERM": "dumb",
            "PYTHONIOENCODING": "utf-8",
            "UV_PYTHON_INSTALL_DIR": str(uv_py_dir),
        }
        if os.name == "nt":
            for win_var in ("SystemRoot", "COMSPEC", "TEMP", "TMP", "PATHEXT"):
                val = os.environ.get(win_var)
                if val:
                    cls._clean_env[win_var] = val
        cls._installed_agyis = cls._fresh_home / ".local" / "bin" / "agyis"
        cls._plugin_dir = cls._fresh_home / ".gemini" / "config" / "plugins" / "agyis-harness"
        cls._expected_version = _read_pyproject_version()

        # Pre-populate existing user configs before install so step 1 verifies preservation.
        legacy_dir = cls._fresh_home / ".gemini" / "antigravity"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "mcp_config.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "my-existing-mcp": {
                            "command": "node",
                            "args": ["my-server.js"],
                        }
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (legacy_dir / "hooks.json").write_text(
            json.dumps(
                {
                    "user-custom-hook": {
                        "PreToolUse": [
                            {
                                "matcher": ".*",
                                "hooks": [{"type": "command", "command": "true"}],
                            }
                        ]
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (legacy_dir / "AGENTS.md").write_text(
            "# My Existing User Rules\nAlways preserve this rule.\n",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        super().tearDownClass()

    def _run_clean(
        self,
        cmd: List[str],
        *,
        cwd: Optional[Path] = None,
        extra_env: Optional[Dict[str, str]] = None,
        input_text: Optional[str] = None,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(self._clean_env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            cmd,
            cwd=str(cwd or self._unrelated_cwd),
            env=env,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _launcher_cmd(self, launcher: Path, *args: str) -> List[str]:
        if os.name == "nt":
            return [str(self._venv_python), str(launcher), *args]
        return [str(launcher), *args]

    def _resolve_hook_python_env(self) -> Dict[str, str]:
        """Use system python3 if >=3.12, otherwise expose isolated venv python on PATH for hook/MCP tests."""
        py_cmd = "python" if os.name == "nt" else "python3"
        probe = self._run_clean(
            [py_cmd, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)"]
        )
        if probe.returncode == 0:
            return {}
        venv_bin = self._venv_dir / ("Scripts" if os.name == "nt" else "bin")
        return {
            "PATH": f"{venv_bin}{os.pathsep}{self._clean_env['PATH']}",
        }

    def test_01_install_preserves_preexisting_user_config(self) -> None:
        res = self._run_clean(
            self._launcher_cmd(self._venv_agyis, "install", "--global", "--all-surfaces", "--no-restart")
        )
        self.assertEqual(res.returncode, 0, f"install failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

        canon_dir = self._fresh_home / ".gemini" / "config"
        mcp_path = canon_dir / "mcp_config.json"
        self.assertTrue(mcp_path.is_file(), f"Missing canonical {mcp_path}")
        mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
        self.assertIn("my-existing-mcp", mcp_data.get("mcpServers", {}))

        # Credential hardening: mcp_config.json must be owner-only 0600 on POSIX.
        if os.name != "nt":
            mode = mcp_path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, f"Expected 0600 on {mcp_path}, got {oct(mode)}")

        hooks_path = canon_dir / "hooks.json"
        if hooks_path.is_file():
            hooks_data = json.loads(hooks_path.read_text(encoding="utf-8"))
            self.assertIn("user-custom-hook", hooks_data)

        # Verify custom user AGENTS.md content is preserved either in canonical or legacy path.
        agents_candidates = [canon_dir / "AGENTS.md", self._fresh_home / ".gemini" / "antigravity" / "AGENTS.md"]
        self.assertTrue(
            any(p.exists() and "Always preserve this rule." in p.read_text(encoding="utf-8") for p in agents_candidates),
            "Expected pre-existing AGENTS.md custom rule to be preserved",
        )

        # Pre-agyis backups must exist in legacy or canonical dir.
        backup_files = list(self._fresh_home.rglob("*.pre-agyis.*.bak"))
        self.assertTrue(backup_files, "Expected at least one .pre-agyis.*.bak backup file")

        # Legacy surface paths must be symlinked to canonical config where migrated.
        legacy_mcp = self._fresh_home / ".gemini" / "antigravity" / "mcp_config.json"
        self.assertTrue(legacy_mcp.is_symlink(), f"Expected legacy {legacy_mcp} to be symlinked")

        # Installed plugin dir and launcher must exist.
        self.assertTrue(self._plugin_dir.is_dir(), f"Missing plugin dir {self._plugin_dir}")
        self.assertTrue(self._installed_agyis.is_file(), f"Missing launcher {self._installed_agyis}")

    def test_02_wheel_flag_graceful_copy_fallback(self) -> None:
        res = self._run_clean(
            self._launcher_cmd(self._venv_agyis, "install", "--global", "--wheel", "--no-restart", "--json")
        )
        self.assertEqual(res.returncode, 0, f"--wheel fallback failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        self.assertNotIn("RuntimeError", res.stderr)
        data = json.loads(res.stdout)
        self.assertIn(str(data.get("mode", "")).upper(), ("COPY", "WHEEL"))

    def test_03_installed_launcher_shebang_commands(self) -> None:
        # --version
        ver = self._run_clean(self._launcher_cmd(self._installed_agyis, "--version"))
        self.assertEqual(ver.returncode, 0, f"--version failed: {ver.stderr}")
        self.assertIn(self._expected_version, ver.stdout)

        # doctor --json (missing optional tools must not cause exit 1)
        doc = self._run_clean(self._launcher_cmd(self._installed_agyis, "doctor", "--json"))
        self.assertIn(doc.returncode, (0, 1), f"unexpected doctor exit {doc.returncode}: {doc.stderr}")
        doc_json = json.loads(doc.stdout)
        self.assertIsInstance(doc_json, dict)
        self.assertIn("summary", doc_json)
        self.assertEqual(doc.returncode, 0, f"doctor exited {doc.returncode} on cleanroom host: {doc.stdout}")

        # status --json
        stat = self._run_clean(self._launcher_cmd(self._installed_agyis, "status", "--json"))
        self.assertEqual(stat.returncode, 0, f"status failed:\n{stat.stdout}\n{stat.stderr}")
        json.loads(stat.stdout)

        # sync --json (local-only mode without localhost:8000 connection error)
        syn = self._run_clean(self._launcher_cmd(self._installed_agyis, "sync", "--json"))
        self.assertEqual(syn.returncode, 0, f"sync failed:\n{syn.stdout}\n{syn.stderr}")
        self.assertNotIn("http://localhost:8000", syn.stderr)
        json.loads(syn.stdout)

    def test_04_fresh_git_repo_onboard(self) -> None:
        repo = Path(self._tmp.name) / "fresh_repo"
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "ftue@example.com"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "FTUE Tester"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "commit.gpgsign", "false"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "--allow-empty", "-m", "init"], check=True, capture_output=True)

        res = self._run_clean(self._launcher_cmd(self._installed_agyis, "onboard", str(repo), "--json"))
        self.assertEqual(res.returncode, 0, f"onboard failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        payload = json.loads(res.stdout)
        self.assertTrue(payload.get("success", True))

    def test_05_installed_hooks_execute_with_pythonsafepath(self) -> None:
        hooks_file = self._plugin_dir / "hooks.json"
        self.assertTrue(hooks_file.is_file(), f"Missing {hooks_file}")
        hooks_cfg = json.loads(hooks_file.read_text(encoding="utf-8"))

        sample_payloads: Dict[str, Dict[str, Any]] = {
            "PreToolUse": {"tool_name": "read_file", "tool_input": {"Path": "/tmp/example.txt"}},
            "PostToolUse": {"tool_name": "read_file", "tool_input": {"Path": "/tmp/example.txt"}, "tool_output": "ok"},
            "Stop": {"stop_hook_active": False, "conversation_id": "cleanroom-test"},
            "PreInvocation": {"conversation_id": "cleanroom-test", "step_index": 1},
            "PostInvocation": {"conversation_id": "cleanroom-test", "step_index": 1},
            "SessionStart": {"conversation_id": "cleanroom-test"},
        }
        hook_env = {
            **self._resolve_hook_python_env(),
            "PLUGIN_ROOT": str(self._plugin_dir),
            "PYTHONSAFEPATH": "1",
        }
        executed = 0
        for hook_group, events in hooks_cfg.items():
            if not isinstance(events, dict):
                continue
            for event_name, matchers in events.items():
                payload = json.dumps(sample_payloads.get(event_name, {"conversation_id": "cleanroom-test"}))
                for entry in matchers or []:
                    for handler in entry.get("hooks", []):
                        cmd = str(handler.get("command") or "")
                        if not cmd:
                            continue
                        res = self._run_clean(
                            ["sh", "-c", cmd],
                            cwd=self._plugin_dir,
                            extra_env=hook_env,
                            input_text=payload,
                            timeout=10.0,
                        )
                        self.assertEqual(
                            res.returncode,
                            0,
                            f"Hook {hook_group}/{event_name} failed (cmd={cmd}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
                        )
                        self.assertNotIn("ModuleNotFoundError", res.stderr)
                        if res.stdout.strip():
                            json.loads(res.stdout)
                        executed += 1
        self.assertGreater(executed, 0, "Expected at least one hook command to execute")

    def test_06_installed_mcp_stdio_jsonrpc_boot(self) -> None:
        mcp_file = self._plugin_dir / "mcp_config.json"
        self.assertTrue(mcp_file.is_file(), f"Missing {mcp_file}")
        mcp_cfg = json.loads(mcp_file.read_text(encoding="utf-8"))
        server_cfg = mcp_cfg["mcpServers"]["agyis"]

        def _expand(val: str) -> str:
            return val.replace("${PLUGIN_ROOT}", str(self._plugin_dir))

        cmd = [_expand(str(server_cfg["command"]))] + [_expand(str(a)) for a in server_cfg.get("args", [])]
        extra_env = dict(self._resolve_hook_python_env())
        for k, v in (server_cfg.get("env") or {}).items():
            extra_env[str(k)] = _expand(str(v))

        env = dict(self._clean_env)
        env.update(extra_env)

        proc = subprocess.Popen(
            cmd,
            cwd=str(self._plugin_dir),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "ftue-cleanroom", "version": "1.0.0"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            ]
            for msg in messages:
                proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()

            import queue
            import threading

            line_q: queue.Queue[str] = queue.Queue()

            def _drain_stdout() -> None:
                assert proc.stdout is not None
                for raw_ln in proc.stdout:
                    line_q.put(raw_ln)
                line_q.put("")

            reader = threading.Thread(target=_drain_stdout, daemon=True)
            reader.start()
            responses: Dict[int, Dict[str, Any]] = {}
            deadline = time.monotonic() + 10.0
            while len(responses) < 2 and time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                try:
                    line = line_q.get(timeout=remaining)
                except queue.Empty:
                    break
                if not line:
                    break
                parsed = json.loads(line)
                if isinstance(parsed, dict) and isinstance(parsed.get("id"), int):
                    responses[parsed["id"]] = parsed

            self.assertIn(1, responses, "Did not receive MCP initialize response")
            self.assertIn(2, responses, "Did not receive MCP tools/list response")
            tools = responses[2].get("result", {}).get("tools", [])
            tool_names = {t.get("name") for t in tools if isinstance(t, dict)}
            self.assertIn("open_trajectory_hud", tool_names)
            self.assertIn("get_watchtower_state", tool_names)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def test_07_installed_sidecar_fleet_board_health(self) -> None:
        launcher = self._plugin_dir / "sidecars" / "fleet_board" / "launcher.py"
        self.assertTrue(launcher.is_file(), f"Missing sidecar launcher {launcher}")
        port = _pick_free_port()

        env = dict(self._clean_env)
        env.update(self._resolve_hook_python_env())

        proc = subprocess.Popen(
            [str(self._venv_python), str(launcher), "--port", str(port), "--mode", "ephemeral"],
            cwd=str(self._unrelated_cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            url = f"http://127.0.0.1:{port}/health"
            deadline = time.monotonic() + 20.0
            last_err: Optional[Exception] = None
            status_code = 0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    stderr = proc.stderr.read() if proc.stderr else ""
                    self.fail(f"Sidecar exited prematurely (rc={proc.returncode}): {stderr}")
                try:
                    with urllib.request.urlopen(url, timeout=1.0) as resp:
                        status_code = resp.status
                        break
                except (urllib.error.URLError, OSError) as exc:
                    last_err = exc
                    time.sleep(0.05)
            if status_code != 200:
                stderr_out = ""
                if proc.stderr is not None and not proc.stderr.closed:
                    try:
                        proc.terminate()
                        _, stderr_out = proc.communicate(timeout=3)
                    except (subprocess.TimeoutExpired, OSError, ValueError):
                        stderr_out = "<stderr unavailable>"
                self.fail(f"Sidecar /health did not return 200 (last_err={last_err}, stderr={stderr_out!r})")
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def test_08_node_probe_and_fleet_onboard_dry_run(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX sh node probe test runs on Linux/macOS")
        probe_cmd = build_node_probe_command()
        probe = self._run_clean(["sh", "-c", probe_cmd], timeout=10.0)
        self.assertEqual(probe.returncode, 0, f"node probe failed: {probe.stderr}")
        kv = {}
        for line in probe.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()
        for key in ("OS", "ARCH", "AGYIS_CLI"):
            self.assertIn(key, kv, f"Missing marker {key} in probe output:\n{probe.stdout}")
            self.assertTrue(kv[key], f"Empty marker {key} in probe output")

        fleet = self._run_clean(self._launcher_cmd(self._installed_agyis, "fleet", "onboard", "--dry-run", "--json"))
        self.assertEqual(fleet.returncode, 0, f"fleet onboard dry-run failed:\n{fleet.stdout}\n{fleet.stderr}")
        json.loads(fleet.stdout)

    def test_09_posix_install_sh_offline_checksum_gate(self) -> None:
        install_sh = REPO_ROOT / "install.sh"
        good_sums = self._wheel_dir / "SHA256SUMS.good.txt"
        bad_sums = self._wheel_dir / "SHA256SUMS.bad.txt"
        good_digest = _sha256_file(self._wheel_path)
        bad_digest = "0" * 64
        good_sums.write_text(f"{good_digest}  {self._wheel_path.name}\n", encoding="utf-8")
        bad_sums.write_text(f"{bad_digest}  {self._wheel_path.name}\n", encoding="utf-8")

        bad_res = self._run_clean(
            ["sh", install_sh.as_posix(), "--archive", self._wheel_path.as_posix(), "--checksums", bad_sums.as_posix(), "--yes", "--dry-run"]
        )
        self.assertNotEqual(bad_res.returncode, 0, "Expected tampered SHA256SUMS to be rejected")

        good_res = self._run_clean(
            ["sh", install_sh.as_posix(), "--archive", self._wheel_path.as_posix(), "--checksums", good_sums.as_posix(), "--yes", "--dry-run"]
        )
        self.assertEqual(good_res.returncode, 0, f"Valid checksum dry-run failed:\n{good_res.stdout}\n{good_res.stderr}")

    def test_10_clean_uninstall(self) -> None:
        res = self._run_clean(self._launcher_cmd(self._installed_agyis, "uninstall", "--json"))
        self.assertEqual(res.returncode, 0, f"uninstall failed:\n{res.stdout}\n{res.stderr}")
        self.assertFalse(self._plugin_dir.exists(), f"Plugin dir still exists: {self._plugin_dir}")
        self.assertFalse(self._installed_agyis.exists(), f"Launcher still exists: {self._installed_agyis}")

        cfg_path = self._fresh_home / ".gemini" / "config" / "config.json"
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertNotIn("agyis-harness", cfg.get("plugins", {}))


if __name__ == "__main__":
    unittest.main()
