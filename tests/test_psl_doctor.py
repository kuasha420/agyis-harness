#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for harness/runtime/doctor.py (formerly pipeline/psl_doctor.py)
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.runtime.tool_checks import check_rea_tooling
from harness.runtime.doctor import (
    check_cli_binary,
    check_duplicate_agents,
    check_hooks_health,
    check_node_script_hygiene,
    check_stale_psl_shims,
    check_tool,
    detect_os_family,
    find_hermetic_uv_python,
    heal_environment,
    parse_version,
    run_doctor,
)


class TestPslDoctor(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version("3.12.8"), (3, 12, 8))
        self.assertEqual(parse_version("10.5"), (10, 5))
        self.assertEqual(parse_version("v20.11.0"), (20, 11, 0))
        self.assertEqual(parse_version("git version 2.55.0"), (2, 55, 0))
        self.assertEqual(parse_version("unknown"), (0,))

    def test_version_comparisons(self):
        self.assertEqual(parse_version("v3.12.0"), parse_version("3.12.0"))
        self.assertGreater(parse_version("3.12.8"), parse_version("3.12.0"))
        self.assertLess(parse_version("3.10.13"), parse_version("3.12.0"))
        self.assertGreater(parse_version("10.5.0"), parse_version("8.7.0"))
        self.assertEqual(parse_version("OpenSSH_9.5p1"), (9, 5, 1))

    def test_detect_os_family(self):
        os_fam = detect_os_family()
        self.assertIn(os_fam, ("arch", "debian", "fedora", "darwin", "linux"))

    def test_check_tool_missing(self):
        spec = {
            "binary": "nonexistent_binary_xyz_12345",
            "min_version": "1.0.0",
        }
        res = check_tool("nonexistent", spec)
        self.assertEqual(res["status"], "MISSING")
        self.assertIsNone(res["path"])

    def test_check_tool_optional_missing(self):
        spec = {
            "binary": "nonexistent_binary_xyz_12345",
            "optional": True,
        }
        res = check_tool("optional_nonexistent", spec)
        self.assertEqual(res["status"], "OPTIONAL_MISSING")

    def test_check_tool_existing(self):
        spec = {
            "binary": "git",
            "min_version": "2.0.0",
            "version_command": "git --version",
            "version_regex": r"git version\s+([0-9]+\.[0-9]+\.[0-9]+)",
        }
        res = check_tool("git", spec)
        self.assertEqual(res["status"], "OK")
        self.assertIsNotNone(res["path"])
        self.assertIsNotNone(res["version"])

    def test_find_hermetic_uv_python(self):
        # Verify function executes without crash and returns Path or None
        herm = find_hermetic_uv_python()
        if herm is not None:
            self.assertTrue(herm.exists())
            self.assertTrue(str(herm).endswith("python3"))

    def test_run_doctor_with_canonical_matrix(self):
        matrix_path = Path(__file__).parent.parent / "harness/runtime/matrix.json"
        self.assertTrue(matrix_path.exists())

        def mock_run(cmd, *args, **kwargs):
            proc = unittest.mock.MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            cmd_str = str(cmd)
            if "python" in cmd_str:
                proc.stdout = "Python 3.12.8"
            elif "uv" in cmd_str:
                proc.stdout = "uv 0.5.2"
            elif "node" in cmd_str:
                proc.stdout = "v22.0.0"
            elif "pnpm" in cmd_str:
                proc.stdout = "9.15.0"
            elif "git" in cmd_str:
                proc.stdout = "git version 2.45.0"
            elif "gh" in cmd_str:
                proc.stdout = "gh version 2.50.0"
            elif "rg" in cmd_str:
                proc.stdout = "ripgrep 14.1.0"
            elif "fd" in cmd_str:
                proc.stdout = "fd 9.0.0"
            elif "ssh" in cmd_str:
                proc.stdout = "OpenSSH_9.5"
            else:
                proc.stdout = "99.0.0"
            return proc

        with patch("subprocess.run", side_effect=mock_run):
            audit = run_doctor(matrix_path)

        self.assertIn("os_family", audit)
        self.assertIn("tiers", audit)
        self.assertIn("summary", audit)
        self.assertIn("tier_1_languages", audit["tiers"])
        self.assertIn("tier_2_swe_cli", audit["tiers"])
        self.assertIn("tier_3_mesh_host", audit["tiers"])
        self.assertGreater(audit["summary"]["total_tools"], 5)

    def test_check_tool_uv_candidate_paths(self):
        """Candidate user paths ~/.local/bin/uv and ~/.cargo/bin/uv are probed when uv is not in PATH."""
        spec = {
            "binary": "uv",
            "min_version": "0.4.0",
            "version_command": "uv --version",
            "version_regex": r"uv\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)",
        }
        with tempfile.TemporaryDirectory() as tmp_home:
            fake_home = Path(tmp_home)
            fake_uv = fake_home / ".local/bin/uv"
            fake_uv.parent.mkdir(parents=True)
            fake_uv.write_text("#!/bin/sh\n")
            fake_uv.chmod(0o755)

            mock_proc = unittest.mock.MagicMock()
            mock_proc.stdout = "uv 0.5.2"
            mock_proc.stderr = ""
            with patch("shutil.which", return_value=None), \
                 patch("pathlib.Path.home", return_value=fake_home), \
                 patch("subprocess.run", return_value=mock_proc):
                res = check_tool("uv", spec)
                self.assertEqual(res["status"], "OK")
                self.assertEqual(res["path"], str(fake_uv))
                self.assertEqual(res["version"], "0.5.2")

    def test_check_stale_psl_shims_detects_and_heals_only_agyis_shims(self):
        """Detects and unlinks Agyis/PSL shims while leaving non-Agyis scripts and binaries untouched."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            user_bin = Path(tmp_dir) / "user_bin"
            other_bin = Path(tmp_dir) / "other_bin"
            user_bin.mkdir(parents=True)
            other_bin.mkdir(parents=True)

            agyis_psl = user_bin / "psl"
            agyis_psl.write_text("#!/usr/bin/env python3\nfrom harness.cli import deprecated_psl_main\n", encoding="utf-8")
            agyis_doc = user_bin / "psl-doctor"
            agyis_doc.write_text("#!/usr/bin/env python3\nfrom harness.runtime.doctor import deprecated_psl_doctor_main\n", encoding="utf-8")

            foreign_script = other_bin / "psl"
            foreign_script.write_text("#!/bin/sh\necho 'custom non-agyis script'\n", encoding="utf-8")
            foreign_elf = other_bin / "psl-audit"
            foreign_elf.write_bytes(b"\x7fELF\x02\x01\x01\x01harness.cli")

            res = check_stale_psl_shims(bin_dirs=[user_bin, other_bin])
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(sorted(res["stale_shims"]), sorted([str(agyis_psl), str(agyis_doc)]))

            matrix_path = Path(__file__).parent.parent / "harness/runtime/matrix.json"
            audit = {
                "os_family": "linux",
                "cli_binary": {"status": "OK", "collision": False},
                "stale_psl_shims": res,
                "tiers": {},
            }
            with patch("shutil.which", return_value="/usr/bin/uv"):
                actions = heal_environment(audit, matrix_path)

            self.assertFalse(agyis_psl.exists())
            self.assertFalse(agyis_doc.exists())
            self.assertTrue(foreign_script.exists())
            self.assertTrue(foreign_elf.exists())
            self.assertTrue(any("stale PSL shim" in a for a in actions))

            res_after = check_stale_psl_shims(bin_dirs=[user_bin, other_bin])
            self.assertEqual(res_after["status"], "OK")
            self.assertEqual(res_after["stale_shims"], [])

    def test_check_stale_psl_shims_handles_symlinks(self):
        """Detects Agyis-targeted symlinks while ignoring unrelated symlinks."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            user_bin = Path(tmp_dir) / "bin"
            user_bin.mkdir(parents=True)
            agyis_link = user_bin / "psl"
            agyis_link.symlink_to("/opt/agyis-harness/bin/agyis")
            other_link = user_bin / "psl-audit"
            other_link.symlink_to("/usr/bin/unrelated-tool")

            res = check_stale_psl_shims(bin_dirs=[user_bin])
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["stale_shims"], [str(agyis_link)])

    def test_check_stale_psl_shims_uses_env_bin_dirs(self):
        """Inspects AGYIS_BIN_DIR and AGYIS_AUX_BIN_DIRS when bin_dirs is omitted."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_bin = Path(tmp_dir) / "env_bin"
            aux_bin = Path(tmp_dir) / "aux_bin"
            env_bin.mkdir(parents=True)
            aux_bin.mkdir(parents=True)
            s1 = env_bin / "psl"
            s1.write_text("#!/usr/bin/env python3\nfrom harness.cli import main\n", encoding="utf-8")
            s2 = aux_bin / "psl-inventory"
            s2.write_text("#!/usr/bin/env python3\n# agyis-harness\n", encoding="utf-8")

            with patch.dict(os.environ, {"AGYIS_BIN_DIR": str(env_bin), "AGYIS_AUX_BIN_DIRS": f"{aux_bin}:{env_bin}:/usr/bin"}):
                from harness.runtime.tool_checks import _default_user_bin_dirs
                dirs = _default_user_bin_dirs()
                self.assertEqual(dirs, [env_bin, aux_bin])
                res = check_stale_psl_shims()
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(sorted(res["stale_shims"]), sorted([str(s1), str(s2)]))

    def test_check_stale_psl_shims_ignores_system_dirs(self):
        """Never flags shims inside system bin directories such as /usr/bin or /bin."""
        res = check_stale_psl_shims(bin_dirs=[Path("/usr/bin"), Path("/bin")])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["stale_shims"], [])

    def test_check_cli_binary_reexported(self):
        """Verifies check_cli_binary is re-exported from harness.runtime.doctor and returns required keys."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_agyis = Path(tmp_dir) / "agyis"
            fake_agyis.write_text("#!/bin/sh\n# harness agyis\n")

            with patch("shutil.which", return_value=str(fake_agyis)):
                res = check_cli_binary()
                self.assertIn("status", res)
                self.assertIn("primary_binary", res)
                self.assertIn("agyis_path", res)
                self.assertEqual(res["primary_binary"], "agyis")

    def test_check_duplicate_agents_none(self):
        """Passes when no duplicate agent definitions exist between standalone config and plugins."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg = Path(tmp_dir)
            (cfg / "agents").mkdir(parents=True)
            (cfg / "plugins" / "my-plugin" / "agents").mkdir(parents=True)

            (cfg / "agents" / "agent-a.md").write_text("# Agent A\n")
            (cfg / "plugins" / "my-plugin" / "agents" / "agent-b.md").write_text("# Agent B\n")

            res = check_duplicate_agents(config_dir=cfg)
            self.assertEqual(res["status"], "OK")
            self.assertEqual(res["duplicates"], [])
            self.assertIsNone(res["remediation"])

    def test_check_duplicate_agents_found(self):
        """Detects duplicate agent definitions between standalone config and plugins."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg = Path(tmp_dir)
            (cfg / "agents").mkdir(parents=True)
            (cfg / "plugins" / "my-plugin" / "agents").mkdir(parents=True)

            (cfg / "agents" / "shared-agent.md").write_text("# Standalone Agent\n")
            (cfg / "plugins" / "my-plugin" / "agents" / "shared-agent.md").write_text("# Plugin Agent\n")

            res = check_duplicate_agents(config_dir=cfg)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("shared-agent.md", res["duplicates"])
            self.assertIsNotNone(res["remediation"])
            self.assertEqual(len(res["duplicate_items"]), 1)

    def test_check_node_script_hygiene_non_esm(self):
        """Non-ESM package (no 'type': 'module') passes node script hygiene with status OK."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "cjs-pkg"}), encoding="utf-8")
            (ws / "index.js").write_text("const x = require('x');\nmodule.exports = x;\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertFalse(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_node_script_hygiene_esm_clean(self):
        """ESM package ('type': 'module') with pure ESM scripts and .cjs files passes with status OK."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "esm-pkg", "type": "module"}), encoding="utf-8")
            (ws / "index.js").write_text("import x from 'x';\nexport default x;\n", encoding="utf-8")
            (ws / "helper.cjs").write_text("const x = require('x');\nmodule.exports = x;\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertTrue(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_node_script_hygiene_esm_violations(self):
        """ESM package ('type': 'module') flags .js files containing CommonJS syntax with status WARNING."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "esm-pkg", "type": "module"}), encoding="utf-8")
            (ws / "broken.js").write_text("const path = require('path');\nmodule.exports = {};\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "WARNING")
            self.assertTrue(res["is_esm"])
            self.assertEqual(len(res["violations"]), 1)
            self.assertIn("broken.js", res["violations"][0]["file"])
            self.assertIsNotNone(res["remediation"])

    def test_check_node_script_hygiene_ignores_rust_target_and_build_artifacts(self):
        """ESM package ignores CJS scripts generated in target/doc, .turbo, out, etc."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "package.json").write_text(json.dumps({"name": "polyglot-esm", "type": "module"}), encoding="utf-8")
            (ws / "src").mkdir()
            (ws / "src" / "index.js").write_text("export const x = 1;\n", encoding="utf-8")

            # Cargo doc output
            target_doc = ws / "target" / "doc" / "static.files"
            target_doc.mkdir(parents=True)
            (target_doc / "search.js").write_text("var search = require('search');\nmodule.exports = search;\n", encoding="utf-8")

            # Turbo cache output
            turbo_dir = ws / ".turbo" / "cache"
            turbo_dir.mkdir(parents=True)
            (turbo_dir / "cache.js").write_text("module.exports = {};\n", encoding="utf-8")

            res = check_node_script_hygiene(workspace_root=ws)
            self.assertEqual(res["status"], "OK")
            self.assertTrue(res["is_esm"])
            self.assertEqual(res["violations"], [])

    def test_check_tool_pyenv_shim_downgrades_with_hermetic_uv(self):
        """pyenv shim downgrades WARNING -> OK when hermetic uv python exists and version >= min_version."""
        spec = {
            "binary": "python3",
            "min_version": "3.12.0",
            "version_command": "python3 --version",
            "version_regex": r"Python\s+([0-9]+\.[0-9]+\.[0-9]+)",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            shim_py = root / ".pyenv" / "shims" / "python3"
            shim_py.parent.mkdir(parents=True)
            shim_py.write_text("#!/bin/sh\n", encoding="utf-8")
            shim_py.chmod(0o755)

            uv_py = root / "uv_python" / "bin" / "python3"
            uv_py.parent.mkdir(parents=True)
            uv_py.write_text("#!/bin/sh\n", encoding="utf-8")
            uv_py.chmod(0o755)

            ok_proc = MagicMock(returncode=0, stdout="Python 3.14.0\n", stderr="")
            with patch("shutil.which", return_value=str(shim_py)), \
                 patch("subprocess.run", return_value=ok_proc):
                res_ok = check_tool("python", spec, hermetic_python_path=uv_py)
                self.assertEqual(res_ok["status"], "OK")
                self.assertTrue(res_ok["is_shim"])
                self.assertTrue(res_ok["shim_mitigated"])
                self.assertIn("hermetic uv Python ready", res_ok["shim_details"])

                res_no_herm = check_tool("python", spec, hermetic_python_path=None)
                self.assertEqual(res_no_herm["status"], "WARNING")
                self.assertTrue(res_no_herm["is_shim"])

            old_proc = MagicMock(returncode=0, stdout="Python 3.10.12\n", stderr="")
            with patch("shutil.which", return_value=str(shim_py)), \
                 patch("subprocess.run", return_value=old_proc):
                res_old = check_tool("python", spec, hermetic_python_path=uv_py)
                self.assertEqual(res_old["status"], "OUTDATED")

    def test_check_rea_tooling_timeout_floor_retry_and_providers_fallback(self):
        """check_rea_tooling enforces >=5.0s version timeout, retries once, and falls back to server_identity.version."""
        seen_timeouts = []
        version_calls = {"count": 0}

        def mock_retry_then_ok(cmd, *args, **kwargs):
            if "--version" in cmd:
                seen_timeouts.append(kwargs.get("timeout"))
                version_calls["count"] += 1
                if version_calls["count"] == 1:
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=5.0)
                return MagicMock(returncode=0, stdout="rea 6.9.0\n", stderr="")
            if "-v" in cmd or "node" in str(cmd[0]):
                return MagicMock(returncode=0, stdout="v24.22.1\n", stderr="")
            return MagicMock(returncode=0, stdout=json.dumps({"analysis_provider_candidates": []}), stderr="")

        with patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_retry_then_ok):
            res = check_rea_tooling(timeout=1.0, rea=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["version"], "6.9.0")
        self.assertEqual(version_calls["count"], 2)
        self.assertTrue(all(t >= 5.0 for t in seen_timeouts))

        # Fallback to providers --json server_identity.version when --version returns empty
        def mock_empty_ver_fallback(cmd, *args, **kwargs):
            if "--version" in cmd:
                return MagicMock(returncode=0, stdout="", stderr="")
            if "-v" in cmd or "node" in str(cmd[0]):
                return MagicMock(returncode=0, stdout="v24.22.1\n", stderr="")
            return MagicMock(
                returncode=0,
                stdout=json.dumps({"server_identity": {"version": "6.9.0"}, "analysis_provider_candidates": []}),
                stderr="",
            )

        with patch("harness.runtime.tool_checks.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
             patch("harness.runtime.tool_checks.is_rea_mcp_configured", return_value=True), \
             patch("subprocess.run", side_effect=mock_empty_ver_fallback):
            res_fb = check_rea_tooling(timeout=2.0, rea=True)
        self.assertEqual(res_fb["status"], "ok")
        self.assertEqual(res_fb["version"], "6.9.0")

    def test_check_hooks_health_canonical(self):
        """Canonical repo hooks.json passes health audit with status OK and all 5 hooks verified."""
        res = check_hooks_health()
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["failures"], [])
        self.assertIsNone(res["remediation"])
        expected_hooks = {"anti-drift", "anti-loop", "command-safety", "compactor", "verification-fence"}
        self.assertTrue(expected_hooks.issubset(set(res["checked_hooks"])))

    def test_check_hooks_health_missing_file(self):
        """Missing hooks.json yields WARNING with diagnostic failures and remediation."""
        missing = Path("/nonexistent/hooks/path/hooks.json")
        res = check_hooks_health(hooks_path=missing)
        self.assertEqual(res["status"], "WARNING")
        self.assertEqual(res["checked_hooks"], [])
        self.assertGreater(len(res["failures"]), 0)
        self.assertIsNotNone(res["remediation"])
        self.assertIn("not found", res["failures"][0])

    def test_check_hooks_health_malformed_json(self):
        """Malformed JSON in hooks.json yields WARNING with parsing failure."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write("{bad json content:")
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["checked_hooks"], [])
            self.assertGreater(len(res["failures"]), 0)
            self.assertIn("Malformed hooks.json", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_check_hooks_health_empty_hooks(self):
        """hooks.json with no hook commands yields WARNING."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write("{}")
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertEqual(res["checked_hooks"], [])
            self.assertIn("No hook commands found", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_check_hooks_health_unknown_hook(self):
        """hooks.json referencing unknown hook runner argument yields WARNING."""
        content = json.dumps({
            "test-guard": {
                "PreToolUse": [{
                    "hooks": [{"command": "python3 -m harness.hooks.runner totally-unknown-hook-name"}]
                }]
            }
        })
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write(content)
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("totally-unknown-hook-name", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_check_hooks_health_import_failure(self):
        """hooks.json referencing unimportable module yields WARNING."""
        content = json.dumps({
            "test-guard": {
                "PreToolUse": [{
                    "hooks": [{"command": "python3 -m completely_nonexistent_hook_module_xyz"}]
                }]
            }
        })
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            tf.write(content)
            tf.flush()
            temp_path = Path(tf.name)

        try:
            res = check_hooks_health(hooks_path=temp_path)
            self.assertEqual(res["status"], "WARNING")
            self.assertIn("Failed to load hook module", res["failures"][0])
            self.assertIsNotNone(res["remediation"])
        finally:
            temp_path.unlink(missing_ok=True)

    def test_run_doctor_with_hooks_health(self):
        """run_doctor includes hooks_health and reflects warnings in summary."""
        matrix_path = Path(__file__).parent.parent / "harness/runtime/matrix.json"

        def mock_run(cmd, *args, **kwargs):
            proc = unittest.mock.MagicMock()
            proc.returncode = 0
            proc.stderr = ""
            proc.stdout = "1.0.0"
            return proc

        with patch("subprocess.run", side_effect=mock_run):
            audit = run_doctor(matrix_path)
            self.assertIn("hooks_health", audit)
            self.assertIn(audit["hooks_health"]["status"], ("OK", "WARNING"))


if __name__ == "__main__":
    unittest.main()
