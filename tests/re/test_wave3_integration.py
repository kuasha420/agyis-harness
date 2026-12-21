# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""End-to-end hermetic integration test for Wave 3 Regent RE overlay, cache tee, and hydration."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from harness.commands import re as re_cli
from harness.hooks.mcp_pruner_rea import prune_rea_text
from harness.hooks.rea_autopilot import apply_rea_autopilot
from harness.re.knowledge import ensure_schema_v2
from harness.re.scaffold import scaffold_dirtyroom
from harness.re.xrefs import execute_cmd_xrefs
from harness.trajectory.wakeup_envelope import MAX_RE_HYDRATION_BYTES, _format_re_working_set_block, write_wakeup_envelope


class TestWave3EndToEndIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.ws = Path(self.td.name).resolve()
        self.state_dir = self.ws / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        info = scaffold_dirtyroom(self.ws, project_name="RegentTest")
        self.dr = Path(info["dirtyroom_root"])
        self.db_path = Path(info["db_path"])
        self.bin_path = self.dr / "binaries" / "app_target.exe"
        self.bin_path.parent.mkdir(parents=True, exist_ok=True)
        self.bin_path.write_bytes(b"MZ" + b"\x00" * 64)

        conn = sqlite3.connect(str(self.db_path))
        try:
            ensure_schema_v2(conn)
            conn.execute(
                "INSERT INTO binaries (name, sha256, file_size, created_at) VALUES (?, ?, ?, ?)",
                ("app_target.exe", "a" * 64, 66, "2026-12-20T00:00:00Z"),
            )
            bin_id = conn.execute("SELECT id FROM binaries WHERE name = 'app_target.exe'").fetchone()[0]
            conn.execute(
                "INSERT INTO functions (binary_id, name, address, size, created_at) VALUES (?, ?, ?, ?, ?)",
                (bin_id, "FUN_140042a10", 0x140042A10, 0x80, "2026-12-20T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO xrefs (binary_id, from_addr, to_addr, xref_type) VALUES (?, ?, ?, ?)",
                (bin_id, 0x140042A10, 0x140042B00, "call"),
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self.td.cleanup()

    def _run_re(self, argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with patch("sys.stdout", buf), patch.dict("os.environ", {"AGYIS_DIRTYROOM": str(self.dr)}):
            rc = re_cli.main(argv)
        return rc, buf.getvalue()

    def test_full_regent_overlay_cache_tee_autopilot_and_wakeup_flow(self) -> None:
        env_patch = {"AGYIS_DIRTYROOM": str(self.dr), "AGYIS_HARNESS_STATE_DIR": str(self.state_dir)}
        envelope = {
            "evidence_id": "ev_11223344556677889900",
            "operation": "procedure_pseudo_code",
            "parameters": {"procedure": "0x140042a10"},
            "subject": {"name": "app_target.exe", "digest": {"sha256": "a" * 64}, "format": "pe", "architecture": "x86_64"},
            "normalized_result": "\nvoid FUN_140042a10(void) {\n  return;\n}\n",
            "limitations": ["Pseudocode is Ghidra decompiler output"],
        }

        with patch.dict("os.environ", env_patch):
            # 1. PostToolUse pruner auto-tees decompile cache and working_set row
            pruned1 = prune_rea_text(
                json.dumps(envelope),
                subtool="procedure_pseudo_code",
                conv_id="sess-w3",
                workspace_dir=self.ws,
                state_dir=self.state_dir,
            )
            self.assertTrue(pruned1["was_pruned"])
            self.assertTrue(pruned1["cache_written"])
            cached_files = list((self.dr / "cache" / "decompile").glob("*.c"))
            self.assertEqual(len(cached_files), 1)
            self.assertIn("FUN_140042a10", cached_files[0].read_text(encoding="utf-8"))

            conn = sqlite3.connect(str(self.db_path))
            try:
                ws_row = conn.execute(
                    "SELECT va, tool, cache_path FROM working_set WHERE session_id = ?",
                    ("sess-w3",),
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(ws_row)
            self.assertEqual(ws_row[0], 0x140042A10)
            self.assertEqual(ws_row[1], "procedure_pseudo_code")
            self.assertTrue(Path(ws_row[2]).is_file())

            # 2. agyis re name & note persist overlay annotation
            rc_n, _ = self._run_re(["name", "0x140042a10", "NetChannel_ProcessBunch", "--confidence", "verified"])
            self.assertEqual(rc_n, 0)
            rc_m, _ = self._run_re(["note", "0x140042a10", "parses header bitflags"])
            self.assertEqual(rc_m, 0)

            # 3. find (text + JSON) auto-decorates with [regent: ...]
            rc_f, out_f = self._run_re(["find", "FUN_140042a10"])
            self.assertEqual(rc_f, 0)
            self.assertIn("[regent: NetChannel_ProcessBunch", out_f)
            rc_fj, out_fj = self._run_re(["find", "FUN_140042a10", "--json"])
            self.assertEqual(rc_fj, 0)
            find_json = json.loads(out_fj)
            self.assertIn("NetChannel_ProcessBunch", find_json["functions"][0]["regent"])

            # 4. disasm auto-decorates instruction line with [regent: ...] and prints resolved binary name
            dis_buf = io.StringIO()
            fake_obj = MagicMock(returncode=0, stdout="140042a10: ret\n", stderr="")
            with patch("shutil.which", return_value="/usr/bin/objdump"), \
                 patch("subprocess.run", return_value=fake_obj), \
                 patch("sys.stdout", dis_buf):
                rc_d = re_cli.main(["disasm", "0x140042a10"])
            self.assertEqual(rc_d, 0)
            dis_out = dis_buf.getvalue()
            self.assertIn("Disassembly for app_target.exe at 0x140042a10..", dis_out)
            self.assertNotIn("Disassembly for None", dis_out)
            dis_lines = dis_out.splitlines()
            inst_lines = [ln for ln in dis_lines if ln.strip().startswith("140042a10: ret")]
            self.assertEqual(len(inst_lines), 1)
            self.assertIn("[regent: NetChannel_ProcessBunch", inst_lines[0])

            # 5. xrefs (text + JSON) auto-decorates with [regent: ...]
            xr_buf = io.StringIO()
            with patch("harness.re.xrefs.parse_binary_sections", return_value=(0x140000000, [])), \
                 patch("sys.stdout", xr_buf):
                rc_x = execute_cmd_xrefs(
                    argparse.Namespace(target="0x140042b00", type="all", binary=str(self.bin_path), json=False)
                )
            self.assertEqual(rc_x, 0)
            self.assertIn("[regent: NetChannel_ProcessBunch", xr_buf.getvalue())

            xr_jbuf = io.StringIO()
            with patch("harness.re.xrefs.parse_binary_sections", return_value=(0x140000000, [])), \
                 patch("sys.stdout", xr_jbuf):
                rc_xj = execute_cmd_xrefs(
                    argparse.Namespace(target="0x140042b00", type="all", binary=str(self.bin_path), json=True)
                )
            self.assertEqual(rc_xj, 0)
            self.assertIn("NetChannel_ProcessBunch", json.loads(xr_jbuf.getvalue())[0]["regent"])

            # 6. Next pruned MCP response auto-decorates with [regent: ...]
            pruned2 = prune_rea_text(
                json.dumps(envelope),
                subtool="procedure_pseudo_code",
                conv_id="sess-w3",
                workspace_dir=self.ws,
                state_dir=self.state_dir,
            )
            self.assertIn("[regent: NetChannel_ProcessBunch", pruned2["output"])

            # 7. PreToolUse autopilot emits non-blocking [AGYIS RE CACHE HIT]
            mod_args = {"procedure": "0x140042a10"}
            err_buf = io.StringIO()
            with patch("sys.stderr", err_buf):
                reasons = apply_rea_autopilot(
                    "procedure_pseudo_code",
                    mod_args,
                    {"procedure", "detail", "document", "analysis"},
                    workspace_dir=self.ws,
                    session_id="sess-w3",
                    state_dir=self.state_dir,
                )
            self.assertTrue(any("[AGYIS RE CACHE HIT]" in r for r in reasons))
            self.assertIn("[AGYIS RE CACHE HIT]", err_buf.getvalue())

            # 8. Wakeup envelope embeds bounded <=1536B re_working_set
            env_data = write_wakeup_envelope(
                self.ws,
                "sess-w3",
                state_dir=self.state_dir,
            )
            self.assertIn("re_working_set", env_data)
            rendered = _format_re_working_set_block(env_data["re_working_set"])
            self.assertLessEqual(len(rendered.encode("utf-8")), MAX_RE_HYDRATION_BYTES)
            self.assertIn("NetChannel_ProcessBunch", rendered)


if __name__ == "__main__":
    unittest.main()
