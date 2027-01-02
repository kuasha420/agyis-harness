# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Windows compatibility across delivery, hooks, locking, and runtime probes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pytest
from harness.delivery.bin_launcher import _build_windows_cmd_shim, install_launchers, is_agyis_launcher_file
from tests.helpers.fixtures import symlink_or_skip

pytestmark = pytest.mark.unit
from harness.delivery.copy_install import _adapt_windows_installed_configs
from harness.delivery.surfaces import sync_surfaces_impl
from harness.runtime.hygiene_checks import _classify_hook_command, _get_hook_module_resolver
from harness.runtime.surface_checks import detect_antigravity_surface_binaries, find_agentapi_binary, find_agy_binary
from harness.runtime.tool_checks import detect_os_family
from harness.runtime.tool_checks_common import find_hermetic_uv_python
from harness.utils.file_lock import acquire_file_lock, is_lock_file_held, release_file_lock
from harness.utils.fs_links import (
    create_platform_link,
    is_link_or_junction,
    resolve_distributable_item,
    resolve_git_symlink_stub,
    same_link_target,
    unlink_link_or_junction,
)
from harness.utils.state import atomic_write_json


class TestWindowsCompat(unittest.TestCase):
    """Validates cross-platform and Windows-specific installation, locking, and runtime paths."""

    def test_file_lock_acquire_release_and_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "test.lock"
            lock_path.write_text("x", encoding="utf-8")
            with lock_path.open("r+b") as fh:
                acquire_file_lock(fh.fileno(), nonblocking=True)
                release_file_lock(fh.fileno())
            self.assertFalse(is_lock_file_held(lock_path))

    def test_atomic_write_json_succeeds_without_fchmod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.json"
            atomic_write_json(target, {"ok": True}, mode=0o600, trailing_newline=True)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})

    def test_resolve_git_symlink_stub_and_distributable_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "harness" / "skills" / "demo").mkdir(parents=True)
            (root / "harness" / "hooks").mkdir(parents=True)
            (root / "harness" / "hooks" / "hooks.json").write_text('{"a": {}}\n', encoding="utf-8")
            # Simulate Git checkout on Windows without symlinks: plain text stubs
            (root / "skills").write_text("harness/skills", encoding="utf-8")
            (root / "hooks.json").write_text("harness/hooks/hooks.json", encoding="utf-8")

            skills = resolve_distributable_item(root, "skills", ("harness", "skills"), expect_dir=True)
            self.assertEqual(skills, root / "harness" / "skills")
            hooks = resolve_distributable_item(root, "hooks.json", ("harness", "hooks", "hooks.json"), expect_dir=False)
            self.assertEqual(hooks, root / "harness" / "hooks" / "hooks.json")
            self.assertEqual(resolve_git_symlink_stub(root / "hooks.json", base_dir=root), root / "harness" / "hooks" / "hooks.json")

    def test_adapt_windows_installed_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agyis-harness"
            (target / "harness" / "hooks").mkdir(parents=True)
            (target / "sidecars" / "fleet_board").mkdir(parents=True)
            (target / "harness" / "hooks" / "runner.py").write_text("print('{}')\n", encoding="utf-8")
            (target / "hooks.json").write_text(
                json.dumps({
                    "agyis-pre": {
                        "PreToolUse": [{
                            "matcher": ".*",
                            "hooks": [{
                                "type": "command",
                                "command": 'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner pre-tool-use',
                                "timeout": 5,
                            }],
                        }],
                    }
                }),
                encoding="utf-8",
            )
            (target / "mcp_config.json").write_text(
                json.dumps({"mcpServers": {"agyis": {"command": "python3", "args": ["-m", "harness.cli", "gui", "--mcp"]}}}),
                encoding="utf-8",
            )
            (target / "sidecars" / "fleet_board" / "sidecar.json").write_text(
                json.dumps({"command": "python3", "args": ["launcher.py"]}),
                encoding="utf-8",
            )

            py_fake = r"C:\Users\dev\AppData\Roaming\uv\python\cpython-3.14\python.exe"
            _adapt_windows_installed_configs(target, python_exe=py_fake)

            hooks_data = json.loads((target / "hooks.json").read_text(encoding="utf-8"))
            cmd = hooks_data["agyis-pre"]["PreToolUse"][0]["hooks"][0]["command"]
            self.assertIn(py_fake, cmd)
            self.assertIn("runner.py", cmd)
            self.assertTrue(cmd.endswith("pre-tool-use"))
            self.assertNotIn("PYTHONPATH=", cmd)

            # Verify hygiene_checks classifies the Windows hook command cleanly
            hooks_map: dict[str, str] = {}
            scripts_map: dict[str, Path] = {}
            failures: list[str] = []
            _classify_hook_command(cmd, target / "hooks.json", _get_hook_module_resolver(), hooks_map, scripts_map, failures)
            self.assertEqual(failures, [])
            self.assertIn("pre-tool-use", hooks_map)

            mcp_data = json.loads((target / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertEqual(mcp_data["mcpServers"]["agyis"]["command"], py_fake)

            sc_data = json.loads((target / "sidecars" / "fleet_board" / "sidecar.json").read_text(encoding="utf-8"))
            self.assertEqual(sc_data["command"], py_fake)

            with self.subTest(case="real_hooks_json_nested_and_direct_entries"):
                real_target = Path(tmp) / "real-hooks-install"
                (real_target / "harness" / "hooks").mkdir(parents=True)
                (real_target / "harness" / "hooks" / "runner.py").write_text("print('{}')\n", encoding="utf-8")
                repo_hooks = Path(__file__).resolve().parents[2] / "harness" / "hooks" / "hooks.json"
                (real_target / "hooks.json").write_text(repo_hooks.read_text(encoding="utf-8"), encoding="utf-8")

                py_win = r"C:\Python314\python.exe"
                _adapt_windows_installed_configs(real_target, python_exe=py_win)

                raw_text = (real_target / "hooks.json").read_text(encoding="utf-8")
                self.assertNotIn("PYTHONPATH=", raw_text)
                self.assertNotIn("python3 -m harness.hooks.runner", raw_text)

                adapted = json.loads(raw_text)
                expected_commands = {
                    ("agyis-pre-tool-use", "PreToolUse"): (
                        adapted["agyis-pre-tool-use"]["PreToolUse"][0]["hooks"][0]["command"],
                        "pre-tool-use",
                    ),
                    ("agyis-post-tool-use", "PostToolUse"): (
                        adapted["agyis-post-tool-use"]["PostToolUse"][0]["hooks"][0]["command"],
                        "post-tool-use",
                    ),
                    ("agyis-stop-verification-fence", "Stop"): (
                        adapted["agyis-stop-verification-fence"]["Stop"][0]["command"],
                        "verification-fence",
                    ),
                    ("agyis-compaction-advisory", "PreInvocation"): (
                        adapted["agyis-compaction-advisory"]["PreInvocation"][0]["command"],
                        "pre-invocation",
                    ),
                    ("agyis-compaction-advisory", "SessionStart"): (
                        adapted["agyis-compaction-advisory"]["SessionStart"][0]["command"],
                        "pre-invocation",
                    ),
                    ("agyis-post-invocation", "PostInvocation"): (
                        adapted["agyis-post-invocation"]["PostInvocation"][0]["command"],
                        "post-invocation",
                    ),
                }
                for key, (rewritten, stage) in expected_commands.items():
                    self.assertTrue(rewritten.startswith(f'"{py_win}"'), f"{key}: {rewritten!r}")
                    self.assertTrue(rewritten.endswith(f" {stage}"), f"{key}: {rewritten!r}")

    def test_windows_cmd_shim_and_launcher_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            cmd_path = bin_dir / "agyis.cmd"
            bin_dir.mkdir(parents=True)
            shim = _build_windows_cmd_shim(r"C:\Python314\python.exe")
            cmd_path.write_text(shim, encoding="utf-8")
            self.assertTrue(is_agyis_launcher_file(cmd_path))
            self.assertIn("%~dp0agyis", shim)

            if sys.platform == "win32":
                src = root / "src"
                src.mkdir()
                tgt = root / "plugin"
                tgt.mkdir()
                install_launchers(bin_dir, [], src, tgt)
                self.assertTrue((bin_dir / "agyis").is_file())
                self.assertTrue((bin_dir / "agyis.cmd").is_file())

    def test_platform_link_and_surface_sync_without_privileges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            surf = root / "antigravity"
            results = sync_surfaces_impl([surf], cfg, dry_run=False)
            self.assertTrue(all(r["status"] in ("linked", "already_linked") for r in results))
            # Second run must report already_linked cleanly
            results2 = sync_surfaces_impl([surf], cfg, dry_run=False)
            self.assertTrue(all(r["status"] == "already_linked" for r in results2))

            # Verify safe unlink of dir link/junction preserves canonical target
            canon_dir = cfg / "skills"
            sentinel = canon_dir / "keep.txt"
            sentinel.write_text("alive", encoding="utf-8")
            surf_skills = surf / "skills"
            self.assertTrue(same_link_target(surf_skills, canon_dir))
            if is_link_or_junction(surf_skills):
                unlink_link_or_junction(surf_skills)
            self.assertTrue(sentinel.is_file())

    def test_find_hermetic_uv_python_windows_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uv_py_dir = root / "uv" / "python"
            py_exe = uv_py_dir / "cpython-3.14.11-windows-x86_64-none" / "python.exe"
            py_exe.parent.mkdir(parents=True)
            py_exe.write_bytes(b"MZ")
            py_exe.chmod(0o755)
            with patch("harness.runtime.tool_checks_common.Path.home", return_value=root), \
                 patch.dict(os.environ, {"UV_PYTHON_INSTALL_DIR": str(uv_py_dir), "XDG_DATA_HOME": ""}, clear=False):
                found = find_hermetic_uv_python()
            self.assertEqual(found, py_exe)

    def test_runner_direct_script_invocation(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        runner = repo_root / "harness" / "hooks" / "runner.py"
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, str(runner), "pre-tool-use"],
            input='{"toolCall":{"name":"read_file","args":{"Path":"README.md"}}}',
            capture_output=True,
            text=True,
            env=env,
            cwd=tempfile.gettempdir(),
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        parsed = json.loads(proc.stdout.strip())
        self.assertIn("decision", parsed)

    def test_windows_surface_and_os_family_detection(self) -> None:
        if sys.platform == "win32":
            self.assertEqual(detect_os_family(), "windows")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local_app = home / "AppData" / "Local"
            desktop = local_app / "Programs" / "Antigravity" / "Antigravity.exe"
            agy_exe = local_app / "agy" / "bin" / "agy.exe"
            agentapi = home / ".gemini" / "antigravity" / "bin" / "agentapi.bat"
            for p in (desktop, agy_exe, agentapi):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("@echo off\r\n", encoding="utf-8")
                p.chmod(0o755)
            with patch("harness.runtime.surface_checks.sys.platform", "win32"), \
                 patch("harness.runtime.surface_checks.shutil.which", return_value=None), \
                 patch("harness.runtime.surface_checks.Path.home", return_value=home), \
                 patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}, clear=False):
                d_bin, c_bin, _ = detect_antigravity_surface_binaries()
                self.assertEqual(Path(d_bin or ""), desktop)
                self.assertEqual(Path(c_bin or ""), agy_exe)
                self.assertEqual(Path(find_agy_binary(env={"LOCALAPPDATA": str(local_app), "PATH": ""}, home=home) or ""), agy_exe)
                self.assertEqual(Path(find_agentapi_binary(env={"PATH": ""}, home=home) or ""), agentapi)

    def test_command_safety_uses_powershell_pager_on_windows(self) -> None:
        from harness.hooks.command_safety_hook import sanitize_command

        with patch("harness.hooks.command_safety_hook.sys.platform", "win32"):
            dec, mod, _ = sanitize_command("git status --short")
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod)
            self.assertTrue(str(mod).startswith("$env:PAGER='cat'; "))
            self.assertNotIn("export ", str(mod))

    def test_plugin_validate_stages_windows_git_symlink_stubs(self) -> None:
        from harness.release.plugin_validate import _has_windows_git_symlink_stubs, _stage_dereferenced_plugin_tree

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            stage = Path(tmp) / "stage"
            stage.mkdir()
            (root / "harness" / "hooks").mkdir(parents=True)
            (root / "harness" / "gui").mkdir(parents=True)
            (root / "harness" / "skills" / "demo").mkdir(parents=True)
            (root / "plugin.json").write_text('{"name":"agyis-harness"}\n', encoding="utf-8")
            (root / "harness" / "hooks" / "hooks.json").write_text('{"a":{}}\n', encoding="utf-8")
            (root / "harness" / "gui" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
            (root / "harness" / "skills" / "demo" / "SKILL.md").write_text("# demo\n", encoding="utf-8")
            (root / "hooks.json").write_text("harness/hooks/hooks.json", encoding="utf-8")
            (root / "mcp_config.json").write_text("harness/gui/mcp_config.json", encoding="utf-8")
            (root / "skills").write_text("harness/skills", encoding="utf-8")

            self.assertTrue(_has_windows_git_symlink_stubs(root))
            _stage_dereferenced_plugin_tree(root, stage)
            self.assertEqual(json.loads((stage / "hooks.json").read_text(encoding="utf-8")), {"a": {}})
            self.assertEqual(json.loads((stage / "mcp_config.json").read_text(encoding="utf-8")), {"mcpServers": {}})
            self.assertTrue((stage / "skills" / "demo" / "SKILL.md").is_file())

    def test_watchtower_disk_pressure_uses_disk_usage_cross_platform(self) -> None:
        from types import SimpleNamespace
        from harness.watchtower.scanners import scan_health

        fake_usage = SimpleNamespace(total=100 * 1024**3, used=96 * 1024**3, free=4 * 1024**3)
        errors: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            with patch("harness.watchtower.scanners.sys.platform", "win32"), \
                 patch("harness.watchtower.scanners.shutil.disk_usage", return_value=fake_usage):
                items, info = scan_health(1_700_000_000.0, 1_700_000_000.0, None, errors, home_dir=Path(tmp))
        self.assertEqual(info["disk_free_gb"], 4.0)
        self.assertEqual(info["disk_free_pct"], 4.0)
        self.assertEqual(info["failed_critical_units"], [])
        by_id = {it["id"]: it for it in items}
        self.assertIn("env:disk_pressure", by_id)
        self.assertIn("%TEMP%", by_id["env:disk_pressure"]["remediation"]["task"])

    def test_mcp_app_handles_unexpected_tool_exception_without_crashing(self) -> None:
        from harness.gui.mcp_app import MCPAppServer

        srv = MCPAppServer()
        srv.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}},
        })
        with patch.object(srv, "_call_watchtower_tool", side_effect=RuntimeError("boom")):
            resp = srv.handle_message({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "get_watchtower_state", "arguments": {}},
            })
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("RuntimeError: boom", resp["result"]["content"][0]["text"])

    def test_projects_uri_to_local_path_handles_windows_drive_uri(self) -> None:
        from urllib.parse import urlparse
        from harness.delivery.projects import _decode_file_uri_path, _uri_to_local_path, normalize_folder_uri

        self.assertEqual(_decode_file_uri_path(urlparse("file:///C:/Users/dev/repo")), "C:/Users/dev/repo")
        self.assertEqual(_decode_file_uri_path(urlparse("file://C:/Users/dev/repo")), "C:/Users/dev/repo")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            target.mkdir()
            uri = target.as_uri()
            local = _uri_to_local_path(uri)
            self.assertIsNotNone(local)
            self.assertEqual(Path(local or "").resolve(), target.resolve())
            norm = normalize_folder_uri(uri)
            self.assertEqual(_uri_to_local_path(norm), str(target.resolve()))

        # Drive-like netloc longer than 2 chars must be treated as UNC host, not a drive letter
        self.assertEqual(_decode_file_uri_path(urlparse("file://C:host/share")), "//C:host/share")

        for uri, expected in (
            (r"file://C:\Users\runneradmin\My Workspace", r"C:\Users\runneradmin\My Workspace"),
            ("file://C:/Users/runneradmin/My%20Workspace", "C:/Users/runneradmin/My Workspace"),
            ("file://C:foo/bar", "//C:foo/bar"),
            ("file://server/share/repo", "//server/share/repo"),
        ):
            with self.subTest(uri=uri):
                self.assertEqual(_decode_file_uri_path(urlparse(uri)), expected)

    def test_junction_switch_to_copy_and_wheel_preserves_source_dir(self) -> None:
        import zipfile
        from harness.delivery.constants import DeliveryMode
        from harness.delivery.installer import PluginInstaller
        from harness.delivery.surface_merge import verify_target_path_safety

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "plugin.json").write_text('{"name":"agyis-harness","version":"1.0.0"}\n', encoding="utf-8")
            (src / "harness").mkdir()
            (src / "harness" / "__init__.py").write_text("", encoding="utf-8")
            sentinel = src / "LIVE_CHECKOUT_SENTINEL.txt"
            sentinel.write_text("do-not-delete", encoding="utf-8")

            plugins_dir = root / "config" / "plugins"
            plugins_dir.mkdir(parents=True)
            target = plugins_dir / "agyis-harness"
            symlink_or_skip(self, target, src)

            inst = PluginInstaller(
                source_dir=src,
                default_target_dir=target,
                bin_dir=root / "bin",
                config_dir=root / "config",
                surfaces=[root / "surf"],
            )

            # True NTFS junction semantics (is_symlink()=False, is_junction()=True):
            # verify_target_path_safety must allow junctions pointing at source_dir,
            # while still rejecting a junction located at or containing source_dir.
            with patch.object(Path, "is_symlink", return_value=False), \
                 patch("harness.utils.fs_links.is_junction", side_effect=lambda p: Path(p) == target):
                verify_target_path_safety(src, target)
                self.assertTrue(inst.is_installed(target))
                self.assertEqual(inst.get_install_info(target)["mode"], "symlink")

            with patch.object(Path, "is_symlink", return_value=False), \
                 patch("harness.utils.fs_links.is_junction", side_effect=lambda p: Path(p) == src):
                with self.assertRaises(ValueError):
                    verify_target_path_safety(src, src)

            # Junction (is_symlink=False) -> COPY passes real verify_target_path_safety and preserves source_dir
            unlinked_j: list[Path] = []

            def _fake_unlink_j(p: Path) -> None:
                unlinked_j.append(Path(p))
                os.unlink(p)

            with patch.object(Path, "is_symlink", return_value=False), \
                 patch("harness.utils.fs_links.is_junction", side_effect=lambda p: Path(p) == target and target not in unlinked_j), \
                 patch("harness.delivery.installer.unlink_link_or_junction", side_effect=_fake_unlink_j):
                res_copy_j = inst.install(mode=DeliveryMode.COPY, target_dir=target)

            self.assertTrue(res_copy_j.success, res_copy_j.message)
            self.assertEqual(unlinked_j, [target])
            self.assertTrue(sentinel.is_file(), "Junction (is_symlink=False) -> COPY must preserve source_dir")

            # Junction (is_symlink=False) -> WHEEL passes real verify_target_path_safety and preserves source_dir
            wheel_target = root / "wheel_plugins" / "agyis-harness"
            wheel_target.parent.mkdir(parents=True)
            symlink_or_skip(self, wheel_target, src)
            fake_whl = root / "fake.whl"
            with zipfile.ZipFile(fake_whl, "w") as zf:
                zf.writestr("harness/__init__.py", "")
            unlinked_w: list[Path] = []

            def _fake_unlink_w(p: Path) -> None:
                unlinked_w.append(Path(p))
                os.unlink(p)

            with patch.object(inst, "_build_frozen_wheel", return_value=fake_whl), \
                 patch.object(Path, "is_symlink", return_value=False), \
                 patch("harness.utils.fs_links.is_junction", side_effect=lambda p: Path(p) == wheel_target and wheel_target not in unlinked_w), \
                 patch("harness.delivery.installer.unlink_link_or_junction", side_effect=_fake_unlink_w):
                res_whl = inst.install(mode=DeliveryMode.WHEEL, target_dir=wheel_target)

            self.assertTrue(res_whl.success, res_whl.message)
            self.assertEqual(unlinked_w, [wheel_target])
            self.assertTrue(sentinel.is_file(), "Switching junction -> WHEEL must preserve source_dir")

            # Symlink mode message surfaces fallback link kind (junction / copied)
            fb_target = root / "fb_plugins" / "agyis-harness"
            with patch("harness.delivery.installer.create_platform_link", return_value="junction"):
                res_fb = inst.install(mode=DeliveryMode.SYMLINK, target_dir=fb_target)
            self.assertTrue(res_fb.success)
            self.assertIn("junction", res_fb.message)

    def test_windows_cmd_shim_escapes_percent_and_rejects_unsafe_chars(self) -> None:
        shim = _build_windows_cmd_shim(r"C:\Users\dev%1\python.exe")
        self.assertIn(r'"C:\Users\dev%%1\python.exe"', shim)
        for bad in (r'C:\bad"q\python.exe', "C:\\bad\r\\python.exe", "C:\\bad\n\\python.exe"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _build_windows_cmd_shim(bad)

    def test_adapt_windows_installed_configs_warns_on_malformed_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "agyis-harness"
            (target / "sidecars" / "demo").mkdir(parents=True)
            (target / "hooks.json").write_text("{bad json", encoding="utf-8")
            (target / "mcp_config.json").write_text("{bad json", encoding="utf-8")
            (target / "sidecars" / "demo" / "sidecar.json").write_text("{bad json", encoding="utf-8")
            with self.assertLogs("harness.delivery.copy_install", level="WARNING") as cm:
                _adapt_windows_installed_configs(target, python_exe=r"C:\Python314\python.exe")
            self.assertEqual(len(cm.output), 3)

    def test_is_pid_alive_never_calls_os_kill_on_windows(self) -> None:
        from harness.utils.proc import is_pid_alive

        self.assertFalse(is_pid_alive(0))
        self.assertFalse(is_pid_alive(-1))
        self.assertTrue(is_pid_alive(os.getpid()))
        self.assertFalse(is_pid_alive(999_999_999))
        if sys.platform == "win32":
            with patch("os.kill", side_effect=AssertionError("os.kill(pid, 0) must never run on Windows")):
                self.assertTrue(is_pid_alive(os.getpid()))


if __name__ == "__main__":
    unittest.main()
