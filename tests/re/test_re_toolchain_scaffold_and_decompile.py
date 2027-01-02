# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for Agyis Cleanroom RE scaffolding, REA patcher lifecycle, schema normalization,
cmd_decompile PSL-INV-009 enforcement, and cache priming (ADR-028, PSL-RE-001).
"""

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple, Union
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.hooks.command_safety_hook import (
    normalize_mcp_tool_call,
)
from harness.re.patcher import (
    AUTO_DISCOVERY_SIGNATURE,
    DIRECT_MOUNT_SIGNATURE,
    LAUNCHER_SNIPPET,
    PATCH_SIGNATURE,
    apply_patch,
    check_patch,
    revert_patch,
)
from harness.re.scaffold import (
    get_dirtyroom_db,
    get_dirtyroom_root,
    init_dirtyroom_db,
    scaffold_dirtyroom,
)
from tests.re._fixtures import isolate_registry as _isolate_registry

pytestmark = pytest.mark.unit

class TestDirtyroomScaffolding(unittest.TestCase):
    """Verifies hermetic dirtyroom directory and SQLite schema generation."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_scaffold_dirtyroom_creates_layout_and_db(self):
        res = scaffold_dirtyroom(self.workspace, project_name="TestProj")
        self.assertTrue(res["success"])
        self.assertTrue(res["db_created"])

        dirty_dir = self.workspace / ".dirtyroom"
        self.assertTrue(dirty_dir.is_dir())
        self.assertTrue((dirty_dir / "ghidra").is_dir())
        self.assertTrue((dirty_dir / "symbols").is_dir())
        self.assertTrue((dirty_dir / "logs").is_dir())
        self.assertTrue((dirty_dir / "pcaps").is_dir())
        self.assertTrue((dirty_dir / "cache" / "decompile").is_dir())

        gi_file = dirty_dir / ".gitignore"
        self.assertTrue(gi_file.is_file())
        self.assertIn("cache/", gi_file.read_text(encoding="utf-8"))

        db_path = dirty_dir / "symbols" / "dirtyroom.db"
        self.assertTrue(db_path.is_file())

        # Verify tables and indexes
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cur.fetchall()}
        self.assertIn("binaries", tables)
        self.assertIn("functions", tables)
        self.assertIn("strings", tables)
        self.assertIn("rtti_classes", tables)
        self.assertIn("packets", tables)
        self.assertIn("runs", tables)

        cur.execute("SELECT name FROM sqlite_master WHERE type='index'")
        indexes = {row[0] for row in cur.fetchall()}
        self.assertIn("idx_functions_name", indexes)
        self.assertIn("idx_strings_value", indexes)
        conn.close()

        # Do NOT create an unhidden root 'dirtyroom -> .dirtyroom' symlink on init (PSL-RE-001)
        self.assertIsNone(res["symlink_alias"])
        symlink_alias = self.workspace / "dirtyroom"
        self.assertFalse(symlink_alias.exists())
        self.assertFalse(symlink_alias.is_symlink())

        # Verify env file (shell-escaped via shlex.quote)
        import shlex

        env_file = dirty_dir / "dirtyroom.env"
        self.assertTrue(env_file.is_file())
        env_text = env_file.read_text(encoding="utf-8")
        self.assertIn(f"export REA_GHIDRA_PROJECT_NAME={shlex.quote('TestProj')}", env_text)
        self.assertIn(f"export AGYIS_DIRTYROOM={shlex.quote(str(dirty_dir))}", env_text)
        self.assertIn('export REA_GHIDRA_DIRECT_MOUNT="1"', env_text)

        # Verify get_dirtyroom_root resolution
        found_root = get_dirtyroom_root(self.workspace)
        self.assertEqual(found_root, dirty_dir)

        # Verify get_dirtyroom_db
        db_conn = get_dirtyroom_db(dirty_dir)
        self.assertIsNotNone(db_conn)
        db_conn.close()

    def test_scaffold_dirtyroom_appends_cache_quarantine_to_root_gitignore(self):
        """Verifies root .gitignore receives .dirtyroom/cache/ quarantine entry (DEFECT-S3-002)."""
        root_gi = self.workspace / ".gitignore"
        root_gi.write_text("*.pyc\n", encoding="utf-8")

        res = scaffold_dirtyroom(self.workspace, project_name="GitIgnoreProj")
        self.assertTrue(res["success"])
        self.assertTrue(res["root_gitignore_updated"])

        gi_text = root_gi.read_text(encoding="utf-8")
        self.assertIn(".dirtyroom/ghidra/*.rep/", gi_text)
        self.assertIn(".dirtyroom/logs/", gi_text)
        self.assertIn(".dirtyroom/cache/", gi_text)

    def test_scaffold_dirtyroom_upgrades_existing_gitignore_idempotently(self):
        """Verifies re-running scaffold_dirtyroom upgrades legacy .gitignore files with cache quarantine."""
        root_gi = self.workspace / ".gitignore"
        root_gi.write_text("*.pyc\n.dirtyroom/ghidra/*.rep/\n.dirtyroom/logs/\n", encoding="utf-8")
        dirty_dir = self.workspace / ".dirtyroom"
        dirty_dir.mkdir(parents=True, exist_ok=True)
        local_gi = dirty_dir / ".gitignore"
        local_gi.write_text("ghidra/*.rep/\nlogs/*.log\n", encoding="utf-8")

        res1 = scaffold_dirtyroom(self.workspace, project_name="UpgradeProj")
        self.assertTrue(res1["success"])
        self.assertTrue(res1["root_gitignore_updated"])
        self.assertIn("cache/", local_gi.read_text(encoding="utf-8").splitlines())
        root_lines = root_gi.read_text(encoding="utf-8").splitlines()
        self.assertIn(".dirtyroom/cache/", root_lines)
        self.assertEqual(root_lines.count(".dirtyroom/logs/"), 1)

        # Second run must be strictly idempotent
        res2 = scaffold_dirtyroom(self.workspace, project_name="UpgradeProj")
        self.assertTrue(res2["success"])
        self.assertFalse(res2["root_gitignore_updated"])

        # Whole-directory .dirtyroom/ ignore must not be modified
        ws_whole = self.workspace / "whole_ignore"
        ws_whole.mkdir()
        (ws_whole / ".gitignore").write_text(".dirtyroom/\n", encoding="utf-8")
        res3 = scaffold_dirtyroom(ws_whole, project_name="WholeProj")
        self.assertTrue(res3["success"])
        self.assertFalse(res3["root_gitignore_updated"])
        self.assertEqual((ws_whole / ".gitignore").read_text(encoding="utf-8"), ".dirtyroom/\n")

    def test_preanalyze_binary_resolves_nondot_ghidra_dir(self):
        """Verifies preanalyze_binary uses non-dot symlink to satisfy Ghidra path invariants (DEF-BB-038)."""
        from harness.re.preanalyze import preanalyze_binary
        from unittest.mock import MagicMock

        bin_path = self.workspace / "test.bin"
        bin_path.write_bytes(b"\x90" * 64)
        scaffold_dirtyroom(self.workspace)

        mock_proc = MagicMock()
        mock_proc.returncode = 0

        with patch("harness.re.preanalyze.find_ghidra_headless", return_value=Path("/opt/ghidra/support/analyzeHeadless")), \
             patch("subprocess.run", return_value=mock_proc) as mock_run:
            res = preanalyze_binary(bin_path)
            self.assertTrue(res["success"])
            call_cmd = mock_run.call_args[0][0]
            project_dir_arg = call_cmd[1]
            parts = Path(project_dir_arg).parts
            self.assertFalse(any(p.startswith(".") for p in parts), f"Path components must not start with '.': {parts}")


class TestReaPatcherLifecycle(unittest.TestCase):
    """Verifies check_patch, apply_patch, and revert_patch against mock REA package."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.mock_rea = Path(self.temp_dir.name) / "rea-agents"
        self.ghidra_dir = self.mock_rea / "dist" / "ghidra"
        self.mcp_dir = self.mock_rea / "dist" / "mcp"
        self.ghidra_dir.mkdir(parents=True, exist_ok=True)
        self.mcp_dir.mkdir(parents=True, exist_ok=True)

        # Create unpatched GhidraLauncher.js
        self.launcher = self.ghidra_dir / "GhidraLauncher.js"
        self.launcher.write_text(
            'import { mkdir } from "node:fs/promises";\n'
            'const ghidraHeadlessArguments = (options) => {\n'
            '    const scriptPath = win32;\n'
            '    const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\n'
            '    const override = options.languageOverride;\n'
            '};\n',
            encoding="utf-8",
        )

        # Create unpatched dist/mcp/binary-DR8ElrdQ.js
        self.mcp_binary = self.mcp_dir / "binary-test1234.js"
        self.mcp_binary.write_text(
            'import { statSync } from "node:fs";\n'
            'ghidraHeadlessArguments = (options) => {\n'
            '    const scriptPath = win32;\n'
            '    const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\n'
            '    return [];\n'
            '};\n',
            encoding="utf-8",
        )

        # Create unpatched GhidraReleasePolicy.js (DEF-BB-040)
        self.policy = self.ghidra_dir / "GhidraReleasePolicy.js"
        self.policy.write_text(
            'export const SUPPORTED_GHIDRA_VERSION = "12.1.4";\n'
            'export const SUPPORTED_GHIDRA_JAVA_MAJOR = 21;\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_check_patch_detects_unpatched_state(self):
        res = check_patch(self.mock_rea)
        self.assertEqual(res["status"], "unapplied")
        self.assertFalse(res["launcher_patched"])
        self.assertFalse(res["mcp_patched"])

    def test_apply_and_revert_patch_roundtrip(self):
        with patch("harness.re.patcher.is_ghidra_12_2_installed", return_value=True):
            # 1. Apply patch
            apply_res = apply_patch(self.mock_rea)
            self.assertTrue(apply_res["success"])

            # Check patched files
            check_res = check_patch(self.mock_rea)
            self.assertEqual(check_res["status"], "applied")
            self.assertTrue(check_res["launcher_patched"])
            self.assertTrue(check_res["mcp_patched"])
            self.assertTrue(check_res["policy_patched"])

            l_content = self.launcher.read_text(encoding="utf-8")
            self.assertIn(PATCH_SIGNATURE, l_content)
            self.assertIn("-noanalysis", l_content)
            self.assertIn("-readOnly", l_content)

            p_content = self.policy.read_text(encoding="utf-8")
            self.assertIn('SUPPORTED_GHIDRA_VERSION = "12.2"', p_content)

            # Verify .orig backups exist
            self.assertTrue(self.launcher.with_suffix(".js.orig").is_file())
            self.assertTrue(self.mcp_binary.with_suffix(".js.orig").is_file())
            self.assertTrue(self.policy.with_suffix(".js.orig").is_file())

            # 2. Revert patch
            rev_res = revert_patch(self.mock_rea)
            self.assertTrue(rev_res["success"])

            check_after = check_patch(self.mock_rea)
            self.assertEqual(check_after["status"], "unapplied")
            self.assertFalse(self.launcher.with_suffix(".js.orig").exists())
            self.assertFalse(self.policy.with_suffix(".js.orig").exists())
            self.assertNotIn(PATCH_SIGNATURE, self.launcher.read_text(encoding="utf-8"))
            self.assertIn('SUPPORTED_GHIDRA_VERSION = "12.1.4"', self.policy.read_text(encoding="utf-8"))

    def test_evaluate_policy_status_empty_targets_returns_false(self):
        """Empty policy_targets returns policy_patched=False even though all([]) is True."""
        from harness.re.patcher import _evaluate_policy_status

        targets_ver, patched_ver, native_ver = _evaluate_policy_status({}, "12.2")
        self.assertEqual(targets_ver, [])
        self.assertFalse(patched_ver)
        self.assertFalse(native_ver)

        targets_none, patched_none, native_none = _evaluate_policy_status({}, None)
        self.assertEqual(targets_none, [])
        self.assertFalse(patched_none)
        self.assertFalse(native_none)

        targets_unpatched, patched_unpatched, native_unpatched = _evaluate_policy_status(
            {"policy": self.policy}, "12.2"
        )
        self.assertEqual(targets_unpatched, [self.policy])
        self.assertFalse(patched_unpatched)
        self.assertFalse(native_unpatched)


class TestReaMcpSchemaNormalizerHook(unittest.TestCase):
    """Verifies PreToolUse REA schema normalizer and PSL-RE-001 gate in command_safety_hook."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)
        self.cwd_patch = patch("os.getcwd", return_value=str(self.workspace))
        self.cwd_patch.start()

    def tearDown(self):
        self.cwd_patch.stop()
        self.temp_dir.cleanup()

    def test_normalize_pascal_case_arguments(self):
        # read_bytes accepts both address and length under strict REA schema
        tool_args = {
            "ServerName": "rea",
            "ToolName": "read_bytes",
            "Arguments": {
                "Address": "0x140001000",
                "Length": 64,
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "allow")
        self.assertIsNotNone(mod_args)
        self.assertEqual(mod_args["Arguments"]["address"], "0x140001000")
        self.assertEqual(mod_args["Arguments"]["length"], 64)
        self.assertNotIn("Address", mod_args["Arguments"])
        self.assertNotIn("Length", mod_args["Arguments"])
        self.assertIn("normalized argument 'Address'", reason)

        # procedure_assembly strips unsupported 'length' key per additionalProperties: false
        pa_args = {
            "ServerName": "rea",
            "ToolName": "procedure_assembly",
            "Arguments": {
                "Address": "0x140001000",
                "Length": 64,
            },
        }
        dec_pa, mod_pa, _ = normalize_mcp_tool_call("call_mcp_tool", pa_args)
        self.assertEqual(dec_pa, "allow")
        self.assertIsNotNone(mod_pa)
        self.assertEqual(mod_pa["Arguments"]["procedure"], "0x140001000")
        self.assertNotIn("length", mod_pa["Arguments"])
        self.assertNotIn("Length", mod_pa["Arguments"])

    def test_normalize_alias_arguments(self):
        # search_strings maps query->pattern and strips unsupported 'path' key
        tool_args = {
            "ServerName": "rea",
            "ToolName": "search_strings",
            "Arguments": {
                "file_path": "/path/to/binary",
                "query": "password",
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "allow")
        self.assertIsNotNone(mod_args)
        self.assertEqual(mod_args["Arguments"]["pattern"], "password")
        self.assertNotIn("path", mod_args["Arguments"])
        self.assertNotIn("file_path", mod_args["Arguments"])
        self.assertIn("pattern", reason)

        # open_binary maps file_path->path under strict REA schema
        ob_args = {
            "ServerName": "rea",
            "ToolName": "open_binary",
            "Arguments": {
                "file_path": "/path/to/binary",
            },
        }
        dec_ob, mod_ob, _ = normalize_mcp_tool_call("call_mcp_tool", ob_args)
        self.assertEqual(dec_ob, "allow")
        self.assertIsNotNone(mod_ob)
        self.assertEqual(mod_ob["Arguments"]["path"], "/path/to/binary")
        self.assertNotIn("file_path", mod_ob["Arguments"])

    def test_psl_inv_009_large_binary_denial_without_cache(self):
        # Create a mock 15MB binary without Ghidra project
        large_bin = self.workspace / "LargeTarget.exe"
        with open(large_bin, "wb") as f:
            f.seek(15 * 1024 * 1024 - 1)
            f.write(b"\0")

        tool_args = {
            "ServerName": "rea",
            "ToolName": "open_binary",
            "Arguments": {
                "path": str(large_bin),
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "deny")
        self.assertIn("PSL-RE-001 VIOLATION", reason)
        self.assertIn("15.0 MB (>10 MB)", reason)

    def test_psl_inv_009_large_binary_allowed_with_cache(self):
        # Create mock 15MB binary with .dirtyroom/ghidra/Project.gpr
        dr = self.workspace / ".dirtyroom" / "ghidra"
        dr.mkdir(parents=True, exist_ok=True)
        (dr / "TargetProject.gpr").write_text("<project/>", encoding="utf-8")

        large_bin = self.workspace / "LargeTarget.exe"
        with open(large_bin, "wb") as f:
            f.seek(15 * 1024 * 1024 - 1)
            f.write(b"\0")

        tool_args = {
            "ServerName": "rea",
            "ToolName": "open_binary",
            "Arguments": {
                "path": str(large_bin),
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "allow")

    def test_psl_inv_009_external_large_binary_fallback_to_workspace_cache(self):
        """Verifies external binary outside workspace falls back to workspace dirtyroom cache (DEF-BB-023)."""
        dr = self.workspace / ".dirtyroom" / "ghidra"
        dr.mkdir(parents=True, exist_ok=True)
        (dr / "TargetProject.gpr").write_text("<project/>", encoding="utf-8")

        with tempfile.TemporaryDirectory() as external_dir:
            external_bin = Path(external_dir) / "ExternalTarget.bin"
            with open(external_bin, "wb") as f:
                f.seek(15 * 1024 * 1024 - 1)
                f.write(b"\0")

            tool_args = {
                "ServerName": "rea",
                "ToolName": "open_binary",
                "Arguments": {
                    "path": str(external_bin),
                },
            }
            with patch("os.getcwd", return_value=str(self.workspace)):
                dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
                self.assertEqual(dec, "allow")

    def test_normalize_procedure_pseudo_code_aliases(self):
        """Verifies Address, addr, target, procedure_name, and proc map to procedure."""
        aliases = ["Address", "address", "addr", "procedure_name", "target", "proc"]
        for alias in aliases:
            tool_args = {
                "ServerName": "rea",
                "ToolName": "procedure_pseudo_code",
                "Arguments": {
                    alias: "0x140001000",
                },
            }
            dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod_args)
            self.assertEqual(mod_args["Arguments"]["procedure"], "0x140001000")
            if alias != "procedure":
                self.assertNotIn(alias, mod_args["Arguments"])

    def test_normalize_read_bytes_aliases(self):
        """Verifies read_bytes normalizes Address/addr -> address and Length/size/count -> length."""
        tool_args = {
            "ServerName": "rea",
            "ToolName": "read_bytes",
            "Arguments": {
                "Address": "0x401000",
                "Length": 128,
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "allow")
        self.assertEqual(mod_args["Arguments"]["address"], "0x401000")
        self.assertEqual(mod_args["Arguments"]["length"], 128)

        # Test size / count synonyms
        for size_alias in ["size", "count", "bytes", "len"]:
            tool_args = {
                "ServerName": "rea",
                "ToolName": "read_bytes",
                "Arguments": {
                    "addr": "0x401000",
                    size_alias: 32,
                },
            }
            dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
            self.assertEqual(dec, "allow")
            self.assertEqual(mod_args["Arguments"]["address"], "0x401000")
            self.assertEqual(mod_args["Arguments"]["length"], 32)
            self.assertNotIn(size_alias, mod_args["Arguments"])

    def test_normalize_context7_aliases_and_casing(self):
        """Verifies Context7 query-docs normalizes library_id variants and preserves query."""
        for lib_key in ["library_id", "LibraryId", "libraryID", "lib_id"]:
            tool_args = {
                "ServerName": "context7",
                "ToolName": "query-docs",
                "Arguments": {
                    lib_key: "/mongodb/docs",
                    "query": "authentication with jwt",
                },
            }
            dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod_args)
            self.assertEqual(mod_args["Arguments"]["libraryId"], "/mongodb/docs")
            self.assertEqual(mod_args["Arguments"]["query"], "authentication with jwt")
            self.assertNotIn(lib_key, mod_args["Arguments"])

    def test_zero_degradation_valid_payloads(self):
        """Verifies that already-valid payloads are not mutated or degraded."""
        # 1. Perfectly valid payload: no overwrite produced
        tool_args = {
            "ServerName": "rea",
            "ToolName": "procedure_pseudo_code",
            "Arguments": {
                "procedure": "0x140001000",
                "document": "app.exe",
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
        self.assertEqual(dec, "allow")
        self.assertIsNone(mod_args)
        self.assertIsNone(reason)

        # 2. Both canonical key and alias provided: canonical takes precedence, alias dropped
        conflict_args = {
            "ServerName": "rea",
            "ToolName": "procedure_pseudo_code",
            "Arguments": {
                "procedure": "0x140001000",
                "Address": "0x999999999",
            },
        }
        dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", conflict_args)
        self.assertEqual(dec, "allow")
        self.assertIsNotNone(mod_args)
        self.assertEqual(mod_args["Arguments"]["procedure"], "0x140001000")
        self.assertNotIn("Address", mod_args["Arguments"])
        self.assertIn("removed redundant alias 'Address'", reason)

    def test_generic_mcp_server_schema_normalization(self):
        """Verifies schema-driven case-insensitive and snake-to-camel normalization for generic MCP server."""
        # Hermetically create a schema under temp_dir
        schema_dir = self.workspace / "schemas" / "custom_mcp"
        schema_dir.mkdir(parents=True, exist_ok=True)
        (schema_dir / "custom_tool.json").write_text(json.dumps({
            "name": "custom_tool",
            "parameters": {
                "type": "object",
                "properties": {
                    "apiKey": {"type": "string"},
                    "maxResults": {"type": "integer"},
                    "filterQuery": {"type": "string"},
                },
                "required": ["apiKey"]
            }
        }), encoding="utf-8")

        with patch.dict(os.environ, {"AGYIS_MCP_SCHEMAS_DIR": str(self.workspace / "schemas")}):
            tool_args = {
                "ServerName": "custom_mcp",
                "ToolName": "custom_tool",
                "Arguments": {
                    "api_key": "secret123",
                    "MaxResults": 50,
                    "filter_query": "status:active",
                },
            }
            dec, mod_args, reason = normalize_mcp_tool_call("call_mcp_tool", tool_args)
            self.assertEqual(dec, "allow")
            self.assertIsNotNone(mod_args)
            self.assertEqual(mod_args["Arguments"]["apiKey"], "secret123")
            self.assertEqual(mod_args["Arguments"]["maxResults"], 50)
            self.assertEqual(mod_args["Arguments"]["filterQuery"], "status:active")
            self.assertNotIn("api_key", mod_args["Arguments"])
            self.assertNotIn("MaxResults", mod_args["Arguments"])
            self.assertNotIn("filter_query", mod_args["Arguments"])


class TestCmdDecompilePSLINV009(unittest.TestCase):
    """Verifies PSL-INV-009 §1 pre-analyzed cache enforcement in cmd_decompile (DEF-BB-039)."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_cmd_decompile_rejects_large_binary_without_gpr(self):
        from harness.commands.re import cmd_decompile
        import argparse
        import io

        large_bin = self.workspace / "LargeApp.exe"
        with open(large_bin, "wb") as f:
            f.seek(12 * 1024 * 1024 - 1)
            f.write(b"\0")

        args = argparse.Namespace(
            procedure="main",
            binary=str(large_bin),
        )
        err_buf = io.StringIO()
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("sys.stderr", err_buf), \
             patch("os.getcwd", return_value=str(self.workspace)):
            code = cmd_decompile(args)
            self.assertEqual(code, 1)
            err_msg = err_buf.getvalue()
            self.assertIn("PSL-INV-009 §1 Violation", err_msg)
            self.assertIn("exceeds 10MB (12.0MB)", err_msg)
            self.assertIn("Run 'agyis re preanalyze", err_msg)

    def test_cmd_decompile_allows_large_binary_with_gpr(self):
        from harness.commands.re import cmd_decompile
        import argparse
        import subprocess

        large_bin = self.workspace / "LargeApp.exe"
        with open(large_bin, "wb") as f:
            f.seek(12 * 1024 * 1024 - 1)
            f.write(b"\0")

        ghidra_dir = self.workspace / ".dirtyroom" / "ghidra"
        ghidra_dir.mkdir(parents=True, exist_ok=True)
        (ghidra_dir / "LargeApp.gpr").write_text("<project/>", encoding="utf-8")

        args = argparse.Namespace(
            procedure="main",
            binary=str(large_bin),
        )
        mock_proc = MagicMock()
        mock_proc.returncode = 0

        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=mock_proc) as mock_run, \
             patch("harness.commands.re.get_dirtyroom_root", return_value=self.workspace / ".dirtyroom"):
            code = cmd_decompile(args)
            self.assertEqual(code, 0)
            mock_run.assert_called_once()

    def test_cmd_decompile_timeout_expired_prints_sla_violation(self):
        """Verifies PSL-INV-009 §2 benchmark violation on decompilation timeout (DEF-REVIEW-002)."""
        from harness.commands.re import cmd_decompile
        import argparse
        import io
        import subprocess

        small_bin = self.workspace / "SmallApp.exe"
        small_bin.write_bytes(b"\x90" * 100)

        args = argparse.Namespace(
            procedure="main",
            binary=str(small_bin),
        )
        err_buf = io.StringIO()
        dr = self.workspace / ".dirtyroom"
        dr.mkdir(parents=True, exist_ok=True)
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["rea"], timeout=15.0)), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=dr), \
             patch("sys.stderr", err_buf):
            code = cmd_decompile(args)
            self.assertEqual(code, 1)
            self.assertIn("PSL-INV-009 §2 Benchmark Violation", err_buf.getvalue())
            self.assertIn("exceeded 15s SLA", err_buf.getvalue())

    def test_preanalyze_alias_dispatches_correctly(self):
        """Verifies 'preanalyze' alias is recognized in re subcommand (DEF-REVIEW-001)."""
        import contextlib
        import io
        from harness.commands.re import main as re_main

        missing_bin = self.workspace / "nonexistent.bin"
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            code = re_main(["preanalyze", str(missing_bin)])
        self.assertEqual(code, 1)
        self.assertNotIn("invalid choice", err_buf.getvalue().lower())

    def test_cmd_decompile_query_cache_and_bypass(self):
        """Verifies decompiler query caching and --no-cache bypass flag."""
        from harness.commands.re import cmd_decompile
        import argparse
        import io

        small_bin = self.workspace / "CacheApp.exe"
        small_bin.write_bytes(b"\x90" * 100)

        dr = self.workspace / ".dirtyroom"
        (dr / "ghidra").mkdir(parents=True, exist_ok=True)
        (dr / "ghidra" / "CacheApp.gpr").write_text("<project/>", encoding="utf-8")

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "void target_func(void) { return; }\n"
        mock_proc.stderr = ""

        args = argparse.Namespace(
            procedure="target_func",
            binary=str(small_bin),
            no_cache=False,
            timeout=30.0,
        )

        out_buf = io.StringIO()
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=mock_proc) as mock_run, \
             patch("sys.stdout", out_buf), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=dr):
            code = cmd_decompile(args)
            self.assertEqual(code, 0)
            self.assertEqual(mock_run.call_count, 1)
            self.assertIn("void target_func", out_buf.getvalue())

            # Verify cache file was created on disk
            found_cache = list((dr / "cache" / "decompile").glob("CacheApp.exe_*target_func.c"))
            self.assertTrue(len(found_cache) > 0)
            cache_file = found_cache[0]
            self.assertTrue(cache_file.is_file())
            self.assertEqual(cache_file.read_text(encoding="utf-8"), mock_proc.stdout)

            # Second call: Should read from cache without calling subprocess.run
            out_buf2 = io.StringIO()
            with patch("sys.stdout", out_buf2):
                code2 = cmd_decompile(args)
                self.assertEqual(code2, 0)
                self.assertEqual(mock_run.call_count, 1)  # Still 1!
                self.assertIn("void target_func", out_buf2.getvalue())

            # Third call with no_cache=True: Should re-invoke subprocess.run and refresh cache file
            mock_proc.stdout = "void updated_target_func(void) { return; }\n"
            args_no_cache = argparse.Namespace(
                procedure="target_func",
                binary=str(small_bin),
                no_cache=True,
                timeout=30.0,
            )
            out_buf3 = io.StringIO()
            with patch("sys.stdout", out_buf3):
                code3 = cmd_decompile(args_no_cache)
                self.assertEqual(code3, 0)
                self.assertEqual(mock_run.call_count, 2)  # Re-invoked!
                self.assertIn("void updated_target_func", out_buf3.getvalue())

            # Verify on-disk cache file was refreshed with updated output
            self.assertEqual(cache_file.read_text(encoding="utf-8"), "void updated_target_func(void) { return; }\n")

    def test_inject_rea_dirtyroom_env_in_command_safety(self):
        """Verifies automated REA direct mount environment injection for raw shell commands."""
        from harness.hooks.command_safety_hook import inject_rea_dirtyroom_env

        dr = self.workspace / ".dirtyroom" / "ghidra"
        dr.mkdir(parents=True, exist_ok=True)
        (dr / "GameApp.gpr").write_text("<project/>", encoding="utf-8")

        raw_cmd = "rea decompile ShippingPC.exe --procedure 0x140001000"
        mod_cmd, changed, reasons = inject_rea_dirtyroom_env(raw_cmd, workspace_dir=self.workspace)
        self.assertTrue(changed)
        self.assertIn('REA_GHIDRA_DIRECT_MOUNT="1"', mod_cmd)
        self.assertIn('REA_GHIDRA_PROJECT_NAME=', mod_cmd)
        self.assertIn('GameApp', mod_cmd)
        self.assertIn('REA_GHIDRA_PROJECT_DIR=', mod_cmd)
        self.assertIn(str(dr), mod_cmd)
        self.assertTrue(mod_cmd.endswith(raw_cmd))

    def test_re_cache_stats_and_clear_lifecycle(self):
        """Verifies cache stats recording, hit rate calculation, and clear lifecycle."""
        from harness.re.cache import (
            clear_cache,
            cmd_cache,
            get_cache_dir,
            get_cache_stats,
            record_cache_hit,
            record_cache_miss,
        )

        dr = self.workspace / ".dirtyroom"
        cache_dir = get_cache_dir(dr, "decompile")
        cache_dir.mkdir(parents=True, exist_ok=True)

        # Create dummy cache files
        (cache_dir / "app_funcA.c").write_text("int funcA() { return 1; }\n", encoding="utf-8")
        (cache_dir / "app_funcB.c").write_text("int funcB() { return 2; }\n", encoding="utf-8")

        # Record metrics: 3 hits, 1 miss -> 75% hit rate
        record_cache_hit(dr, "decompile", key="app_funcA")
        record_cache_hit(dr, "decompile", key="app_funcA")
        record_cache_hit(dr, "decompile", key="app_funcB")
        record_cache_miss(dr, "decompile", key="app_funcC")

        stats = get_cache_stats(dr)
        self.assertEqual(stats["status"], "active")
        self.assertEqual(stats["entries"], 2)
        self.assertEqual(stats["hits"], 3)
        self.assertEqual(stats["misses"], 1)
        self.assertEqual(stats["total_queries"], 4)
        self.assertEqual(stats["hit_rate_pct"], 75.0)
        self.assertIn("decompile", stats["categories"])

        # Test CLI cmd_cache status
        args_status = argparse.Namespace(cache_action="status", json=True)
        out_buf = io.StringIO()
        with patch("sys.stdout", out_buf), patch("harness.re.cache.get_dirtyroom_root", return_value=dr):
            code = cmd_cache(args_status)
            self.assertEqual(code, 0)
            json_out = json.loads(out_buf.getvalue())
            self.assertEqual(json_out["hit_rate_pct"], 75.0)

        # Test dry-run clear
        res_dry = clear_cache(dr, category="all", dry_run=True)
        self.assertTrue(res_dry["dry_run"])
        self.assertEqual(res_dry["deleted_count"], 2)
        self.assertTrue((cache_dir / "app_funcA.c").is_file())

        # Test actual clear
        args_clear = argparse.Namespace(cache_action="clear", type="all", dry_run=False, json=True)
        out_buf2 = io.StringIO()
        with patch("sys.stdout", out_buf2), patch("harness.re.cache.get_dirtyroom_root", return_value=dr):
            code_clear = cmd_cache(args_clear)
            self.assertEqual(code_clear, 0)
            res_clear = json.loads(out_buf2.getvalue())
            self.assertEqual(res_clear["deleted_count"], 2)
            self.assertFalse((cache_dir / "app_funcA.c").exists())

        # Stats reset after all-clear
        stats_after = get_cache_stats(dr)
        self.assertEqual(stats_after["entries"], 0)
        self.assertEqual(stats_after["hits"], 0)

    def test_re_daemon_status_and_lifecycle(self):
        """Verifies REA bridge daemon status probing, start, and stop operations."""
        from harness.re.daemon import (
            cmd_daemon,
            get_daemon_status,
            get_pid_file,
            start_daemon,
            stop_daemon,
        )

        dr = self.workspace / ".dirtyroom"
        pid_file = get_pid_file(dr)

        # 1. Initially stopped
        with patch("harness.re.daemon.get_dirtyroom_root", return_value=dr):
            st = get_daemon_status(dr)
            self.assertFalse(st["running"])
            self.assertEqual(st["status"], "stopped")
            self.assertIsNone(st["pid"])

            # CLI status JSON
            args_status = argparse.Namespace(daemon_action="status", json=True)
            out_buf = io.StringIO()
            with patch("sys.stdout", out_buf):
                self.assertEqual(cmd_daemon(args_status), 0)
                out_data = json.loads(out_buf.getvalue())
                self.assertEqual(out_data["status"], "stopped")

            # 2. Test start_daemon (mocking Popen)
            mock_proc = MagicMock()
            mock_proc.pid = 99999

            def fake_popen(*p_args, **kwargs):
                pid_file.write_text("99999\n", encoding="utf-8")
                return mock_proc

            with patch("subprocess.Popen", side_effect=fake_popen), \
                 patch("shutil.which", return_value="/usr/local/bin/rea"), \
                 patch("harness.re.daemon.find_rea_binary", return_value=Path("/usr/local/bin/rea")), \
                 patch("harness.re.daemon._is_pid_alive", return_value=True), \
                 patch("harness.re.daemon.configure_rea_mcp_server"):
                res_start = start_daemon(dr, timeout=1.0)
                self.assertTrue(res_start["success"])
                self.assertEqual(res_start["pid"], 99999)

                # Check status now reports running
                st_running = get_daemon_status(dr)
                self.assertTrue(st_running["running"])
                self.assertEqual(st_running["pid"], 99999)

                # Start again -> already running
                res_again = start_daemon(dr)
                self.assertTrue(res_again["already_running"])

            # 3. Test stop_daemon
            with patch("harness.re.daemon._is_pid_alive", side_effect=[True, False]), \
                 patch("os.kill") as mock_kill:
                res_stop = stop_daemon(dr, timeout=1.0)
                self.assertTrue(res_stop["success"])
                self.assertTrue(res_stop["stopped"])
                mock_kill.assert_called_with(99999, signal.SIGTERM)
                self.assertFalse(pid_file.exists())

    def test_patcher_supports_async_function_syntax(self):
        """Verifies patcher handles standard async function syntax variants across rea releases."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            mock_root = Path(tmp_dir)
            ghidra_dir = mock_root / "dist" / "ghidra"
            ghidra_dir.mkdir(parents=True)
            mcp_dir = mock_root / "dist" / "mcp"
            mcp_dir.mkdir(parents=True)

            launcher = ghidra_dir / "GhidraLauncher.js"
            launcher.write_text(
                'import { statSync } from "node:fs";\n'
                'const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\n'
                'let targetBase = options.target;\n',
                encoding="utf-8",
            )

            # Alternate ES syntax: async function instead of arrow function
            snapshot = ghidra_dir / "GhidraProjectSnapshot.js"
            snapshot.write_text(
                'async function fingerprintGhidraProject(root, name, resources, signal) {\n'
                '    return "original-fingerprint";\n'
                '}\n'
                'async function copyExistingGhidraProject(sourcePath, dest, options = {}) {\n'
                '    return originalCopy();\n'
                '}\n',
                encoding="utf-8",
            )

            mcp_bin = mcp_dir / "binary-12345.js"
            mcp_bin.write_text(
                'import { statSync } from "node:fs";\n'
                'const bridgeDirectory = scriptPath.dirname(options.bridgeScriptPath);\n'
                'const ghidraHeadlessArguments = [];\n'
                'async function fingerprintGhidraProject(root, name, resources, signal) {\n'
                '    return "mcp-fingerprint";\n'
                '}\n'
                'async function copyExistingGhidraProject(sourcePath, dest, options = {}) {\n'
                '    return mcpCopy();\n'
                '}\n',
                encoding="utf-8",
            )

            res = apply_patch(mock_root)
            self.assertTrue(res["success"], res.get("error"))

            # Verify direct mount fastpath was injected
            snap_txt = snapshot.read_text(encoding="utf-8")
            self.assertIn("REA_DIRECT_MOUNT_ACTIVE", snap_txt)
            self.assertIn("0000000000000000000000000000000000000000000000000000000000000000", snap_txt)

            status = check_patch(mock_root)
            self.assertTrue(status["direct_mount_active"])
            self.assertEqual(status["status"], "applied")



class TestDirtyroomPriming(unittest.TestCase):
    """Verifies decompiler query cache pre-warming and priority function selection."""

    def setUp(self):
        self.registry_path = _isolate_registry(self)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name).resolve()
        scaffold_dirtyroom(self.workspace, project_name="PrimeTest")
        self.dr = self.workspace / ".dirtyroom"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_get_priority_functions_sorting(self):
        """Verifies priority functions prioritize exported status and subroutine size."""
        from harness.re.priming import get_priority_functions

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('app.exe', 'abc', 1000, 'now')")
        bin_id = cur.lastrowid

        cur.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (?, 'sub_small', '0x1000', 50, 0, 'now')", (bin_id,))
        cur.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (?, 'sub_large', '0x2000', 500, 0, 'now')", (bin_id,))
        cur.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (?, 'exp_mid', '0x3000', 100, 1, 'now')", (bin_id,))
        conn.commit()

        funcs = get_priority_functions(conn, binary_id=bin_id, limit=2)
        # Exported function comes first, then largest unexported function
        self.assertEqual(funcs, ["exp_mid", "sub_large"])
        conn.close()

    def test_prime_cache_with_symbols_file_dry_run(self):
        """Verifies symbols file parsing and dry-run preview mode."""
        from harness.re.priming import prime_cache

        sym_file = self.workspace / "priority_syms.txt"
        sym_file.write_text("FuncAlpha\nFuncBeta\n# comment line\nFuncGamma\n", encoding="utf-8")

        res = prime_cache(symbols_file=sym_file, dry_run=True, dirtyroom_root=self.dr)
        self.assertTrue(res["success"], res.get("error"))
        self.assertEqual(res["candidates"], 3)
        self.assertEqual(res["already_cached"], 0)
        self.assertTrue(res["dry_run"])
        results = res["results"]
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r["status"] == "would_prime" for r in results))

    def test_prime_cache_execution_and_caching(self):
        """Verifies decompiler caching mechanics, skipping existing cache entries."""
        from harness.re.priming import compute_cache_key, prime_cache

        cache_dir = self.dr / "cache" / "decompile"
        cache_dir.mkdir(parents=True, exist_ok=True)

        # Pre-cache FuncOne
        key_one = compute_cache_key(None, "target", "FuncOne")
        (cache_dir / f"{key_one}.c").write_text("void FuncOne() { return; }\n", encoding="utf-8")

        sym_file = self.workspace / "syms.txt"
        sym_file.write_text("FuncOne\nFuncTwo\n", encoding="utf-8")

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "void FuncTwo() { int x = 42; }\n"
        mock_proc.stderr = ""

        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=mock_proc):
            res = prime_cache(symbols_file=sym_file, dry_run=False, dirtyroom_root=self.dr)
            self.assertTrue(res["success"], res.get("error"))
            self.assertEqual(res["candidates"], 2)
            self.assertEqual(res["already_cached"], 1)
            self.assertEqual(res["primed"], 1)
            self.assertEqual(res["failed"], 0)

            # Assert FuncTwo cache file exists
            key_two = compute_cache_key(None, "target", "FuncTwo")
            cached_two = cache_dir / f"{key_two}.c"
            self.assertTrue(cached_two.is_file())
            self.assertIn("int x = 42", cached_two.read_text(encoding="utf-8"))

    def test_cmd_prime_cli_dispatch(self):
        """Verifies CLI dispatch for 'agyis re prime --dry-run --json'."""
        from harness.re.priming import cmd_prime

        sym_file = self.workspace / "cli_syms.txt"
        sym_file.write_text("TargetProc\n", encoding="utf-8")

        args = argparse.Namespace(top=20, file=str(sym_file), binary=None, timeout=30.0, dry_run=True, json=True)
        out_buf = io.StringIO()
        with patch("harness.re.priming.get_dirtyroom_root", return_value=self.dr), \
             patch("sys.stdout", out_buf):
            ret = cmd_prime(args)
            self.assertEqual(ret, 0)
            data = json.loads(out_buf.getvalue())
            self.assertTrue(data["success"])
            self.assertEqual(data["candidates"], 1)

    def test_prime_cache_missing_symbols_file(self):
        """Verifies prime_cache returns error when specified symbols file does not exist."""
        from harness.re.priming import prime_cache

        res = prime_cache(symbols_file=self.workspace / "missing.txt", dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertIn("Symbols file not found", res.get("error", ""))

    def test_prime_cache_no_candidates_returns_informative_status(self):
        """Verifies prime_cache returns clean error when 0 priority functions exist in DB."""
        from harness.re.priming import prime_cache

        res = prime_cache(top=10, dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertEqual(res["candidates"], 0)
        self.assertIn("No priority functions found", res.get("error", ""))

    def test_prime_cache_unknown_binary_returns_error(self):
        """Verifies prime_cache returns clean error if explicitly specified binary does not exist in DB."""
        from harness.re.priming import prime_cache

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('other_app.exe', 'abc', 1000, 'now')")
        cur.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (1, 'fnOther', '0x1000', 50, 1, 'now')")
        conn.commit()
        conn.close()

        res = prime_cache(binary_name="missing_app.exe", dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertEqual(res["candidates"], 0)
        self.assertIn("not found in dirtyroom database", res.get("error", ""))

    def test_prime_cache_default_binary_resolution(self):
        """Verifies prime_cache resolves primary executable binary when binary_name is omitted."""
        from harness.re.priming import prime_cache

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('libhelper.dll', '111', 1000, 'now')")
        cur.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('MainApp.exe', '222', 2000, 'now')")
        cur.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (2, 'fnMain', '0x1000', 50, 1, 'now')")
        conn.commit()
        conn.close()

        res = prime_cache(dry_run=True, dirtyroom_root=self.dr)
        self.assertTrue(res["success"])
        self.assertEqual(res["binary"], "MainApp.exe")
        self.assertEqual(res["candidates"], 1)

    def test_prime_cache_does_not_pollute_cache_stats(self):
        """Verifies prime_cache does not artificially record query cache hits or misses."""
        from harness.re.cache import get_cache_stats
        from harness.re.priming import prime_cache

        sym_file = self.workspace / "stats_syms.txt"
        sym_file.write_text("FuncX\n", encoding="utf-8")

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "void FuncX() {}\n"
        mock_proc.stderr = ""

        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=mock_proc):
            res = prime_cache(symbols_file=sym_file, dry_run=False, dirtyroom_root=self.dr)
            self.assertTrue(res["success"])

        stats = get_cache_stats(self.dr)
        self.assertEqual(stats["hits"], 0)
        self.assertEqual(stats["misses"], 0)

    def test_get_priority_functions_propagates_sqlite_error_and_prime_cache_reports_it(self):
        """Verifies sqlite3.Error is not swallowed in get_priority_functions or prime_cache (DEFECT-S3-001)."""
        from harness.re.priming import get_priority_functions, prime_cache

        db_path = self.dr / "symbols" / "dirtyroom.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DROP TABLE functions")
            conn.commit()
            with self.assertRaises(sqlite3.Error):
                get_priority_functions(conn)
        finally:
            conn.close()

        res = prime_cache(top=5, dirtyroom_root=self.dr)
        self.assertFalse(res["success"])
        self.assertIn("Database error resolving binary/functions:", res.get("error", ""))

    def test_compute_cache_key_centralized_in_cache_module(self):
        """Verifies compute_cache_key lives in harness.re.cache and is shared by priming (DEFECT-S3-006)."""
        from harness.re.cache import compute_cache_key as cache_compute_key
        from harness.re.priming import compute_cache_key as priming_compute_key

        self.assertIs(cache_compute_key, priming_compute_key)
        self.assertEqual(cache_compute_key(None, "app.exe", "ns::func/1"), "app.exe_00000000_ns__func_1")
        self.assertEqual(cache_compute_key(None, "", "main"), "target_00000000_main")

    def test_prime_cache_failures_validation_dedup_and_decompile_hit_roundtrip(self):
        """Verifies prime_cache rejects invalid args/failures, deduplicates symbols, and feeds cmd_decompile cache."""
        from harness.commands.re import cmd_decompile
        from harness.re.cache import get_cache_stats
        from harness.re.priming import cmd_prime, get_priority_functions, prime_cache

        # 1. Negative/zero top & timeout validation
        conn = sqlite3.connect(self.dr / "symbols" / "dirtyroom.db")
        try:
            conn.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('v.exe', '0', 10, 'now')")
            conn.execute("INSERT INTO functions (binary_id, name, address, size, is_exported, created_at) VALUES (1, 'f1', '0x1', 10, 1, 'now')")
            conn.commit()
            self.assertEqual(get_priority_functions(conn, limit=-1), [])
            self.assertEqual(get_priority_functions(conn, limit=0), [])
        finally:
            conn.close()

        self.assertFalse(prime_cache(top=-5, dirtyroom_root=self.dr)["success"])
        self.assertFalse(prime_cache(top=0, dirtyroom_root=self.dr)["success"])
        self.assertFalse(prime_cache(top=5, timeout=0, dirtyroom_root=self.dr)["success"])

        # cmd_prime with explicit --top 0 must fail (not silently default to 20)
        args_zero = argparse.Namespace(top=0, file=None, binary=None, timeout=30.0, dry_run=True, json=True)
        out_zero = io.StringIO()
        with patch("harness.re.priming.get_dirtyroom_root", return_value=self.dr), \
             patch("sys.stdout", out_zero):
            self.assertEqual(cmd_prime(args_zero), 1)
            self.assertFalse(json.loads(out_zero.getvalue())["success"])

        # 2. Missing rea CLI with uncached targets must fail & deduplicate duplicate symbols
        sym_file = self.workspace / "dup_syms.txt"
        sym_file.write_text("SharedFunc\nSharedFunc\n", encoding="utf-8")
        with patch("shutil.which", return_value=None):
            res_missing_rea = prime_cache(symbols_file=sym_file, dry_run=False, dirtyroom_root=self.dr)
            self.assertFalse(res_missing_rea["success"])
            self.assertEqual(res_missing_rea["candidates"], 1)
            self.assertEqual(res_missing_rea["failed"], 1)
            self.assertIn("rea CLI not found", res_missing_rea.get("error", ""))

        # 3. End-to-end roundtrip: prime_cache writes cache entry -> cmd_decompile hits cache (<5ms, 0 subprocess)
        bin_file = self.dr / "binaries" / "RoundTrip.exe"
        bin_file.parent.mkdir(parents=True, exist_ok=True)
        bin_file.write_bytes(b"\x90" * 128)
        conn = sqlite3.connect(self.dr / "symbols" / "dirtyroom.db")
        try:
            conn.execute("INSERT INTO binaries (name, sha256, file_size, created_at) VALUES ('RoundTrip.exe', '1', 128, 'now')")
            conn.commit()
        finally:
            conn.close()

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "int SharedFunc(void) { return 7; }\n"
        mock_proc.stderr = ""
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", return_value=mock_proc):
            res_prime = prime_cache(symbols_file=sym_file, binary_name="RoundTrip.exe", dry_run=False, dirtyroom_root=self.dr)
            self.assertTrue(res_prime["success"], res_prime.get("error"))
            self.assertEqual(res_prime["primed"], 1)

        out_dec = io.StringIO()
        dec_args = argparse.Namespace(procedure="SharedFunc", binary="RoundTrip.exe", no_cache=False, timeout=30.0)
        with patch("shutil.which", return_value="/usr/local/bin/rea"), \
             patch("subprocess.run", side_effect=AssertionError("Should hit primed cache")) as mock_dec_run, \
             patch("sys.stdout", out_dec), \
             patch("harness.commands.re.get_dirtyroom_root", return_value=self.dr), \
             patch("harness.re.scaffold.get_dirtyroom_root", return_value=self.dr):
            code = cmd_decompile(dec_args)
            self.assertEqual(code, 0)
            self.assertIn("return 7;", out_dec.getvalue())
            mock_dec_run.assert_not_called()

        stats = get_cache_stats(self.dr)
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["misses"], 0)

if __name__ == "__main__":
    unittest.main()
